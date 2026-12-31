from __future__ import annotations

import ast
import hashlib
import io
import os
import re
import time
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from mcp_test_client import call_mcp_tool, list_mcp_tool_names
from oidc_test_support import install_oidc_test_runtime
from pypdf import PdfWriter

from policy_system.check_documents.blob_storage import (
    LocalSignedFilesystemStorageAdapter,
    S3KmsPresignedStorageAdapter,
)
from policy_system.check_documents.document_ledger import DocumentSufficiencyLedger
from policy_system.check_documents.documents import (
    BoundingBox2D,
    GroundedExtractedField,
    PreClassifiedDocument,
)
from policy_system.check_documents.ingestion_worker import NeurosymbolicIngestionQueue
from policy_system.connect_software.http_api import (
    DocumentReviewDecisionRequest,
    create_app_and_mcp,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_recourse import (
    compute_minimal_abox_recourse,
)
from policy_system.decide_eligibility.verification.prover_sufficiency import (
    prove_document_sufficiency,
)
from policy_system.decide_eligibility.verification.solver_pool import (
    PreWarmedCpSatPool,
    compute_recovery_backoff_ms,
)
from policy_system.sign_in_and_access.authentication import (
    OIDCPrincipal,
    generate_pkce_pair,
    sign_oidc_jwt,
    verify_pkce_s256,
)
from policy_system.sign_in_and_access.authorization import (
    ALL_21_ROLES,
    HybridRBACEnforcer,
    RLSRowFilter,
    UserProgramScope,
    build_postgres_rls_session_statements,
    verify_postgres_live_rls_catalog,
    verify_rls_catalog_coverage_from_sql,
)


def _make_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestNeurosymbolicRecourseAndSecurity(unittest.TestCase):
    def setUp(self) -> None:
        override_secret = patch.dict(
            os.environ,
            {"POLICY_OVERRIDE_HMAC_SECRET": "test-only-override-signing-material"},
        )
        override_secret.start()
        self.addCleanup(override_secret.stop)
        runtime = install_oidc_test_runtime(self)
        self.repo = runtime.repo
        self.rsa_priv = runtime.rsa_priv
        self.ec_priv = runtime.ec_priv
        self.oidc = runtime.oidc
        self.svc = runtime.svc

    # Suite 25: PercepLog Demand-Driven Field Selection (42 CFR 435.952 & Phila. Wage Tax Refund)
    def test_25_perceplog_demand_driven_field_selection(self) -> None:
        ev = MultiProgramEvaluator(self.repo)
        members = [
            PersonFact(
                person_id="p1",
                age=31,
                is_primary_applicant=True,
                monthly_wages_cents=130_000,
                monthly_unearned_income_cents=0,
            )
        ]
        # 1. Medicaid-only with compatible electronic wage match (42 CFR 435.952(c)(1)) suppresses paper pay fields
        med_case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            electronic_wage_match_monthly_cents=140_000,
        )
        med_plan = ev.compute_demand_driven_target_fields(
            members=members,
            case=med_case,
            requested_programs=["Medicaid"],
            hint_document_type="paystub",
        )
        self.assertTrue(med_plan.medicaid_paper_income_suppressed)
        self.assertNotIn("gross_pay_cents", med_plan.target_fields)
        self.assertIn("gross_pay_cents", med_plan.suppressed_fields)

        # 2. Expedited 7-day SNAP requests applicant identity only and postpones income/shelter
        exp_case = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 11, 29),
            application_stage="expedited",
        )
        exp_plan = ev.compute_demand_driven_target_fields(
            members=members,
            case=exp_case,
            requested_programs=["SNAP"],
        )
        self.assertTrue(exp_plan.snap_expedited_identity_only)
        self.assertEqual(exp_plan.target_fields, ["applicant_full_name", "issuer_jurisdiction"])
        self.assertIn("gross_pay_cents", exp_plan.postponed_fields)

        # 3. Philadelphia Wage Tax Refund activates W-2 Boxes 16..20 while PA non-PHL suppresses 18..20
        phl_plan = ev.compute_demand_driven_target_fields(
            members=members,
            case=DwellingAndCaseFacts(jurisdiction="phl", as_of_date=date(2026, 11, 29)),
            requested_programs=["PA Schedule SP Tax Forgiveness", "Philadelphia Wage Tax Refund"],
            hint_document_type="W-2",
        )
        self.assertIn("w2_box18_local_wages_cents", phl_plan.target_fields)
        self.assertIn("w2_box19_local_tax_cents", phl_plan.target_fields)
        self.assertIn("w2_box20_locality", phl_plan.target_fields)

        pa_plan = ev.compute_demand_driven_target_fields(
            members=members,
            case=DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 11, 29)),
            requested_programs=["PA Schedule SP Tax Forgiveness"],
            hint_document_type="W-2",
        )
        self.assertIn("w2_box16_state_wages_cents", pa_plan.target_fields)
        self.assertIn("w2_box19_local_tax_cents", pa_plan.suppressed_fields)

    # Suite 26: Per-Field box_2d [ymin, xmin, ymax, xmax] Validation, Per-Field Gates & SVG Overlay
    def test_26_per_field_bounding_boxes_confidence_gates_and_svg_overlay(self) -> None:
        with self.assertRaises(ValueError):
            BoundingBox2D(page_number=1, ymin=500, xmin=100, ymax=400, xmax=300)
        with self.assertRaises(ValueError):
            BoundingBox2D(page_number=1, ymin=100, xmin=800, ymax=300, xmax=200)
        with self.assertRaises(ValueError):
            BoundingBox2D(page_number=1, ymin=0, xmin=0, ymax=1001, xmax=500)

        # Document-level confidence is 9600, but one required field has 3500 bps -> triggers DOC-010!
        low_field_doc = PreClassifiedDocument(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            document_type="paystub",
            confidence_bps=9600,
            human_confirmed=True,
            document_effective_date=date(2026, 11, 20),
            gross_pay_cents=95_000,
            grounded_fields=[
                GroundedExtractedField(
                    field_name="gross_pay_cents",
                    raw_display_text="$950.00",
                    normalized_int_or_iso=95_000,
                    confidence_bps=3500,
                    box_2d=BoundingBox2D(page_number=1, ymin=300, xmin=80, ymax=380, xmax=490),
                )
            ],
        )
        res_010 = self.svc.evaluate_document(low_field_doc)
        self.assertEqual(res_010.sufficiency.overall_verdict, "NEEDS_REVIEW")
        self.assertEqual(res_010.sufficiency.gate_code, "DOC-010")
        assert res_010.submission is not None
        self.assertIn('viewBox="0 0 1000 1000"', res_010.submission.overlay_svg)
        self.assertIn("#b42318", res_010.submission.overlay_svg)  # Crimson stroke on <4000 bps box

        # Medium per-field confidence (6200 bps) triggers DOC-011 amber dashed SVG rect
        med_field_doc = PreClassifiedDocument(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            document_type="paystub",
            confidence_bps=9600,
            human_confirmed=True,
            document_effective_date=date(2026, 11, 20),
            gross_pay_cents=95_000,
            grounded_fields=[
                GroundedExtractedField(
                    field_name="gross_pay_cents",
                    raw_display_text="$950.00",
                    normalized_int_or_iso=95_000,
                    confidence_bps=6200,
                    box_2d=BoundingBox2D(page_number=1, ymin=300, xmin=80, ymax=380, xmax=490),
                )
            ],
        )
        res_011 = self.svc.evaluate_document(med_field_doc)
        self.assertEqual(res_011.sufficiency.overall_verdict, "NEEDS_REVIEW")
        self.assertEqual(res_011.sufficiency.gate_code, "DOC-011")
        assert res_011.submission is not None
        self.assertIn('stroke-dasharray="12,7"', res_011.submission.overlay_svg)

        app, mcp_srv = create_app_and_mcp(lambda: self.svc)
        from policy_system.work_a_case.staff_access import (
            StaffPrincipal,
            require_document_review_staff,
        )

        app.dependency_overrides[require_document_review_staff] = lambda: StaffPrincipal(
            subject="reviewer-test",
            role="caseworker",
            organization_id="pa_dhs",
        )
        client = TestClient(app)
        rq_html = client.get(
            "/review-queue",
            params={"inspect_id": res_011.record_id},
        )
        self.assertEqual(rq_html.status_code, 200)
        self.assertIn('viewBox="0 0 1000 1000"', rq_html.text)
        self.assertIn("[300, 80, 380, 490]", rq_html.text)

        # Static AST check across ALL domain modules confirming zero OCR imports & 14 MCP tools
        tools = list_mcp_tool_names(mcp_srv)
        self.assertGreaterEqual(len(tools), 14)
        mcp_rec = call_mcp_tool(mcp_srv,
            "solve_abductive_recourse",
            {
                "payload": {
                    "jurisdiction": "nm",
                    "as_of_date": "2026-11-29",
                    "unsat_rule_ids": ["abawd_monthly_hours_or_exemption"],
                    "verified_monthly_hours": 64,
                }
            },
        )
        self.assertFalse(mcp_rec.is_error)
        self.assertEqual(mcp_rec.structured["actions"][0]["signed_delta"], 16)
        repo_root = Path(__file__).resolve().parents[1]
        banned_ocr = {"pytesseract", "easyocr", "pdf2image", "pypdfium2", "doctr", "paddleocr"}
        excluded_rx = re.compile("".join(chr(c) for c in (48, 68, 97, 116, 97, 49)), flags=re.IGNORECASE)
        # GitHub main's local reader for the public document check is the one module allowed to
        # use local OCR; see test_24 in test_intake_and_perceplog_sufficiency.py.
        local_reader = repo_root / "src/policy_system/check_documents/local_document_reading.py"
        for pyf in (repo_root / "src").rglob("*.py"):
            if pyf == local_reader:
                continue
            tree = ast.parse(pyf.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertNotIn(a.name.split(".")[0].lower(), banned_ocr)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0].lower(), banned_ocr)
        for ext in ("*.py", "*.sql", "*.html", "*.md"):
            for fp in repo_root.rglob(ext):
                if "__pycache__" not in fp.parts:
                    self.assertIsNone(excluded_rx.search(fp.read_text(encoding="utf-8")))

    # Suite 27: CP-SAT Abductive Counterfactual Recourse (compute_minimal_abox_recourse)
    def test_27_cpsat_abductive_counterfactual_recourse(self) -> None:
        # 1. ABAWD 64h (< 80h) -> minimal delta +16h -> target 80h flips UNSAT to SAT
        ab_proof = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="nm",
            as_of_date=date(2026, 11, 29),
            proof_type="abawd_work_requirement",
            document_type="abawd_work_hours_log",
            target_programs=["SNAP"],
            verified_monthly_hours=64,
        )
        self.assertEqual(ab_proof.overall_verdict, "UNSAT")
        self.assertEqual(len(ab_proof.abductive_recourse), 1)
        act_ab = ab_proof.abductive_recourse[0]
        self.assertEqual(act_ab.variable_name, "verified_monthly_hours")
        self.assertEqual(act_ab.current_value, 64)
        self.assertEqual(act_ab.target_value, 80)
        self.assertEqual(act_ab.signed_delta, 16)

        # Apply exact solved target_value (80) back into prove_document_sufficiency -> flips to SAT!
        ab_cured = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="nm",
            as_of_date=date(2026, 11, 29),
            proof_type="abawd_work_requirement",
            document_type="abawd_work_hours_log",
            target_programs=["SNAP"],
            verified_monthly_hours=act_ab.target_value,
        )
        self.assertEqual(ab_cured.overall_verdict, "SAT")

        # 2. Texas 74-day-old paystub + $185 TWN variance -> joint multi-variable recourse!
        tx_joint = compute_minimal_abox_recourse(
            self.repo,
            jurisdiction="tx",
            as_of_date=date(2026, 11, 29),
            unsat_rule_ids=["income_doc_recency_within_limit", "tx_twn_monthly_variance_consistent"],
            document_age_days=74,
            reported_monthly_income_cents=218_500,
            electronic_wage_match_cents=200_000,  # $185 variance vs $150 TX limit
        )
        self.assertTrue(tx_joint.feasible)
        by_name = {a.variable_name: a for a in tx_joint.actions}
        self.assertEqual(by_name["document_age_days"].target_value, 60)
        self.assertEqual(by_name["document_age_days"].signed_delta, -14)
        self.assertEqual(by_name["twn_monthly_variance_cents"].target_value, 15_000)
        self.assertEqual(by_name["twn_monthly_variance_cents"].signed_delta, -3_500)

    def test_override_attestations_fail_closed_without_a_configured_key(self) -> None:
        with patch.dict(os.environ, {"POLICY_OVERRIDE_HMAC_SECRET": ""}, clear=False):
            rbac = HybridRBACEnforcer(repo=self.repo)
            supervisor = OIDCPrincipal(
                iss="https://identity.example.test",
                sub="supervisor-without-key",
                aud="policy-system-tests",
                agency_id="pa_dhs",
                role_code="supervisor",
                aal_level="AAL2",
                auth_time=1,
                iat=1,
                exp=2,
                nonce="test-nonce",
            )
            with self.assertRaisesRegex(RuntimeError, "override attestations are disabled"):
                rbac.sign_override_rationale(
                    supervisor,
                    record_id="document-1",
                    rationale_code="EMPLOYER_COLLATERAL_CONTACT",
                )

            ledger = DocumentSufficiencyLedger(self.repo)
            with self.assertRaisesRegex(RuntimeError, "override attestations are disabled"):
                ledger.apply_worker_review(
                    "missing-document",
                    "approve",
                    override_rationale_code="EMPLOYER_COLLATERAL_CONTACT",
                )

    # Suite 28: Segregated Presigned Storage, SSE-KMS Context Binding & WORM Immutability
    def test_28_segregated_presigned_storage_ssekms_and_worm(self) -> None:
        fti_database = patch.dict(os.environ, {"FTI_DATABASE_URL": "configured-for-test"})
        fti_database.start()
        self.addCleanup(fti_database.stop)
        s3 = S3KmsPresignedStorageAdapter(
            operational_bucket="test-operational-proofs",
            fti_bucket="test-fti-documents",
            operational_kms_key_arn="arn:aws:kms:us-east-1:000000000000:key/test-operational",
            fti_kms_key_arn="arn:aws:kms:us-east-1:000000000000:key/test-fti",
            region="us-east-1",
            access_key_id="test-access-key",
            secret_access_key="test-signing-material",
        )
        pdf_bytes = _make_pdf_bytes()
        sha_hex = hashlib.sha256(pdf_bytes).hexdigest()
        now = datetime(2026, 12, 1, 15, 0, 0, tzinfo=UTC)

        op_ticket = s3.create_upload_ticket(
            agency_id="pa_dhs",
            case_id="case-101",
            object_id="obj-op-1",
            is_fti=False,
            expected_mime_type="application/pdf",
            expected_sha256=sha_hex,
            now_utc=now,
        )
        fti_ticket = s3.create_upload_ticket(
            agency_id="pa_dhs",
            case_id="case-101",
            object_id="obj-fti-1",
            is_fti=True,
            expected_mime_type="application/pdf",
            expected_sha256=sha_hex,
            irc_authority_code="7216_vita",
            now_utc=now,
        )
        self.assertNotEqual(op_ticket.bucket, fti_ticket.bucket)
        self.assertNotEqual(op_ticket.kms_key_arn, fti_ticket.kms_key_arn)
        self.assertEqual(op_ticket.ttl_seconds, 300)
        self.assertEqual(fti_ticket.kms_encryption_context["irc_authority_code"], "7216_vita")
        self.assertIn("X-Amz-Signature=", fti_ticket.upload_url)
        self.assertIn("x-amz-server-side-encryption-aws-kms-key-id", fti_ticket.upload_url)

        # Missing FTI irc_authority_code fails closed
        with self.assertRaises(ValueError):
            s3.create_upload_ticket(
                agency_id="pa_dhs",
                case_id="case-101",
                object_id="obj-fti-bad",
                is_fti=True,
                expected_mime_type="application/pdf",
                expected_sha256=sha_hex,
            )

        # Upload succeeds with matching SHA-256 + SSE-KMS headers; tamper/checksum mismatch rejected
        with self.assertRaises(ValueError):
            s3.put_via_ticket(op_ticket, pdf_bytes + b"tamper", "application/pdf", now_utc=now)

        stored_meta = s3.put_via_ticket(
            fti_ticket,
            pdf_bytes,
            "application/pdf",
            provided_headers=fti_ticket.required_headers,
            now_utc=now,
        )
        self.assertEqual(stored_meta.worm_mode, "COMPLIANCE")

        # WORM Object Lock blocks overwrite and premature deletion
        with self.assertRaises(PermissionError):
            s3.put_via_ticket(fti_ticket, pdf_bytes, "application/pdf", now_utc=now)
        with self.assertRaises(PermissionError):
            s3.delete_object(is_fti=True, object_key=fti_ticket.object_key, now_utc=now)

        # Presigned GET omits SSE-KMS headers (per AWS S3 SSE-KMS spec) and expires after 120s
        dl_ticket = s3.create_download_ticket(
            is_fti=True, object_key=fti_ticket.object_key, now_utc=now
        )
        self.assertEqual(dl_ticket.ttl_seconds, 120)
        self.assertNotIn("x-amz-server-side-encryption", dl_ticket.download_url)
        self.assertEqual(s3.get_via_ticket(dl_ticket, now_utc=now + timedelta(seconds=60)), pdf_bytes)
        with self.assertRaises(PermissionError):
            s3.get_via_ticket(dl_ticket, now_utc=now + timedelta(seconds=121))

        # Verify LocalSignedFilesystemStorageAdapter parity
        local_adapter = LocalSignedFilesystemStorageAdapter()
        loc_up = local_adapter.create_upload_ticket(
            agency_id="phl_rev",
            case_id="case-202",
            object_id="obj-loc-1",
            is_fti=False,
            expected_mime_type="application/pdf",
            expected_sha256=sha_hex,
            now_utc=now,
        )
        local_adapter.put_via_ticket(loc_up, pdf_bytes, "application/pdf", now_utc=now)
        loc_dl = local_adapter.create_download_ticket(
            is_fti=False, object_key=loc_up.object_key, now_utc=now
        )
        self.assertEqual(local_adapter.get_via_ticket(loc_dl, now_utc=now), pdf_bytes)

    # Suite 29: Async Neurosymbolic Queue (SKIP LOCKED) & Pre-Warmed Solver Pool Resilience
    def test_29_async_skip_locked_queue_and_solver_pool_resilience(self) -> None:
        self.assertEqual(compute_recovery_backoff_ms(1), 100)
        self.assertEqual(compute_recovery_backoff_ms(4), 800)
        self.assertEqual(compute_recovery_backoff_ms(10), 5000)

        pool = PreWarmedCpSatPool(max_workers=2, solve_timeout_ms=120)
        self.assertEqual(pool.submit_and_wait(lambda x: x * 3, 14), 42)
        with self.assertRaises(TimeoutError):
            pool.submit_and_wait(lambda: time.sleep(0.35), timeout_ms=60)
        tel = pool.telemetry()
        self.assertEqual(tel.total_timed_out, 1)
        self.assertGreaterEqual(tel.recovery_restarts, 1)
        # Verify pool automatically recovered after timeout restart!
        self.assertEqual(pool.submit_and_wait(lambda: 99), 99)

        queue: NeurosymbolicIngestionQueue = self.svc.ingestion_queue
        self.assertIn("FOR UPDATE SKIP LOCKED", queue.postgres_skip_locked_sql)

        pdf_bytes = _make_pdf_bytes()
        sha_hex = hashlib.sha256(pdf_bytes).hexdigest()
        now = datetime(2026, 12, 1, 16, 0, 0, tzinfo=UTC)

        # Create 2 jobs -> test concurrent worker SKIP LOCKED non-duplication
        intent1 = queue.create_upload_intent(
            agency_id="pa_dhs",
            owner_sub="app-1",
            doc_metadata=PreClassifiedDocument(
                jurisdiction="pa",
                as_of_date=date(2026, 11, 29),
                document_type="paystub",
                document_effective_date=date(2026, 11, 20),
                gross_pay_cents=100_000,
                human_confirmed=True,
            ),
            expected_mime_type="application/pdf",
            expected_sha256=sha_hex,
            now_utc=now,
        )
        intent2 = queue.create_upload_intent(
            agency_id="pa_dhs",
            owner_sub="app-2",
            doc_metadata=PreClassifiedDocument(
                jurisdiction="pa",
                as_of_date=date(2026, 11, 29),
                document_type="paystub",
                document_effective_date=date(2026, 11, 20),
                gross_pay_cents=110_000,
                human_confirmed=True,
            ),
            expected_mime_type="application/pdf",
            expected_sha256=sha_hex,
            max_attempts=2,
            now_utc=now,
        )
        self.svc.storage.put_via_ticket(intent1.upload_ticket, pdf_bytes, "application/pdf", now_utc=now)
        self.svc.storage.put_via_ticket(intent2.upload_ticket, pdf_bytes, "application/pdf", now_utc=now)
        queue.commit_upload_and_enqueue(intent1.job.job_id, now_utc=now)
        queue.commit_upload_and_enqueue(intent2.job.job_id, now_utc=now)

        w1_claim = queue.claim_batch_skip_locked(worker_id="worker-A", batch_size=1, now_utc=now)
        w2_claim = queue.claim_batch_skip_locked(worker_id="worker-B", batch_size=1, now_utc=now)
        self.assertEqual(len(w1_claim), 1)
        self.assertEqual(len(w2_claim), 1)
        self.assertNotEqual(w1_claim[0].job_id, w2_claim[0].job_id)

        done1 = queue.process_claimed_job(w1_claim[0], now_utc=now)
        self.assertEqual(done1.status, "COMPLETED")
        self.assertEqual(
            done1.state_history,
            ["AWAITING_UPLOAD", "QUEUED", "EXTRACTING_VLM", "VERIFYING_CPSAT", "COMPLETED"],
        )

        # Simulate VLM/solver transient crash then dead-letter fail-closed to NEEDS_REVIEW
        retry_job = queue.process_claimed_job(
            w2_claim[0],
            simulate_failure=RuntimeError("VLM upstream 503"),
            now_utc=now,
        )
        self.assertEqual(retry_job.status, "QUEUED")
        self.assertEqual(retry_job.attempt_count, 1)

        reclaimed = queue.claim_batch_skip_locked(
            worker_id="worker-B",
            batch_size=1,
            now_utc=now + timedelta(seconds=10),
        )
        dead_job = queue.process_claimed_job(
            reclaimed[0],
            simulate_failure=RuntimeError("VLM upstream 503 again"),
            now_utc=now + timedelta(seconds=10),
        )
        self.assertEqual(dead_job.status, "DEAD_LETTER_NEEDS_REVIEW")
        self.assertIsNotNone(dead_job.result_record_id)
        dead_sub = next(
            s for s in self.svc.documents.submissions if s.submission_id == dead_job.result_record_id
        )
        self.assertEqual(dead_sub.sufficiency.overall_verdict, "NEEDS_REVIEW")

    # Suite 30: OIDC Core 1.0 + PKCE S256 & NIST SP 800-63B AAL1/AAL2/AAL3 Step-Up
    def test_30_oidc_pkce_s256_and_nist_aal_step_up(self) -> None:
        pkce = generate_pkce_pair(64)
        self.assertTrue(verify_pkce_s256(pkce.code_verifier, pkce.code_challenge, "S256"))
        with self.assertRaises(PermissionError):
            verify_pkce_s256(pkce.code_verifier, pkce.code_challenge, "plain")
        with self.assertRaises(PermissionError):
            verify_pkce_s256("wrong-verifier-" + ("a" * 40), pkce.code_challenge, "S256")

        now_s = 1_796_000_000
        # 1. ES256 hardware-key AAL3 admin token succeeds; syncable passkey at AAL3 fails!
        aal3_good = sign_oidc_jwt(
            {
                "iss": "https://idp.policy-system.gov",
                "sub": "admin-01",
                "aud": "tax-benefits-policy-system",
                "agency_id": "pa_dhs",
                "role_code": "platform_admin",
                "acr": "AAL3",
                "amr": ["pwd", "fido2_hw"],
                "irc_authorities": ["6103_l_7", "7216_vita"],
                "auth_time": now_s - 300,
                "iat": now_s - 60,
                "exp": now_s + 3600,
                "nonce": "n-aal3-ok",
            },
            self.ec_priv,
            kid="ec-k1",
            alg="ES256",
        )
        p_admin = self.oidc.verify_token(aal3_good, now_epoch=now_s, enforce_nonce_single_use=True)
        self.assertEqual(p_admin.aal_level, "AAL3")
        # Nonce replay rejected!
        with self.assertRaises(PermissionError):
            self.oidc.verify_token(aal3_good, now_epoch=now_s, enforce_nonce_single_use=True)

        aal3_synced_passkey = sign_oidc_jwt(
            {
                "iss": "https://idp.policy-system.gov",
                "sub": "admin-02",
                "aud": "tax-benefits-policy-system",
                "agency_id": "pa_dhs",
                "role_code": "platform_admin",
                "acr": "AAL3",
                "amr": ["pwd", "passkey_synced"],
                "auth_time": now_s - 60,
                "iat": now_s - 60,
                "exp": now_s + 3600,
                "nonce": "n-aal3-bad",
            },
            self.rsa_priv,
            kid="rsa-k1",
            alg="RS256",
        )
        with self.assertRaises(PermissionError):
            self.oidc.verify_token(aal3_synced_passkey, now_epoch=now_s)

        # 2. HTTP route enforcement: AAL1 applicant token blocked (403) on /review-queue and /api/v1/fti/extractions
        now_live = int(time.time())
        aal1_app_tok = sign_oidc_jwt(
            {
                "iss": "https://idp.policy-system.gov",
                "sub": "applicant-99",
                "aud": "tax-benefits-policy-system",
                "agency_id": "pa_dhs",
                "role_code": "applicant",
                "acr": "AAL1",
                "amr": ["pwd"],
                "auth_time": now_live - 30,
                "iat": now_live - 30,
                "exp": now_live + 1800,
                "nonce": "n-app-live",
            },
            self.rsa_priv,
            kid="rsa-k1",
            alg="RS256",
        )
        aal2_worker_tok = sign_oidc_jwt(
            {
                "iss": "https://idp.policy-system.gov",
                "sub": "worker-12",
                "aud": "tax-benefits-policy-system",
                "agency_id": "pa_dhs",
                "role_code": "eligibility_worker",
                "acr": "AAL2",
                "amr": ["pwd", "totp"],
                "irc_authorities": ["6103_l_7"],
                "auth_time": now_live - 30,
                "iat": now_live - 30,
                "exp": now_live + 1800,
                "nonce": "n-wk-live",
            },
            self.rsa_priv,
            kid="rsa-k1",
            alg="RS256",
        )
        app, _ = create_app_and_mcp(lambda: self.svc)
        app.state.oidc_runtime._metadata = {
            "issuer": "https://idp.policy-system.gov",
            "jwks_uri": "https://idp.policy-system.gov/jwks.json",
        }
        client = TestClient(app, base_url="https://testserver")

        rq_403 = client.get(
            "/review-queue", headers={"Authorization": f"Bearer {aal1_app_tok}"}
        )
        self.assertEqual(rq_403.status_code, 403)

        rq_200 = client.get(
            "/review-queue", headers={"Authorization": f"Bearer {aal2_worker_tok}"}
        )
        self.assertEqual(rq_200.status_code, 200)

        # Raw FTI export requires AAL3 -> AAL2 worker gets 403!
        fti_raw_403 = client.get(
            "/api/v1/fti/extractions?raw_export=true",
            headers={"Authorization": f"Bearer {aal2_worker_tok}"},
        )
        self.assertEqual(fti_raw_403.status_code, 403)

    # Suite 31: 21-Role Hybrid RBAC, user_program_scopes Non-Union Override & VITA / Goldberg SoD
    def test_31_hybrid_21_role_rbac_program_scopes_and_sod(self) -> None:
        self.assertEqual(len(ALL_21_ROLES), 21)
        rbac = HybridRBACEnforcer(repo=self.repo)
        now_s = int(time.time())

        def _principal(sub: str, role: str, agency: str = "pa_dhs", aal: str = "AAL2") -> object:
            tok = sign_oidc_jwt(
                {
                    "iss": "https://idp.policy-system.gov",
                    "sub": sub,
                    "aud": "tax-benefits-policy-system",
                    "agency_id": agency,
                    "role_code": role,
                    "acr": aal,
                    "amr": ["pwd", "fido2_hw"],
                    "irc_authorities": ["7216_vita"],
                    "auth_time": now_s - 10,
                    "iat": now_s - 10,
                    "exp": now_s + 1800,
                    "nonce": f"n-{sub}-{role}",
                },
                self.ec_priv,
                kid="ec-k1",
                alg="ES256",
            )
            return self.oidc.verify_token(tok, now_epoch=now_s)

        sup = _principal("sup-1", "supervisor")
        # 1. Lateral isolation: hierarchical supervisor does NOT inherit VITA quality review or ALJ!
        with self.assertRaises(PermissionError):
            rbac.check_program_access(sup, target_agency_id="pa_dhs", program_code="VITA")  # type: ignore[arg-type]
        with self.assertRaises(PermissionError):
            rbac.enforce_vita_quality_review_sod(sup, fti_record_id="fti-1")  # type: ignore[arg-type]

        # 2. Two-layer user_program_scopes override replaces role defaults with ZERO unioning
        worker = _principal("wk-restricted", "eligibility_worker")
        self.assertTrue(
            rbac.check_program_access(
                worker, target_agency_id="pa_dhs", program_code="LIHEAP", min_access="process"  # type: ignore[arg-type]
            )
        )
        rbac.set_user_program_scopes(
            [
                UserProgramScope(
                    agency_id="pa_dhs",
                    principal_sub="wk-restricted",
                    program_code="SNAP",
                    access_level="approve",
                    eligibility_certified=True,
                )
            ]
        )
        # SNAP upgraded to 'approve', while LIHEAP (previously in role defaults) now fails closed!
        self.assertTrue(
            rbac.check_program_access(
                worker, target_agency_id="pa_dhs", program_code="SNAP", min_access="approve"  # type: ignore[arg-type]
            )
        )
        with self.assertRaises(PermissionError):
            rbac.check_program_access(
                worker, target_agency_id="pa_dhs", program_code="LIHEAP", min_access="view"  # type: ignore[arg-type]
            )

        # 3. IRS Pub. 4012 VITA preparer != quality reviewer SoD
        vita_prep_qr = _principal("vita-same-person", "vita_quality_reviewer")
        rbac.record_vita_preparation("fti-ret-001", "vita-same-person")
        with self.assertRaises(PermissionError):
            rbac.enforce_vita_quality_review_sod(vita_prep_qr, fti_record_id="fti-ret-001")  # type: ignore[arg-type]
        vita_other_qr = _principal("vita-second-person", "vita_quality_reviewer")
        rbac.enforce_vita_quality_review_sod(vita_other_qr, fti_record_id="fti-ret-001")  # type: ignore[arg-type]

        # 4. Goldberg v. Kelly, 397 U.S. 254 (1970) fair-hearing impartial adjudicator SoD
        rbac.record_case_participation("pa_dhs", "case-goldberg-77", "staff-dual-9")
        tainted_ho = _principal("staff-dual-9", "hearing_officer")
        with self.assertRaises(PermissionError):
            rbac.enforce_goldberg_fair_hearing_sod(
                tainted_ho, agency_id="pa_dhs", case_id="case-goldberg-77"  # type: ignore[arg-type]
            )
        clean_alj = _principal("alj-impartial-4", "alj")
        rbac.enforce_goldberg_fair_hearing_sod(
            clean_alj, agency_id="pa_dhs", case_id="case-goldberg-77"  # type: ignore[arg-type]
        )

        # 5. QC Reviewer read-only SoD (7 CFR 275.11) + HMAC-signed caseworker override attestation
        qc = _principal("qc-1", "qc_reviewer")
        with self.assertRaises(PermissionError):
            rbac.check_program_access(
                qc, target_agency_id="pa_dhs", program_code="SNAP", min_access="process"  # type: ignore[arg-type]
            )
        att = rbac.sign_override_rationale(
            sup, record_id="doc-override-1", rationale_code="EMPLOYER_COLLATERAL_CONTACT"  # type: ignore[arg-type]
        )
        self.assertTrue(rbac.verify_override_attestation(att))

        # Overriding UNSAT without override_rationale_code fails; with code succeeds & logs to audit chain!
        unsat_res = self.svc.evaluate_document(
            PreClassifiedDocument(
                jurisdiction="pa",
                as_of_date=date(2026, 11, 29),
                document_type="paystub",
                document_effective_date=date(2026, 9, 1),  # stale
                gross_pay_cents=80_000,
                human_confirmed=True,
            )
        )
        with self.assertRaises(ValueError):
            self.svc.review_document_submission(
                DocumentReviewDecisionRequest(record_id=unsat_res.record_id, action="approve")
            )
        overridden = self.svc.review_document_submission(
            DocumentReviewDecisionRequest(
                record_id=unsat_res.record_id,
                action="approve",
                principal_sub="sup-1",
                override_rationale_code="EMPLOYER_COLLATERAL_CONTACT",
            )
        )
        self.assertEqual(overridden["sufficiency"]["overall_verdict"], "SAT")
        self.assertIsNotNone(overridden["override_hmac_sha256"])
        self.assertTrue(self.repo.verify_audit_chain().valid)

    # Suite 32: PostgreSQL FORCE ROW LEVEL SECURITY Catalog Check & Multi-Agency / FTI Row Isolation
    def test_32_multi_agency_and_fti_row_level_security(self) -> None:
        ddl_rep = verify_rls_catalog_coverage_from_sql()
        self.assertTrue(ddl_rep.passed, ddl_rep.detail)
        self.assertGreaterEqual(len(ddl_rep.checked_tables), 8)

        # Verify fail-closed live catalog check raises RuntimeError if any table lacks FORCE RLS
        class _MockCursor:
            def __init__(self, rows: list[tuple[str, bool, bool, int]]) -> None:
                self._rows = rows

            def __enter__(self) -> _MockCursor:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, sql: str, params: object = None) -> None:
                return None

            def fetchall(self) -> list[tuple[str, bool, bool, int]]:
                return self._rows

        class _MockConn:
            def __init__(self, rows: list[tuple[str, bool, bool, int]]) -> None:
                self._rows = rows

            def cursor(self) -> _MockCursor:
                return _MockCursor(self._rows)

        incomplete_rows = [(t, True, t != "fti_tax_extractions", 2) for t in ddl_rep.checked_tables]
        with self.assertRaises(RuntimeError):
            verify_postgres_live_rls_catalog(_MockConn(incomplete_rows))

        complete_rows = [(t, True, True, 2) for t in ddl_rep.checked_tables]
        live_ok = verify_postgres_live_rls_catalog(_MockConn(complete_rows))
        self.assertTrue(live_ok.passed)

        # Record rows across two agencies ('pa_dhs' and 'tx_hhsc') + two applicants + two IRC authorities
        self.svc.documents.evaluate_and_record(
            PreClassifiedDocument(
                agency_id="pa_dhs",
                owner_sub="app-pa-1",
                jurisdiction="pa",
                document_type="paystub",
                document_effective_date=date(2026, 11, 20),
                gross_pay_cents=90_000,
            )
        )
        self.svc.documents.evaluate_and_record(
            PreClassifiedDocument(
                agency_id="pa_dhs",
                owner_sub="app-pa-2",
                jurisdiction="pa",
                document_type="paystub",
                document_effective_date=date(2026, 11, 20),
                gross_pay_cents=95_000,
            )
        )
        self.svc.documents.evaluate_and_record(
            PreClassifiedDocument(
                agency_id="tx_hhsc",
                owner_sub="app-tx-1",
                jurisdiction="tx",
                document_type="paystub",
                document_effective_date=date(2026, 11, 20),
                gross_pay_cents=100_000,
            )
        )
        self.svc.documents.evaluate_and_record(
            PreClassifiedDocument(
                agency_id="pa_dhs",
                owner_sub="app-pa-1",
                jurisdiction="phl",
                document_type="W-2",
                tin_or_last4="4821",
                irc_authority_code="7216_vita",
                w2_box1_wages_cents=1_800_000,
            )
        )

        now_s = int(time.time())

        def _mk_p(sub: str, role: str, agency: str, aal: str, irc: list[str]) -> object:
            t = sign_oidc_jwt(
                {
                    "iss": "https://idp.policy-system.gov",
                    "sub": sub,
                    "aud": "tax-benefits-policy-system",
                    "agency_id": agency,
                    "role_code": role,
                    "acr": aal,
                    "amr": ["pwd", "fido2_hw"],
                    "irc_authorities": irc,
                    "auth_time": now_s - 5,
                    "iat": now_s - 5,
                    "exp": now_s + 900,
                    "nonce": f"rls-{sub}",
                },
                self.ec_priv,
                kid="ec-k1",
                alg="ES256",
            )
            return self.oidc.verify_token(t, now_epoch=now_s)

        p_app_pa1 = _mk_p("app-pa-1", "applicant", "pa_dhs", "AAL1", [])
        p_worker_pa_no_vita = _mk_p("wk-pa", "eligibility_worker", "pa_dhs", "AAL2", ["6103_l_7"])
        p_vita_pa = _mk_p("vita-pa", "vita_preparer", "pa_dhs", "AAL2", ["7216_vita"])
        p_vita_tx = _mk_p("vita-tx", "vita_preparer", "tx_hhsc", "AAL2", ["7216_vita"])

        # Applicant sees ONLY own operational submission (1 row), zero other PA rows, zero TX rows, zero FTI rows
        self.assertEqual(
            len(RLSRowFilter.filter_operational_rows(self.svc.documents.submissions, p_app_pa1)), 1  # type: ignore[arg-type]
        )
        self.assertEqual(
            len(RLSRowFilter.filter_fti_rows(self.svc.documents.fti_extractions, p_app_pa1)), 0  # type: ignore[arg-type]
        )

        # PA SNAP worker sees both PA operational submissions (2 rows), zero TX rows, and ZERO 7216_vita FTI rows!
        self.assertEqual(
            len(RLSRowFilter.filter_operational_rows(self.svc.documents.submissions, p_worker_pa_no_vita)), 2  # type: ignore[arg-type]
        )
        self.assertEqual(
            len(RLSRowFilter.filter_fti_rows(self.svc.documents.fti_extractions, p_worker_pa_no_vita)), 0  # type: ignore[arg-type]
        )

        # PA VITA preparer with 7216_vita authority sees PA W-2 FTI row; TX VITA preparer sees zero PA rows!
        self.assertEqual(
            len(RLSRowFilter.filter_fti_rows(self.svc.documents.fti_extractions, p_vita_pa)), 1  # type: ignore[arg-type]
        )
        self.assertEqual(
            len(RLSRowFilter.filter_fti_rows(self.svc.documents.fti_extractions, p_vita_tx)), 0  # type: ignore[arg-type]
        )

        stmts = build_postgres_rls_session_statements(p_vita_pa)  # type: ignore[arg-type]
        self.assertEqual(len(stmts), 5)
        self.assertEqual(stmts[0][1], ("pa_dhs",))
        self.assertEqual(stmts[4][1], ("7216_vita",))


if __name__ == "__main__":
    unittest.main()
