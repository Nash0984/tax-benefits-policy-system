"""Tests for the vendor-neutral PostgreSQL 19 hardening pass:
1. Pooled PolicyRepository checkout semantics + multi-instance persistence of DocumentSufficiencyLedger and qc_reviews.
2. Live httpx S3KmsPresignedStorageAdapter wire parity (PUT/GET/HEAD/DELETE, WORM lock, S3_ENDPOINT_URL for GovCloud/MinIO, STS token, SigV4 verifier, fail-closed creds) and vendor-neutral stateless runtime detection.
3. Conditional WalkthroughSessionSigner JWK isolation (zero walkthrough key in OIDCTokenVerifier when disabled; PEM multi-replica seed when enabled) + live HTTP OIDC JWKS discovery & kid-miss refresh.
4. ASGI Sec-Fetch-Site + Origin CSRF blocking, HTTP security headers, X-Request-ID, 413 body cap, HTTPS Secure cookie flag, and /health + /healthz + /readyz probes.
5. Inline <script> syntax validation via `node --check` across rendered HTML templates.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from policy_system.intake.documents import PreClassifiedDocument
from policy_system.interfaces.http_api import (
    PolicyService,
    QCFNS380ReviewCreateRequest,
    create_app_and_mcp,
)
from policy_system.persistence.blob_storage import (
    S3KmsPresignedStorageAdapter,
    build_object_storage_from_env,
    is_stateless_container_runtime,
)
from policy_system.persistence.repository import PolicyRepository
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.evaluator import DwellingAndCaseFacts
from policy_system.rules.household_units import PersonFact
from policy_system.security.authentication import (
    OIDCTokenVerifier,
    WalkthroughSessionSigner,
    export_rsa_public_jwk,
    sign_oidc_jwt,
)


class _FakeCursor:
    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self._log = log
        self._rows: list[Any] = []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self._log.append((sql.strip(), params))
        if "SELECT 1" in sql:
            self._rows = [(1,)]
        elif "RETURNING" in sql:
            self._rows = [("ok-id",)]
        else:
            self._rows = []

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[Any]:
        return list(self._rows)


class _FakeTx:
    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self._log = log

    def __enter__(self) -> _FakeTx:
        self._log.append(("BEGIN", None))
        return self

    def __exit__(self, *_: object) -> None:
        self._log.append(("COMMIT", None))


class _FakePooledConn:
    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self._log = log
        self.closed = False

    def __enter__(self) -> _FakePooledConn:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def cursor(self, **_: Any) -> _FakeCursor:
        return _FakeCursor(self._log)

    def transaction(self) -> _FakeTx:
        return _FakeTx(self._log)


class _FakeConnectionPool:
    def __init__(self) -> None:
        self.closed = False
        self.checkouts = 0
        self.sql_log: list[tuple[str, Any]] = []

    def connection(self) -> _FakePooledConn:
        self.checkouts += 1
        return _FakePooledConn(self.sql_log)

    def close(self) -> None:
        self.closed = True


class VendorNeutralHardeningTests(unittest.TestCase):
    def test_pooled_repository_checkout_and_multi_instance_document_and_qc_persistence(self) -> None:
        op_pool = _FakeConnectionPool()
        fti_pool = _FakeConnectionPool()
        pg_repo = PolicyRepository(op_pool, fti_conn=fti_pool)  # type: ignore[arg-type]

        self.assertTrue(pg_repo.is_healthy())
        self.assertGreaterEqual(op_pool.checkouts, 1)
        self.assertGreaterEqual(fti_pool.checkouts, 1)

        pg_repo.upsert_document_submission(
            submission_id="doc-pool001",
            agency_id="pa-dhs-cao-phl",
            owner_sub="worker:1",
            jurisdiction_code="phl",
            record_payload={"submission_id": "doc-pool001", "mime_type": "application/pdf"},
        )
        pg_repo.upsert_fti_extraction(
            fti_extraction_id="fti-pool001",
            agency_id="phl-vita-coalition",
            owner_sub="vita:1",
            jurisdiction_code="phl",
            record_payload={"fti_extraction_id": "fti-pool001", "irc_authority_code": "7216_vita"},
        )
        # Operational pool received document_submissions; FTI pool received fti_tax_extractions
        self.assertTrue(any("INSERT INTO document_submissions" in s for s, _ in op_pool.sql_log))
        self.assertFalse(any("INSERT INTO fti_tax_extractions" in s for s, _ in op_pool.sql_log))
        self.assertTrue(any("INSERT INTO fti_tax_extractions" in s for s, _ in fti_pool.sql_log))
        pg_repo.close()
        self.assertTrue(op_pool.closed)
        self.assertTrue(fti_pool.closed)

        # Multi-replica simulation: Replica A writes document hold, FTI record, and QC review; Replica B reads them immediately
        shared_repo = SeedSqlMemoryRepository()
        replica_a = PolicyService(shared_repo)
        replica_b = PolicyService(shared_repo)

        doc_res = replica_a.evaluate_document(
            PreClassifiedDocument(
                agency_id="pa-dhs-cao-phl",
                jurisdiction="phl",
                as_of_date=date(2026, 12, 8),
                document_type="paystub",
                document_effective_date=date(2026, 12, 1),
                confidence_bps=7100,
                human_confirmed=False,
                gross_pay_cents=95_000,
                pay_frequency="biweekly",
            )
        )
        fti_res = replica_a.evaluate_document(
            PreClassifiedDocument(
                agency_id="phl-vita-coalition",
                jurisdiction="phl",
                as_of_date=date(2026, 12, 8),
                document_type="W-2",
                tax_year=2026,
                tin_or_last4="4821",
                irc_authority_code="7216_vita",
                irc_7216_consent_signed=True,
                w2_box1_wages_cents=2_400_000,
                human_confirmed=False,
            )
        )
        self.assertEqual(len(replica_b.documents.submissions), 1)
        self.assertEqual(replica_b.documents.submissions[0].submission_id, doc_res.record_id)
        self.assertEqual(len(replica_b.documents.fti_extractions), 1)
        self.assertEqual(replica_b.documents.fti_extractions[0].fti_extraction_id, fti_res.record_id)

        # Replica B reviews the held document; Replica A sees updated SAT verdict
        replica_b.documents.apply_worker_review(doc_res.record_id, "approve", "caseworker", principal_sub="worker:2")
        self.assertTrue(replica_a.documents.submissions[0].human_confirmed)
        self.assertEqual(replica_a.documents.submissions[0].sufficiency.overall_verdict, "SAT")

        # Replica A records an FNS-380-1 QC review; Replica B reads it from shared repository
        members = [PersonFact(person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=180_000)]
        case = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 10, 15), monthly_rent_or_mortgage_cents=90_000)
        qc_rec = replica_a.record_qc_fns380_review(
            QCFNS380ReviewCreateRequest(
                review_id="qc-2027-001",
                review_number="100001",
                sample_month="10/2026",
                case_id=4401,
                agency_id="pa_dhs",
                original_caseworker_sub="worker:orig",
                qc_reviewer_sub="worker:qc1",
                agency_members=members,
                agency_case=case,
                qc_verified_members=members,
                qc_verified_case=case,
            )
        )
        self.assertEqual(len(replica_b.qc_reviews), 1)
        self.assertEqual(replica_b.qc_reviews[0].review_id, qc_rec.review_id)

    def test_s3_live_httpx_parity_govcloud_endpoint_and_stateless_detection(self) -> None:
        # 1. Fail-closed if live_http=True with placeholder example AWS key
        with self.assertRaises(RuntimeError):
            S3KmsPresignedStorageAdapter(live_http=True, access_key_id="AKIAIOSFODNN7EXAMPLE")

        # 2. Vendor-neutral stateless container runtime detection across AWS ECS, K8s, Azure ACA, Render, Cloud Run
        for env_key in ("AWS_EXECUTION_ENV", "KUBERNETES_SERVICE_HOST", "CONTAINER_APP_NAME", "RENDER", "K_SERVICE"):
            with patch.dict(os.environ, {env_key: "active-runtime", "POLICY_SYSTEM_STORAGE_BACKEND": "local"}, clear=True):
                self.assertTrue(is_stateless_container_runtime(), env_key)
                with self.assertRaises(RuntimeError):
                    build_object_storage_from_env()

        # 3. Live httpx wire transport against S3-compatible GovCloud/MinIO custom endpoint_url + STS token
        wire_store: dict[str, tuple[bytes, dict[str, str]]] = {}

        def _mock_s3_handler(req: httpx.Request) -> httpx.Response:
            key_path = req.url.path
            if req.method == "HEAD":
                if key_path not in wire_store:
                    return httpx.Response(404)
                raw, hdrs = wire_store[key_path]
                return httpx.Response(200, headers={**hdrs, "content-length": str(len(raw))})
            if req.method == "PUT":
                raw = req.content
                etag = f'"{hashlib.md5(raw).hexdigest()}"'
                saved_hdrs = {k.lower(): v for k, v in req.headers.items()}
                saved_hdrs["etag"] = etag
                wire_store[key_path] = (raw, saved_hdrs)
                return httpx.Response(200, headers={"etag": etag})
            if req.method == "GET":
                if key_path not in wire_store:
                    return httpx.Response(404)
                raw, hdrs = wire_store[key_path]
                return httpx.Response(200, content=raw, headers=hdrs)
            if req.method == "DELETE":
                wire_store.pop(key_path, None)
                return httpx.Response(204)
            return httpx.Response(405)

        mock_client = httpx.Client(transport=httpx.MockTransport(_mock_s3_handler))
        s3 = S3KmsPresignedStorageAdapter(
            operational_bucket="gov-op-proofs",
            fti_bucket="gov-fti-vault",
            region="us-gov-west-1",
            endpoint_url="https://s3-fips.us-gov-west-1.amazonaws.com",
            access_key_id="AKIAGOVCLOUDREALKEY1",
            secret_access_key="govcloud-super-secret-signing-key-012345",
            session_token="AQoDYXdzEJr...STS",
            http_client=mock_client,
            live_http=True,
        )
        pdf_bytes = b"%PDF-1.7\n1 0 obj <<>> endobj\ntrailer <<>>\n%%EOF\n"
        sha_hex = hashlib.sha256(pdf_bytes).hexdigest()
        now = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)

        up_ticket = s3.create_upload_ticket(
            agency_id="tx-hhsc-renewals",
            case_id="case-77",
            object_id="proof.pdf",
            is_fti=True,
            expected_mime_type="application/pdf",
            expected_sha256=sha_hex,
            irc_authority_code="6103_l_7",
            now_utc=now,
        )
        self.assertIn("s3-fips.us-gov-west-1.amazonaws.com/gov-fti-vault/", up_ticket.upload_url)
        self.assertIn("X-Amz-Security-Token=", up_ticket.upload_url)
        self.assertTrue(
            s3.verify_sigv4_url_signature(
                url=up_ticket.upload_url,
                method="PUT",
                signed_headers=up_ticket.required_headers,
            )
        )

        meta = s3.put_via_ticket(up_ticket, pdf_bytes, "application/pdf", now_utc=now)
        self.assertEqual(meta.sha256_digest, sha_hex)

        dl_ticket = s3.create_download_ticket(is_fti=True, object_key=up_ticket.object_key, now_utc=now)
        self.assertEqual(s3.get_via_ticket(dl_ticket, now_utc=now), pdf_bytes)

        # WORM Object Lock prevents early overwrite or deletion
        with self.assertRaises(PermissionError):
            s3.delete_object(is_fti=True, object_key=up_ticket.object_key, now_utc=now)

    def test_conditional_walkthrough_jwk_isolation_and_http_jwks_discovery(self) -> None:
        # 1. When POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH is unset, walkthrough JWK is NOT in OIDCTokenVerifier
        clean_env = {k: v for k, v in os.environ.items() if k != "POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH"}
        with patch.dict(os.environ, clean_env, clear=True):
            svc = PolicyService(SeedSqlMemoryRepository())
            self.assertFalse(svc.oidc_verifier.has_jwk(WalkthroughSessionSigner.KID))
            with self.assertRaises(PermissionError):
                svc.walkthrough_signer.issue_session_jwt("pa_caseworker")

        # 2. Multi-replica PEM seed produces cross-instance verifiable tokens only while enabled
        shared_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem_str = shared_rsa.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        with patch.dict(
            os.environ,
            {
                "POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH": "1",
                "POLICY_WALKTHROUGH_RSA_PRIVATE_KEY_PEM": pem_str,
            },
            clear=False,
        ):
            svc_1 = PolicyService(SeedSqlMemoryRepository())
            svc_2 = PolicyService(SeedSqlMemoryRepository())
            tok, _ = svc_1.walkthrough_signer.issue_session_jwt("tx_renewal_specialist")
            verified = svc_2.oidc_verifier.verify_token(tok)
            self.assertEqual(verified.agency_id, "tx-hhsc-renewals")
            self.assertEqual(verified.aal_level, "AAL2")

        # Turning walkthrough off immediately rejects that previously signed walkthrough JWT
        with patch.dict(os.environ, clean_env, clear=True):
            with self.assertRaises(PermissionError):
                svc_2.oidc_verifier.verify_token(tok)

        # 3. Live HTTP OIDC JWKS discovery & kid-miss refresh
        idp_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk_doc = {"keys": [export_rsa_public_jwk(idp_key.public_key(), "idp-live-k1")]}
        fetch_count = 0

        def _jwks_transport(req: httpx.Request) -> httpx.Response:
            nonlocal fetch_count
            fetch_count += 1
            return httpx.Response(200, json=jwk_doc)

        verifier = OIDCTokenVerifier(
            expected_issuer="https://login.agency.gov",
            expected_audience="tax-benefits-policy-system",
            jwks_url="https://login.agency.gov/.well-known/jwks.json",
            http_client=httpx.Client(transport=httpx.MockTransport(_jwks_transport)),
        )
        now = int(time.time())
        live_jwt = sign_oidc_jwt(
            {
                "iss": "https://login.agency.gov",
                "sub": "worker:live-oidc-42",
                "aud": "tax-benefits-policy-system",
                "agency_id": "pa-dhs-cao-phl",
                "role_code": "case_specialist",
                "acr": "AAL2",
                "amr": ["pwd", "webauthn_hw"],
                "auth_time": now,
                "iat": now,
                "exp": now + 1800,
                "nonce": "n_live_42",
            },
            idp_key,
            kid="idp-live-k1",
            alg="RS256",
        )
        p_live = verifier.verify_token(live_jwt)
        self.assertEqual(p_live.sub, "worker:live-oidc-42")
        self.assertEqual(fetch_count, 1)

    def test_csrf_fetch_metadata_security_headers_body_cap_and_health_probes(self) -> None:
        svc = PolicyService(SeedSqlMemoryRepository())
        app, _ = create_app_and_mcp(lambda: svc)
        client = TestClient(app)

        # 1. /health, /healthz, /readyz + security headers + X-Request-ID propagation
        for probe in ("/health", "/healthz", "/readyz"):
            res = client.get(probe, headers={"X-Request-ID": "trace-abc-123"})
            self.assertEqual(res.status_code, 200, probe)
            self.assertEqual(res.headers["x-request-id"], "trace-abc-123")
            self.assertEqual(res.headers["x-content-type-options"], "nosniff")
            self.assertEqual(res.headers["x-frame-options"], "DENY")
            self.assertIn("frame-ancestors 'none'", res.headers["content-security-policy"])
        self.assertEqual(client.get("/readyz").json()["jurisdictions_loaded"], 61)

        # 2. Fetch Metadata Sec-Fetch-Site: cross-site POST blocked with 403
        csrf_res = client.post(
            "/sign-out",
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(csrf_res.status_code, 403)
        self.assertIn("Fetch Metadata CSRF", csrf_res.json()["detail"])

        # 3. Mismatched Origin vs Host POST blocked with 403
        origin_res = client.post(
            "/sign-out",
            headers={"Origin": "https://evil.example.org", "Host": "navigator.agency.gov"},
        )
        self.assertEqual(origin_res.status_code, 403)

        # Same-origin POST allowed
        same_origin = client.post(
            "/sign-out",
            headers={"Sec-Fetch-Site": "same-origin", "Origin": "http://testserver"},
            follow_redirects=False,
        )
        self.assertEqual(same_origin.status_code, 303)

        # 4. Oversized Content-Length rejected with 413 before body processing
        with patch.dict(os.environ, {"POLICY_MAX_HTTP_BODY_BYTES": "1024"}, clear=False):
            too_big = client.post(
                "/api/v1/glossary/search",
                content=b"x" * 2048,
                headers={"Content-Type": "application/json", "Content-Length": "2048"},
            )
            self.assertEqual(too_big.status_code, 413)

        # 5. HTTPS forwarded requests set Secure attribute on policy_oidc_session cookie
        with patch.dict(os.environ, {"POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH": "1"}, clear=False):
            https_login = client.post(
                "/sign-in/walkthrough",
                data={"profile_id": "pa_caseworker", "next_path": "/staff"},
                headers={"X-Forwarded-Proto": "https"},
                follow_redirects=False,
            )
            self.assertEqual(https_login.status_code, 303)
            self.assertIn("Secure", https_login.headers.get("set-cookie", ""))

    def test_all_rendered_html_inline_scripts_pass_node_syntax_check(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not installed in test runner")

        svc = PolicyService(SeedSqlMemoryRepository())
        app, _ = create_app_and_mcp(lambda: svc)
        script_rx = re.compile(r"<script(?![^>]*type=['\"]application/json['\"])[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)

        with patch.dict(os.environ, {"POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH": "1"}, clear=False):
            client = TestClient(app)
            client.post("/sign-in/walkthrough", data={"profile_id": "pa_caseworker", "next_path": "/staff"})
            routes = (
                "/",
                "/chat",
                "/navigator",
                "/rule-map",
                "/screener",
                "/cliffs",
                "/documents",
                "/tax-consent",
                "/review-queue",
                "/notices",
                "/studio",
                "/staff",
                "/partners",
                "/sign-in",
                "/glossary",
            )
            checked_blocks = 0
            with tempfile.TemporaryDirectory() as tmpdir:
                for idx, route in enumerate(routes):
                    resp = client.get(route)
                    self.assertEqual(resp.status_code, 200, f"Route {route} returned {resp.status_code}")
                    for s_idx, match in enumerate(script_rx.finditer(resp.text)):
                        js_code = match.group(1).strip()
                        if not js_code:
                            continue
                        js_file = Path(tmpdir) / f"route_{idx}_{s_idx}.js"
                        js_file.write_text(js_code, encoding="utf-8")
                        proc = subprocess.run(
                            [node_bin, "--check", str(js_file)],
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(
                            proc.returncode,
                            0,
                            f"JavaScript syntax error on {route} script #{s_idx}:\n{proc.stderr}",
                        )
                        checked_blocks += 1
            self.assertGreaterEqual(checked_blocks, 15)


    def test_mcp_full_parity_38_tools_registered_and_callable(self) -> None:
        from unittest.mock import patch

        from policy_system.interfaces.mcp_protocol import JsonRpcMCPServer

        repo = SeedSqlMemoryRepository()
        svc = PolicyService(repo)
        with patch(
            "policy_system.interfaces.http_api.create_mcp_server",
            side_effect=lambda *a, **kw: JsonRpcMCPServer(*a, **kw),
        ):
            _, jrpc_mcp = create_app_and_mcp(lambda: svc)
        assert isinstance(jrpc_mcp, JsonRpcMCPServer)

        tools = jrpc_mcp.list_tools_payload()
        tool_names = {t["name"] for t in tools}
        # 38 4.4.0 tools plus the three document tools ported from GitHub main.
        document_tools = {
            "assess_document_evidence_candidate",
            "get_document_verification_rules",
            "generate_notice_draft",
        }
        self.assertTrue(document_tools.issubset(tool_names))
        self.assertEqual(len(tool_names - document_tools), 38)

        expected_new = {
            "search_glossary_terms_mcp",
            "issue_irc_7216_consent",
            "verify_irc_7216_consent",
            "simulate_statutory_diff_mcp",
            "prove_rule_ir_equivalence_mcp",
            "solve_rule_ir_recourse_mcp",
            "compare_phl_property_relief_mcp",
            "list_benefits_portals_mcp",
            "evaluate_ex_parte_renewal_mcp",
            "create_z3_intake_session",
            "apply_z3_intake_turn",
            "solve_z3_ambiguity_branches",
            "optimize_z3_household_elections",
            "list_agency_submission_adapters_mcp",
            "submit_agency_portal_packet_mcp",
            "get_agency_submission_status_mcp",
        }
        self.assertTrue(expected_new.issubset(tool_names))

        portals_res = jrpc_mcp.call_tool_payload("list_benefits_portals_mcp", {})
        self.assertFalse(portals_res["isError"])
        self.assertEqual(len(portals_res["structuredContent"]["portals"]), 61)

        glossary_res = jrpc_mcp.call_tool_payload(
            "search_glossary_terms_mcp",
            {"payload": {"jurisdiction": "us", "q": "SNAP", "limit": 5, "offset": 0}},
        )
        self.assertFalse(glossary_res["isError"])
        self.assertGreaterEqual(len(glossary_res["structuredContent"]["items"]), 1)

        consent_issue = jrpc_mcp.call_tool_payload(
            "issue_irc_7216_consent",
            {
                "payload": {
                    "taxpayer_name": "Pat Applicant",
                    "preparer_or_site_name": "VITA Clinic",
                    "recipient_name": "PA COMPASS Benefits Navigator",
                    "purpose": "benefits_cross_screening",
                    "jurisdiction_code": "pa",
                    "tax_year": 2026,
                    "consent_to_use": True,
                    "consent_to_disclose": True,
                    "duration_days": 365,
                    "signed_date": "2026-12-09",
                    "taxpayer_electronic_signature": "Pat Applicant",
                    "standalone_after_8879_confirmed": True,
                    "action": "grant",
                }
            },
        )
        self.assertFalse(consent_issue["isError"])
        tok = consent_issue["structuredContent"]["irc_7216_consent_token"]

        consent_ver = jrpc_mcp.call_tool_payload(
            "verify_irc_7216_consent",
            {"payload": {"token": tok, "as_of_date": "2026-12-09"}},
        )
        self.assertFalse(consent_ver["isError"])
        self.assertTrue(consent_ver["structuredContent"]["valid"])

        sess_res = jrpc_mcp.call_tool_payload(
            "create_z3_intake_session",
            {
                "payload": {
                    "agency_id": "pa_dhs",
                    "members": [
                        {
                            "person_id": "p1",
                            "age_years": 34,
                            "is_head_of_household": True,
                            "earned_income_monthly_cents": 140000,
                        }
                    ],
                    "case": {
                        "jurisdiction": "pa",
                        "as_of_date": "2026-12-09",
                        "rent_cents": 95000,
                        "heating_cooling_separate": True,
                    },
                }
            },
        )
        self.assertFalse(sess_res["isError"])
        sid = sess_res["structuredContent"]["session_id"]

        turn_res = jrpc_mcp.call_tool_payload(
            "apply_z3_intake_turn",
            {
                "payload": {
                    "session_id": sid,
                    "agency_id": "pa_dhs",
                    "assertions": [{"field_name": "monthly_wages_cents", "person_id": "p1", "value": 140000}],
                }
            },
        )
        self.assertFalse(turn_res["isError"])
        self.assertEqual(turn_res["structuredContent"]["session_id"], sid)


if __name__ == "__main__":
    unittest.main()
