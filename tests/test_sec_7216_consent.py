"""End-to-end tests for 26 U.S.C. sec. 7216 (26 CFR sec. 301.7216-3 / Rev. Proc. 2013-14) Consent Screen & Ed25519 Token Flow."""

from __future__ import annotations

import unittest
from datetime import date

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.oracle import (
    OracleCallerContext,
    OracleProveRequest,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.tax_consent import verify_irc_7216_consent_token


class TestSec7216ConsentFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.svc = PolicyService(cls.repo)
        cls.app, cls.mcp = create_app_and_mcp(lambda: cls.svc)
        cls.client = TestClient(cls.app)

    def test_01_standalone_html_screen_unchecked_by_default_and_rev_proc_notices(self) -> None:
        resp = self.client.get("/tax-consent")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("26 U.S.C. sec. 7216", html)
        self.assertIn("separate from Form 8879 e-file authorization", html)
        self.assertIn("1-800-366-4484", html)
        self.assertIn("complaints@tigta.treas.gov", html)
        self.assertIn(
            "Federal law may not protect your tax return information from further use or distribution.",
            html,
        )
        self.assertNotIn('type="hidden" name="standalone_after_8879_confirmed"', html)
        self.assertIn("2A. Standalone Consent to Use", html)
        self.assertIn("2B. Standalone Consent to Disclose", html)
        self.assertEqual(html.count('<form method="post" action="/tax-consent?'), 2)
        self.assertNotIn('name="consent_to_use" value="1"\n                 checked', html)
        self.assertNotIn('name="consent_to_disclose" value="1"\n                 checked', html)

    def test_02_decline_consent_ui_allows_tax_prep_without_penalty(self) -> None:
        resp = self.client.post(
            "/tax-consent",
            data={
                "taxpayer_name": "Jordan Rivera",
                "tax_year": "2026",
                "duration_days": "365",
                "standalone_after_8879_confirmed": "1",
                "action": "decline",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("DECLINED_NO_PENALTY", resp.text)
        self.assertIn("Tax Prep Unaffected", resp.text)
        self.assertIn("Benefits Disclosure Blocked (Tax-Only)", resp.text)

    def test_03_grant_consent_ui_issues_signed_token(self) -> None:
        resp = self.client.post(
            "/tax-consent",
            data={
                "taxpayer_name": "Jordan Rivera",
                "preparer_or_site_name": "Philly VITA Site",
                "recipient_name": "PA COMPASS Benefits Navigator",
                "tax_year": "2026",
                "duration_days": "365",
                "consent_to_disclose": "1",
                "taxpayer_electronic_signature": "Jordan Rivera",
                "standalone_after_8879_confirmed": "1",
                "action": "grant",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("GRANTED", resp.text)
        self.assertIn("Benefits Disclosure Authorized", resp.text)
        self.assertIn("irc7216.v1.", resp.text)

    def test_04_api_use_only_vs_use_and_disclose_gating_in_oracle(self) -> None:
        # 1. Bundling with Form 8879 is rejected with HTTP 400
        bad_bundle = self.client.post(
            "/api/v1/tax-consent/issue",
            json={
                "taxpayer_name": "Jordan Rivera",
                "consent_to_use": False,
                "consent_to_disclose": True,
                "taxpayer_electronic_signature": "Jordan Rivera",
                "standalone_after_8879_confirmed": False,
            },
        )
        self.assertEqual(bad_bundle.status_code, 400)

        # 1b. Combining Consent to Use + Consent to Disclose in one consent is rejected
        bad_combined = self.client.post(
            "/api/v1/tax-consent/issue",
            json={
                "taxpayer_name": "Jordan Rivera",
                "consent_to_use": True,
                "consent_to_disclose": True,
                "taxpayer_electronic_signature": "Jordan Rivera",
                "standalone_after_8879_confirmed": True,
            },
        )
        self.assertEqual(bad_combined.status_code, 400)
        self.assertIn("301.7216-3(a)(3)(iii)", bad_combined.json()["detail"])

        # 2. Use-only token is valid for internal use, but blocks benefits disclosure in Oracle
        use_only_resp = self.client.post(
            "/api/v1/tax-consent/issue",
            json={
                "taxpayer_name": "Jordan Rivera",
                "consent_to_use": True,
                "consent_to_disclose": False,
                "taxpayer_electronic_signature": "Jordan Rivera",
                "signed_date": "2026-12-08",
            },
        )
        self.assertEqual(use_only_resp.status_code, 200)
        use_only_data = use_only_resp.json()
        self.assertFalse(use_only_data["fti_benefits_transfer_authorized"])
        use_tok = use_only_data["irc_7216_consent_token"]
        self.assertTrue(use_tok.startswith("irc7216.v1."))

        base_members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=180_000,
                monthly_unearned_income_cents=0,
                tax_filer_status="filer",
            )
        ]
        base_case = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 12, 8),
            monthly_rent_or_mortgage_cents=95_000,
            has_heating_cooling_or_liheap_gt_20=True,
            federal_tax_refund_cents=350_000,
            irc_7216_consent_signed=True,
        )
        oracle_use_only = self.client.post(
            "/api/v1/oracle/prove-and-notice",
            json=OracleProveRequest(
                agency_id="pa_dhs",
                jurisdiction_code="phl",
                as_of_date=date(2026, 12, 8),
                household_members=base_members,
                case_facts=base_case,
                requested_programs=["SNAP", "EITC"],
                caller_context=OracleCallerContext(irc_7216_consent_token=use_tok),
            ).model_dump(mode="json"),
        )
        self.assertEqual(oracle_use_only.status_code, 200)
        self.assertTrue(oracle_use_only.json()["fti_purged_from_benefit_payload"])

        # 3. Standalone Consent to Disclose token authorizes FTI benefits transfer and verifies offline via JWKS
        full_resp = self.client.post(
            "/api/v1/tax-consent/issue",
            json={
                "taxpayer_name": "Jordan Rivera",
                "consent_to_use": False,
                "consent_to_disclose": True,
                "taxpayer_electronic_signature": "Jordan Rivera",
                "signed_date": "2026-12-08",
                "duration_days": 90,
            },
        )
        self.assertEqual(full_resp.status_code, 200)
        full_tok = full_resp.json()["irc_7216_consent_token"]

        jwks = self.client.get("/.well-known/oracle-jwks.json").json()
        offline_ver = verify_irc_7216_consent_token(
            full_tok,
            as_of_date=date(2026, 12, 8),
            jwks=jwks,
        )
        self.assertTrue(offline_ver.valid)
        self.assertTrue(offline_ver.allows_benefits_disclosure)

        oracle_full = self.client.post(
            "/api/v1/oracle/prove-and-notice",
            json=OracleProveRequest(
                agency_id="pa_dhs",
                jurisdiction_code="phl",
                as_of_date=date(2026, 12, 8),
                household_members=base_members,
                case_facts=base_case,
                requested_programs=["SNAP", "EITC"],
                caller_context=OracleCallerContext(irc_7216_consent_token=full_tok),
            ).model_dump(mode="json"),
        )
        self.assertEqual(oracle_full.status_code, 200)
        self.assertFalse(oracle_full.json()["fti_purged_from_benefit_payload"])

        # 4. Expired or tampered tokens fail closed
        exp_ver = self.client.post(
            "/api/v1/tax-consent/verify",
            json={"token": full_tok, "as_of_date": "2027-06-01"},
        ).json()
        self.assertFalse(exp_ver["valid"])
        self.assertIn("expired", exp_ver["reason"].lower())

        tampered_tok = full_tok[:-4] + ("AAAA" if not full_tok.endswith("AAAA") else "BBBB")
        tamp_ver = self.client.post(
            "/api/v1/tax-consent/verify",
            json={"token": tampered_tok, "as_of_date": "2026-12-08"},
        ).json()
        self.assertFalse(tamp_ver["valid"])


if __name__ == "__main__":
    unittest.main()
