"""Tests for Signed Outbound State Agency Submission Adapters across all 61 US jurisdictions."""

from __future__ import annotations

import json
import os
import unittest
from datetime import date
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from policy_system.check_documents.agency_submission import (
    AgencyEndpointConfig,
    list_agency_submission_adapters,
    submit_agency_portal_packet,
    validate_outbound_endpoint_url,
    verify_webhook_hmac_signature,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.oracle import (
    OracleSigningKeyManager,
    canonicalize_jcs,
)
from policy_system.sign_in_and_access.authorization import (
    PROTECTED_RLS_TABLES,
    verify_rls_catalog_coverage_from_sql,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.tax_consent import IRC7216ConsentRequest, issue_irc_7216_consent


class AgencySubmissionAdapterTests(unittest.TestCase):
    def _sample_household(self, *, with_fti: bool = False) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
        members = [
            PersonFact(
                person_id="p1",
                age=33,
                is_primary_applicant=True,
                monthly_wages_cents=160_000,
                schedule_c_net_profit_cents=35_000 if with_fti else 0,
            ),
            PersonFact(
                person_id="p2",
                age=6,
                relationship_to_primary="child",
            ),
        ]
        case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 12, 9),
            monthly_rent_or_mortgage_cents=95_000,
            heating_or_cooling_separate=True,
            federal_tax_refund_cents=120_000 if with_fti else None,
            irc_7216_consent_signed=with_fti,
        )
        return members, case

    def test_61_jurisdiction_adapter_catalog_and_rls_coverage(self) -> None:
        adapters = list_agency_submission_adapters(
            endpoints={
                "pa_compass": AgencyEndpointConfig(url="https://api.compass.state.pa.us/v1/intake"),
            }
        )
        self.assertEqual(len(adapters), 61)
        by_portal = {a.portal_id: a for a in adapters}
        self.assertEqual(by_portal["pa_compass"].adapter_protocol, "compass_partner_v1")
        self.assertTrue(by_portal["pa_compass"].endpoint_configured)
        self.assertEqual(by_portal["ca_benefitscal"].adapter_protocol, "calsaws_api_v1")
        self.assertEqual(by_portal["tx_yourtexasbenefits"].adapter_protocol, "tiers_partner_v1")
        self.assertEqual(by_portal["nyc_access_hra"].adapter_protocol, "nyc_access_v1")
        self.assertEqual(by_portal["il_abe"].adapter_protocol, "abe_partner_v1")
        self.assertEqual(by_portal["md_mymdthink"].adapter_protocol, "mymdthink_api_v1")
        self.assertEqual(by_portal["wa_washington_connection"].adapter_protocol, "signed_webhook_v1")

        self.assertIn("agency_submissions", PROTECTED_RLS_TABLES)
        rls_report = verify_rls_catalog_coverage_from_sql()
        self.assertTrue(rls_report.passed, rls_report.detail)

    def test_ssrf_and_https_fail_closed_validation(self) -> None:
        self.assertEqual(
            validate_outbound_endpoint_url("https://api.compass.state.pa.us/v1/submit"),
            "https://api.compass.state.pa.us/v1/submit",
        )
        for bad_url in (
            "http://api.compass.state.pa.us/v1/submit",
            "https://169.254.169.254/latest/meta-data/",
            "https://10.0.0.12/internal",
            "https://192.168.1.50/hook",
            "ftp://example.gov/upload",
        ):
            with self.assertRaises(ValueError, msg=bad_url):
                validate_outbound_endpoint_url(bad_url)

        with self.assertRaises(ValueError):
            validate_outbound_endpoint_url("http://127.0.0.1:8080/hook")
        self.assertEqual(
            validate_outbound_endpoint_url("http://127.0.0.1:8080/hook", allow_insecure_localhost=True),
            "http://127.0.0.1:8080/hook",
        )

    def test_fti_7216_consent_gate_enforced_fail_closed(self) -> None:
        repo = SeedSqlMemoryRepository()
        km = OracleSigningKeyManager()
        members, case = self._sample_household(with_fti=True)

        # Missing sec. 7216 token -> fail-closed PermissionError
        with self.assertRaises(PermissionError):
            submit_agency_portal_packet(
                repo,
                members=members,
                case=case,
                key_manager=km,
                dry_run=True,
            )

        # Unconsented sec. 7216 token (consent_to_disclose=False) -> fail-closed PermissionError
        no_disclose = issue_irc_7216_consent(
            IRC7216ConsentRequest(
                taxpayer_name="Pat Applicant",
                preparer_or_site_name="VITA Clinic",
                recipient_name="PA COMPASS",
                purpose="benefits_cross_screening",
                jurisdiction_code="pa",
                tax_year=2026,
                consent_to_use=True,
                consent_to_disclose=False,
                duration_days=90,
                signed_date=date(2026, 12, 9),
                taxpayer_electronic_signature="Pat Applicant",
                standalone_after_8879_confirmed=True,
            ),
            key_manager=km,
        )
        with self.assertRaises(PermissionError):
            submit_agency_portal_packet(
                repo,
                members=members,
                case=case,
                key_manager=km,
                irc_7216_consent_token=no_disclose.irc_7216_consent_token,
                dry_run=True,
            )

        # Valid sec. 7216 consent token -> succeeds in dry-run PREVIEW_ONLY
        valid_consent = issue_irc_7216_consent(
            IRC7216ConsentRequest(
                taxpayer_name="Pat Applicant",
                preparer_or_site_name="VITA Clinic",
                recipient_name="PA COMPASS",
                purpose="benefits_cross_screening",
                jurisdiction_code="pa",
                tax_year=2026,
                consent_to_use=False,
                consent_to_disclose=True,
                duration_days=90,
                signed_date=date(2026, 12, 9),
                taxpayer_electronic_signature="Pat Applicant",
                standalone_after_8879_confirmed=True,
            ),
            key_manager=km,
        )
        receipt = submit_agency_portal_packet(
            repo,
            members=members,
            case=case,
            key_manager=km,
            irc_7216_consent_token=valid_consent.irc_7216_consent_token,
            dry_run=True,
        )
        self.assertEqual(receipt.status, "PREVIEW_ONLY")
        self.assertTrue(receipt.contains_fti)
        self.assertIsNotNone(receipt.envelope)
        assert receipt.envelope is not None
        self.assertFalse(receipt.envelope.packet.auto_submission_supported)

    def test_live_httpx_signed_dispatch_retry_hmac_and_idempotency(self) -> None:
        repo = SeedSqlMemoryRepository()
        km = OracleSigningKeyManager()
        members, case = self._sample_household(with_fti=False)
        secret = "agency-shared-hmac-secret-2026"
        seen_calls: list[dict[str, object]] = []

        # Missing endpoint fails closed on live dispatch
        with self.assertRaises(ValueError):
            submit_agency_portal_packet(
                repo,
                members=members,
                case=case,
                key_manager=km,
                dry_run=False,
                endpoints_map={},
            )

        def _handler(req: httpx.Request) -> httpx.Response:
            raw_body = req.content
            sig_hdr = req.headers.get("x-policy-signature-256", "")
            self.assertTrue(verify_webhook_hmac_signature(secret, raw_body, sig_hdr))
            self.assertEqual(req.headers.get("x-portal-id"), "pa_compass")
            self.assertEqual(req.headers.get("x-adapter-protocol"), "compass_partner_v1")
            self.assertEqual(req.headers.get("x-policy-oracle-kid"), km.kid)

            parsed = json.loads(raw_body.decode("utf-8"))
            self.assertEqual(canonicalize_jcs(parsed), raw_body)
            seen_calls.append({"headers": dict(req.headers), "body": parsed})

            if len(seen_calls) == 1:
                return httpx.Response(503, text="Upstream busy")
            return httpx.Response(201, json={"agency_receipt_id": "PA-COMPASS-998877"})

        transport = httpx.MockTransport(_handler)
        cfg = AgencyEndpointConfig(
            url="https://api.compass.state.pa.us/v1/submissions",
            hmac_secret=secret,
            max_retries=2,
        )

        receipt = submit_agency_portal_packet(
            repo,
            members=members,
            case=case,
            key_manager=km,
            agency_id="pa_dhs",
            owner_sub="worker:pa1",
            case_id="case-pa-100",
            idempotency_key="idem-pa-100-v1",
            dry_run=False,
            endpoint_override=cfg,
            transport=transport,
        )
        self.assertEqual(receipt.status, "ACCEPTED")
        self.assertEqual(receipt.http_status, 201)
        self.assertEqual(receipt.attempt_count, 2)
        self.assertEqual(receipt.agency_receipt_id, "PA-COMPASS-998877")
        self.assertFalse(receipt.idempotent_replay)
        self.assertEqual(len(seen_calls), 2)

        # Idempotent replay returns cached receipt without hitting transport
        replay = submit_agency_portal_packet(
            repo,
            members=members,
            case=case,
            key_manager=km,
            agency_id="pa_dhs",
            owner_sub="worker:pa1",
            case_id="case-pa-100",
            idempotency_key="idem-pa-100-v1",
            dry_run=False,
            endpoint_override=cfg,
            transport=transport,
        )
        self.assertTrue(replay.idempotent_replay)
        self.assertEqual(replay.submission_id, receipt.submission_id)
        self.assertEqual(len(seen_calls), 2)

        # Same idempotency key with modified household payload -> 400 conflict ValueError
        mod_members = [
            PersonFact(person_id="p1", age=33, is_primary_applicant=True, monthly_wages_cents=210_000),
            PersonFact(person_id="p2", age=6, relationship_to_primary="child"),
        ]
        with self.assertRaises(ValueError):
            submit_agency_portal_packet(
                repo,
                members=mod_members,
                case=case,
                key_manager=km,
                agency_id="pa_dhs",
                idempotency_key="idem-pa-100-v1",
                dry_run=False,
                endpoint_override=cfg,
                transport=transport,
            )

        # Cross-agency isolation check
        self.assertIsNotNone(repo.get_agency_submission(receipt.submission_id, agency_id="pa_dhs"))
        self.assertIsNone(repo.get_agency_submission(receipt.submission_id, agency_id="ca_cdss"))

    def test_4xx_rejected_does_not_retry_and_rest_routes_work(self) -> None:
        repo = SeedSqlMemoryRepository()
        km = OracleSigningKeyManager()
        members, case = self._sample_household(with_fti=False)
        calls = 0

        def _reject_handler(req: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(422, text="Invalid county code")

        cfg = AgencyEndpointConfig(
            url="https://api.compass.state.pa.us/v1/submissions",
            max_retries=2,
        )
        rejected = submit_agency_portal_packet(
            repo,
            members=members,
            case=case,
            key_manager=km,
            dry_run=False,
            endpoint_override=cfg,
            transport=httpx.MockTransport(_reject_handler),
        )
        self.assertEqual(rejected.status, "REJECTED")
        self.assertEqual(rejected.http_status, 422)
        self.assertEqual(rejected.attempt_count, 1)
        self.assertEqual(calls, 1)

        # FastAPI REST endpoints
        svc = PolicyService(repo)
        app, _ = create_app_and_mcp(lambda: svc)
        client = TestClient(app)

        with patch.dict(
            os.environ,
            {
                "POLICY_AGENCY_SUBMISSION_ENDPOINTS_JSON": json.dumps(
                    {"pa_compass": {"url": "https://api.compass.state.pa.us/v1/submissions"}}
                )
            },
        ):
            adapters_resp = client.get("/api/v1/intake/submission-adapters")
            self.assertEqual(adapters_resp.status_code, 200)
            adapters_data = adapters_resp.json()
            self.assertEqual(len(adapters_data), 61)
            pa_item = next(x for x in adapters_data if x["portal_id"] == "pa_compass")
            self.assertTrue(pa_item["endpoint_configured"])

        preview_resp = client.post(
            "/api/v1/intake/submit-packet",
            json={
                "members": [m.model_dump(mode="json") for m in members],
                "case": case.model_dump(mode="json"),
                "agency_id": "pa_dhs",
                "case_id": "rest-pa-01",
                "dry_run": True,
            },
        )
        self.assertEqual(preview_resp.status_code, 200, preview_resp.text)
        sub_id = preview_resp.json()["submission_id"]
        self.assertEqual(preview_resp.json()["status"], "PREVIEW_ONLY")

        status_resp = client.get(f"/api/v1/intake/submissions/{sub_id}?agency_id=pa_dhs")
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(status_resp.json()["submission_id"], sub_id)

        other_agency_resp = client.get(f"/api/v1/intake/submissions/{sub_id}?agency_id=tx_hhsc")
        self.assertEqual(other_agency_resp.status_code, 404)
        screener_resp = client.get("/screener")
        self.assertEqual(screener_resp.status_code, 200)
        self.assertIn("btn-agency-submit-live", screener_resp.text)
        self.assertIn("/api/v1/intake/submit-packet", screener_resp.text)
        self.assertIn("policy_irc_7216_consent_token", screener_resp.text)

        list_resp = client.get("/api/v1/intake/submissions?agency_id=pa_dhs")
        self.assertEqual(list_resp.status_code, 200)
        self.assertTrue(any(x["submission_id"] == sub_id for x in list_resp.json()))

        other_list_resp = client.get("/api/v1/intake/submissions?agency_id=tx_hhsc")
        self.assertEqual(other_list_resp.status_code, 200)
        self.assertEqual(other_list_resp.json(), [])

        tc_resp = client.get("/tax-consent")
        self.assertEqual(tc_resp.status_code, 200)
        self.assertIn("policy_irc_7216_consent_token", tc_resp.text)


    def test_jcs_writes_whole_number_floats_as_integers(self) -> None:
        # RFC 8785 writes whole-number floats, zero and negative zero included, as integers.
        self.assertEqual(canonicalize_jcs([0.0, -0.0, 2.0, -3.0, 1.5]), b"[0,0,2,-3,1.5]")

if __name__ == "__main__":
    unittest.main()
