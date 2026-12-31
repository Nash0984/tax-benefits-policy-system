"""Regression tests for the audit-report security, atomicity, and caching fixes."""

from __future__ import annotations

import json
import os
import unittest
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from policy_system.check_documents.documents import PreClassifiedDocument
from policy_system.connect_software.api_models import (
    CreateUploadIntentRequest,
    QCFNS380ExportRequest,
    QCFNS380ReviewCreateRequest,
)
from policy_system.connect_software.http_api import create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts, PersonFact
from policy_system.settings import audit_logging_enabled_from_env
from policy_system.sign_in_and_access.authentication import export_ec_p256_public_jwk, sign_oidc_jwt
from policy_system.stored_records.repository import ChapterRevisionDraft, PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.policy_service import PolicyService
from policy_system.work_a_case.staff_access import StaffPrincipal, optional_oidc_staff_principal


def _mint_token(
    priv_key: ec.EllipticCurvePrivateKey,
    svc: PolicyService,
    *,
    sub: str,
    role_code: str,
    agency_id: str,
    aal_level: str = "AAL2",
) -> str:
    now_ts = int(datetime.now(UTC).timestamp())
    return sign_oidc_jwt(
        {
            "iss": "https://identity.example.test/realms/staff",
            "aud": "https://testserver/api",
            "sub": sub,
            "agency_id": agency_id,
            "role_code": role_code,
            "acr": aal_level,
            "amr": ["pwd", "fido2_hw"],
            "auth_time": now_ts - 5,
            "iat": now_ts - 5,
            "exp": now_ts + 300,
            "nonce": f"nonce-{sub}-{now_ts}",
        },
        priv_key,
        kid="fix-test-kid",
        alg="ES256",
    )


class TestSecurityAtomicityAuditAndCacheFixes(unittest.TestCase):
    def setUp(self) -> None:
        from policy_system.sign_in_and_access.authentication import OIDCTokenVerifier

        issuer = "https://identity.example.test/realms/staff"
        audience = "https://testserver/api"
        env = patch.dict(os.environ, {
            "OIDC_ISSUER_URL": issuer,
            "OIDC_CLIENT_ID": "unit-client",
            "OIDC_CLIENT_SECRET": "unit-client-secret",
            "SESSION_SECRET": "test-session-secret-not-for-deployment",
            "APP_BASE_URL": "https://testserver",
            "OIDC_AUDIENCE": audience,
            "PLATFORM_OWNER_ORGANIZATION_ID": "pa_dhs",
        })
        env.start()
        self.addCleanup(env.stop)
        self.repo = SeedSqlMemoryRepository()
        self.svc = PolicyService(self.repo)
        self.priv = ec.generate_private_key(ec.SECP256R1())
        self.verifier = OIDCTokenVerifier(
            expected_issuer=issuer,
            expected_audience=audience,
            jwks_keys=[export_ec_p256_public_jwk(self.priv.public_key(), kid="fix-test-kid")],
        )
        verifier_patch = patch(
            "policy_system.work_a_case.staff_access._verifier",
            return_value=self.verifier,
        )
        verifier_patch.start()
        self.addCleanup(verifier_patch.stop)
        self.app, _ = create_app_and_mcp(lambda: self.svc)
        self.app.state.oidc_runtime._metadata = {
            "issuer": issuer,
            "jwks_uri": f"{issuer}/jwks.json",
        }
        self.client = TestClient(self.app, base_url="https://testserver")

    def test_01_unauthenticated_studio_chapter_publish_rejected_with_401(self) -> None:
        draft = ChapterRevisionDraft(
            slug="pa-snap-bbce-200",
            program="SNAP",
            jurisdiction_code="pa",
            citation="55 Pa. Code sec. 501.7",
            title="Unauthorized Edit Attempt",
            effective_from=date(2026, 10, 1),
            effective_to=date(2027, 10, 1),
            public_summary="Summary.",
            practitioner_guide="Guide.",
            verbatim_authority="200% FPIG.",
            source_url="https://www.pa.gov/agencies/dhs/resources/snap",
        )
        resp = self.client.post("/api/v1/studio/chapters", json=jsonable_encoder(draft))
        self.assertEqual(resp.status_code, 401)

    def test_02_unauthenticated_qc_fns380_write_and_exports_rejected_with_401(self) -> None:
        members = [
            PersonFact(
                person_id="p1",
                age=30,
                is_primary_applicant=True,
                monthly_wages_cents=150_000,
                monthly_unearned_income_cents=0,
            )
        ]
        case = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 11, 27))
        create_req = QCFNS380ReviewCreateRequest(
            jurisdiction_code="pa",
            federal_fiscal_year=2027,
            sample_month="11/2026",
            case_id=10001,
            agency_worker_sub="worker-pa-1",
            qc_reviewer_sub="qc-pa-1",
            agency_members=members,
            agency_case=case,
            qc_verified_members=members,
            qc_verified_case=case,
        )
        export_req = QCFNS380ExportRequest(
            jurisdiction_code="pa",
            federal_fiscal_year=2027,
            sample_month="11/2026",
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/qc/fns380/reviews", json=jsonable_encoder(create_req)
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/qc/fns380/xml", json=jsonable_encoder(export_req)
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/qc/fns380/snapqcs", json=jsonable_encoder(export_req)
            ).status_code,
            401,
        )

    def test_03_partners_and_staff_fail_closed_and_accept_oidc_staff(self) -> None:
        saved_runtime = self.app.state.oidc_runtime
        self.app.state.oidc_runtime = None
        try:
            r_post = self.client.post(
                "/partners",
                data={
                    "case_reference": "CASE-100",
                    "activity_month": "2026-11",
                    "paid_work_hours": "80",
                },
                follow_redirects=False,
            )
            self.assertEqual(r_post.status_code, 503)
            r_staff = self.client.get("/staff", follow_redirects=False)
            self.assertEqual(r_staff.status_code, 503)
        finally:
            self.app.state.oidc_runtime = saved_runtime

        # A verified organization member can access staff and partner pages.
        oidc_staff = StaffPrincipal(
            subject="provider|staff-1",
            role="caseworker",
            organization_id="org_pa_dhs",
        )
        self.app.dependency_overrides[optional_oidc_staff_principal] = lambda: oidc_staff
        try:
            self.assertEqual(self.client.get("/staff").status_code, 200)
            self.assertEqual(self.client.get("/partners").status_code, 200)
            r_cert = self.client.post(
                "/partners",
                data={
                    "case_reference": "CASE-OIDC-1",
                    "activity_month": "2026-11",
                    "paid_work_hours": "84",
                },
            )
            self.assertEqual(r_cert.status_code, 200)
            self.assertIn("CASE-OIDC-1", r_cert.text)
        finally:
            self.app.dependency_overrides.pop(optional_oidc_staff_principal, None)

    def test_04_publish_chapter_revision_runs_inside_db_transaction(self) -> None:
        events: list[str] = []

        class _FakeCursor:
            def __enter__(self) -> _FakeCursor:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, sql: str, params: Any = None) -> None:
                events.append("execute")

            def fetchall(self) -> list[dict[str, Any]]:
                return [{"old_chapter_id": "00000000-0000-0000-0000-000000000001"}]

            def fetchone(self) -> dict[str, Any]:
                return {
                    "chapter_id": "00000000-0000-0000-0000-000000000002",
                    "slug": "pa-snap-bbce-200",
                    "program": "SNAP",
                    "jurisdiction_code": "pa",
                    "citation": "55 Pa. Code sec. 501.7",
                    "title": "Test",
                    "effective_from": date(2026, 10, 1),
                    "effective_to": date(2027, 10, 1),
                    "public_summary": "Summary",
                    "practitioner_guide": "Guide",
                    "verbatim_authority": "200% FPIG",
                    "source_url": "https://www.pa.gov/snap",
                }

        class _FakeConn:
            @contextmanager
            def transaction(self) -> Any:
                events.append("tx_begin")
                try:
                    yield
                    events.append("tx_commit")
                except BaseException:
                    events.append("tx_rollback")
                    raise

            def cursor(self, **kwargs: Any) -> _FakeCursor:
                return _FakeCursor()

        fake_repo = PolicyRepository.__new__(PolicyRepository)

        @contextmanager
        def _fake_checkout(use_fti: bool = False) -> Any:
            yield _FakeConn()

        fake_repo._checkout = _fake_checkout  # type: ignore[method-assign]
        draft = ChapterRevisionDraft(
            slug="pa-snap-bbce-200",
            program="SNAP",
            jurisdiction_code="pa",
            citation="55 Pa. Code sec. 501.7",
            title="Test",
            effective_from=date(2026, 10, 1),
            effective_to=date(2027, 10, 1),
            public_summary="Summary",
            practitioner_guide="Guide",
            verbatim_authority="200% FPIG",
            source_url="https://www.pa.gov/snap",
        )
        fake_repo.publish_chapter_revision(draft)
        self.assertEqual(events[0], "tx_begin")
        self.assertEqual(events[-1], "tx_commit")
        self.assertGreaterEqual(events.count("execute"), 3)

    def test_05_audit_logging_defaults_off_and_blocks_direct_repo_writes(self) -> None:
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": ""}):
            self.assertFalse(audit_logging_enabled_from_env())
            ev_id = self.repo.record_audit_event(
                workflow_role="caseworker",
                jurisdiction="pa",
                as_of_date=date(2026, 11, 27),
                as_of_recorded=datetime.now(UTC),
                input_payload={"federal_tax_refund_cents": 100_000},
                decision_output={"status": "ELIGIBLE"},
                citations_used=[],
            )
            self.assertEqual(ev_id, "")
            self.assertEqual(self.repo.audit_log, [])

        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            self.assertTrue(audit_logging_enabled_from_env())
            ev_id = self.repo.record_audit_event(
                workflow_role="caseworker",
                jurisdiction="pa",
                as_of_date=date(2026, 11, 27),
                as_of_recorded=datetime.now(UTC),
                input_payload={"agency_id": "pa_dhs"},
                decision_output={"status": "ELIGIBLE"},
                citations_used=[],
            )
            self.assertTrue(bool(ev_id))
            self.assertEqual(len(self.repo.audit_log), 1)

    def test_06_parameter_snapshot_cache_deduplicates_postgres_queries(self) -> None:
        query_count = 0

        class _FakeCursor:
            def __init__(self) -> None:
                self._last_sql = ""

            def __enter__(self) -> _FakeCursor:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, sql: str, params: Any = None) -> None:
                nonlocal query_count
                query_count += 1
                self._last_sql = sql

            def fetchall(self) -> list[dict[str, Any]]:
                if "FROM jurisdictions" in self._last_sql:
                    return [{"code": "pa"}, {"code": "us"}]
                if "FROM parameters" in self._last_sql:
                    return [
                        {
                            "param_id": "00000000-0000-0000-0000-000000000010",
                            "chapter_id": "00000000-0000-0000-0000-000000000011",
                            "jurisdiction_code": "pa",
                            "param_key": "snap_gross_income_limit_pct_fpig",
                            "dimension": "default",
                            "value_int": 20000,
                            "unit": "bps",
                            "effective_from": date(2026, 10, 1),
                            "effective_to": date(2027, 10, 1),
                            "citation": "55 Pa. Code sec. 501.7",
                            "source_quote": "200% FPIG",
                            "source_url": "https://www.pa.gov/snap",
                            "checked_date": date(2026, 10, 1),
                            "quote_sha256": "abc",
                        }
                    ]
                return []

        class _FakeConn:
            def cursor(self, **kwargs: Any) -> _FakeCursor:
                return _FakeCursor()

        fake_repo = PolicyRepository.__new__(PolicyRepository)

        @contextmanager
        def _fake_checkout(use_fti: bool = False) -> Any:
            yield _FakeConn()

        fake_repo._checkout = _fake_checkout  # type: ignore[method-assign]
        ts = datetime(2026, 11, 27, tzinfo=UTC)
        with fake_repo.parameter_snapshot_cache(recorded_ts=ts):
            for _ in range(5):
                res = fake_repo.resolve_parameters(
                    "pa", date(2026, 11, 27), [("snap_gross_income_limit_pct_fpig", "default")], ts
                )
                self.assertIn(("snap_gross_income_limit_pct_fpig", "default"), res)
        # 1 query for jurisdiction_chain + 1 query for all active parameters = 2 total
        self.assertEqual(query_count, 2)

    def test_07_document_upload_complete_and_worker_drain_require_auth(self) -> None:
        tok_pa = _mint_token(
            self.priv, self.svc, sub="worker-pa", role_code="eligibility_worker", agency_id="pa_dhs"
        )
        tok_tx = _mint_token(
            self.priv, self.svc, sub="worker-tx", role_code="eligibility_worker", agency_id="tx_hhsc"
        )
        intent_req = CreateUploadIntentRequest(
            document=PreClassifiedDocument(
                document_type="pay_stub",
                jurisdiction_code="pa",
                as_of_date=date(2026, 11, 27),
            ),
            expected_mime_type="application/pdf",
            expected_sha256="a" * 64,
        )
        intent_resp = self.client.post(
            "/api/v1/documents/upload-intent",
            headers={"Authorization": f"Bearer {tok_pa}"},
            json=jsonable_encoder(intent_req),
        )
        self.assertEqual(intent_resp.status_code, 200)
        job_id = intent_resp.json()["job"]["job_id"]

        # Unauthenticated calls fail with 401
        self.assertEqual(
            self.client.post(f"/api/v1/documents/upload-complete/{job_id}").status_code, 401
        )
        self.assertEqual(self.client.post("/api/v1/documents/worker/drain").status_code, 401)

        # Cross-agency commit fails with 403
        self.assertEqual(
            self.client.post(
                f"/api/v1/documents/upload-complete/{job_id}",
                headers={"Authorization": f"Bearer {tok_tx}"},
            ).status_code,
            403,
        )

        # Agency staff and AAL2 platform admins cannot drain the cross-agency queue.
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/worker/drain",
                headers={"Authorization": f"Bearer {tok_pa}"},
            ).status_code,
            403,
        )
        tok_admin_aal2 = _mint_token(
            self.priv,
            self.svc,
            sub="admin-aal2",
            role_code="platform_admin",
            agency_id="aps-policy-core",
            aal_level="AAL2",
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/worker/drain",
                headers={"Authorization": f"Bearer {tok_admin_aal2}"},
            ).status_code,
            403,
        )

        from policy_system.work_a_case.staff_access import require_staff_principal

        tok_admin_aal3 = _mint_token(
            self.priv,
            self.svc,
            sub="admin-aal3",
            role_code="platform_admin",
            agency_id="pa_dhs",
            aal_level="AAL3",
        )
        drain_ok = self.client.post(
            "/api/v1/documents/worker/drain",
            headers={"Authorization": f"Bearer {tok_admin_aal3}"},
        )
        self.assertEqual(drain_ok.status_code, 200)

        self.app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="provider|owner",
            role="owner",
            organization_id="owner-organization",
            aal_level="AAL3",
        )
        try:
            self.assertEqual(self.client.post("/api/v1/documents/worker/drain").status_code, 403)
        finally:
            self.app.dependency_overrides.pop(require_staff_principal, None)

    def test_07a_applicant_uploads_are_identity_bound_and_not_staff_access(self) -> None:
        applicant_a = _mint_token(
            self.priv, self.svc, sub="resident-a", role_code="applicant", agency_id="pa_dhs",
        )
        applicant_b = _mint_token(
            self.priv, self.svc, sub="resident-b", role_code="applicant", agency_id="pa_dhs",
        )
        request = CreateUploadIntentRequest(
            document=PreClassifiedDocument(
                document_type="pay_stub",
                jurisdiction_code="pa",
                as_of_date=date(2026, 11, 27),
            ),
            expected_mime_type="application/pdf",
            expected_sha256="c" * 64,
        )
        headers_a = {"Authorization": f"Bearer {applicant_a}"}
        headers_b = {"Authorization": f"Bearer {applicant_b}"}

        # No identity means no raw-file analysis or upload ticket.
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/analyze",
                content=b"not read",
                headers={"Content-Type": "image/png"},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/upload-intent",
                json=jsonable_encoder(request),
            ).status_code,
            401,
        )

        intent_a = self.client.post(
            "/api/v1/documents/upload-intent",
            headers=headers_a,
            json=jsonable_encoder(request),
        )
        intent_b = self.client.post(
            "/api/v1/documents/upload-intent",
            headers=headers_b,
            json=jsonable_encoder(request),
        )
        self.assertEqual(intent_a.status_code, 200, intent_a.text)
        self.assertEqual(intent_b.status_code, 200, intent_b.text)
        job_a = intent_a.json()["job"]
        job_b = intent_b.json()["job"]
        self.assertEqual(job_a["agency_id"], "pa_dhs")
        self.assertEqual(job_a["owner_sub"], "resident-a")
        self.assertTrue(job_a["case_id"].startswith("unlinked-case-"))
        self.assertTrue(job_a["person_id"].startswith("unlinked-person-"))
        linked_request = CreateUploadIntentRequest(
            document=PreClassifiedDocument(
                document_type="pay_stub",
                jurisdiction="pa",
                as_of_date=date(2026, 11, 27),
                case_id="another-person-case",
            ),
            expected_mime_type="application/pdf",
            expected_sha256="e" * 64,
        )
        unlinked_upload = self.client.post(
            "/api/v1/documents/upload-intent",
            headers=headers_a,
            json=jsonable_encoder(linked_request),
        )
        self.assertEqual(unlinked_upload.status_code, 200, unlinked_upload.text)
        unlinked_job = unlinked_upload.json()["job"]
        self.assertNotEqual(unlinked_job["case_id"], "another-person-case")
        self.assertTrue(unlinked_job["case_id"].startswith("unlinked-case-"))

        with patch.object(
            self.svc.ingestion_queue,
            "commit_upload_and_enqueue",
            side_effect=lambda job_id: self.svc.ingestion_queue.get_job(job_id),
        ) as commit:
            own_upload = self.client.post(
                f"/api/v1/documents/upload-complete/{job_a['job_id']}",
                headers=headers_a,
            )
            other_upload = self.client.post(
                f"/api/v1/documents/upload-complete/{job_b['job_id']}",
                headers=headers_a,
            )
        self.assertEqual(own_upload.status_code, 200, own_upload.text)
        self.assertEqual(other_upload.status_code, 403)
        commit.assert_called_once_with(job_a["job_id"])

        # Applicant accounts can upload their own files but cannot access staff-only queue work.
        self.assertEqual(
            self.client.post("/api/v1/documents/worker/drain", headers=headers_a).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/review-decision",
                headers=headers_a,
                json={"record_id": "not-a-record", "action": "approve"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get("/api/v1/documents/telemetry").status_code, 401)

        partner_token = _mint_token(
            self.priv,
            self.svc,
            sub="partner-upload-denied",
            role_code="community_navigator",
            agency_id="pa_dhs",
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/upload-intent",
                headers={"Authorization": f"Bearer {partner_token}"},
                json=jsonable_encoder(request),
            ).status_code,
            403,
        )

    def test_07b_resident_browser_session_uses_same_oidc_cookie_and_origin_guard(self) -> None:
        from policy_system.sign_in_and_access.oidc_sign_in import (
            SESSION_COOKIE,
            OIDCSessionMiddleware,
        )

        now = int(datetime.now(UTC).timestamp())
        middleware = OIDCSessionMiddleware(
            lambda _scope, _receive, _send: None,
            secret="test-session-secret-not-for-deployment",
        )
        cookie_value = middleware.fernet.encrypt(json.dumps({
            "uploader": {
                "subject": "resident-cookie",
                "actor_type": "resident",
                "organization_id": "pa_dhs",
                "aal_level": "AAL1",
                "amr": ["pwd"],
                "auth_time": now,
                "expires_at": now + 600,
            },
        }).encode("utf-8")).decode("ascii")
        self.client.cookies.set(SESSION_COOKIE, cookie_value)
        request = CreateUploadIntentRequest(
            document=PreClassifiedDocument(
                document_type="pay_stub",
                jurisdiction_code="pa",
                as_of_date=date(2026, 11, 27),
            ),
            expected_mime_type="application/pdf",
            expected_sha256="d" * 64,
        )

        created = self.client.post(
            "/api/v1/documents/upload-intent",
            headers={"Origin": "https://testserver"},
            json=jsonable_encoder(request),
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["job"]["owner_sub"], "resident-cookie")

        foreign_origin = self.client.post(
            "/api/v1/documents/upload-intent",
            headers={"Origin": "https://attacker.example"},
            json=jsonable_encoder(request),
        )
        self.assertEqual(foreign_origin.status_code, 403)
        self.assertEqual(
            self.client.post(
                "/api/v1/documents/worker/drain",
                headers={"Origin": "https://testserver"},
            ).status_code,
            401,
        )
        self.client.cookies.clear()

    def test_08_chunked_upload_over_limit_rejected_with_413(self) -> None:
        def _chunks() -> Any:
            yield b"a" * 64
            yield b"b" * 64

        with patch.dict(os.environ, {"POLICY_MAX_HTTP_BODY_BYTES": "100"}):
            resp = self.client.post(
                "/api/v1/evaluate",
                content=_chunks(),
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(resp.status_code, 413)

    def test_09_ingestion_jobs_persist_in_repository_across_workers(self) -> None:
        from policy_system.check_documents.ingestion_worker import NeurosymbolicIngestionQueue

        worker_a = NeurosymbolicIngestionQueue(
            repo=self.repo,
            storage=self.svc.storage,
            ledger=self.svc.documents,
            solver_pool=self.svc.solver_pool,
        )
        worker_b = NeurosymbolicIngestionQueue(
            repo=self.repo,
            storage=self.svc.storage,
            ledger=self.svc.documents,
            solver_pool=self.svc.solver_pool,
        )
        metadata = PreClassifiedDocument(
            document_type="paystub",
            jurisdiction="pa",
            as_of_date=date(2026, 11, 27),
            application_stage="renewal",
            target_programs=["SNAP"],
            extraction_mode="multimodal_zero_ocr",
            external_ai_consent=True,
            confidence_bps=8250,
            human_confirmed=False,
            tin_or_last4="4872",
            irc_7216_consent_signed=True,
            gross_pay_cents=7654321,
        )
        intent = worker_a.create_upload_intent(
            agency_id="pa_dhs",
            owner_sub="worker-pa",
            doc_metadata=metadata,
            expected_mime_type="application/pdf",
            expected_sha256="b" * 64,
        )
        # A separate worker must recover every fact, not just the queue identifiers.
        loaded = worker_b.get_job(intent.job.job_id)
        self.assertEqual(loaded.job_id, intent.job.job_id)
        self.assertEqual(loaded.agency_id, "pa_dhs")
        self.assertEqual(loaded.as_of_date, date(2026, 11, 27))
        self.assertTrue(loaded.irc_7216_consent_signed)
        self.assertTrue(loaded.document_metadata["external_ai_consent"])
        self.assertEqual(worker_b._resolve_doc_template(loaded), metadata)
        self.assertFalse(hasattr(worker_a, "_jobs"))

        loaded.status = "QUEUED"
        loaded.state_history.append("QUEUED")
        worker_a._save_job(loaded)
        claim_a = worker_a.claim_batch_skip_locked(worker_id="worker-a", now_utc=datetime.now(UTC))
        claim_b = worker_b.claim_batch_skip_locked(worker_id="worker-b", now_utc=datetime.now(UTC))
        self.assertEqual([item.job_id for item in claim_a], [intent.job.job_id])
        self.assertEqual(claim_b, [])
        self.assertEqual(claim_a[0].document_metadata, metadata.model_dump(mode="json"))

        terminal = worker_a.get_job(intent.job.job_id)
        terminal.status = "COMPLETED"
        terminal.state_history.append("COMPLETED")
        worker_a._save_job(terminal)
        completed = worker_b.get_job(intent.job.job_id)
        self.assertIsNone(completed.document_metadata)
        self.assertIsNone(completed.as_of_date)
        self.assertFalse(completed.irc_7216_consent_signed)
        self.assertEqual(
            completed.state_history,
            ["AWAITING_UPLOAD", "QUEUED", "EXTRACTING_VLM", "COMPLETED"],
        )


if __name__ == "__main__":
    unittest.main()
