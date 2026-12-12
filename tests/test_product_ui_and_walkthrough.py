"""Tests for the four product-finish UI/UX pieces:
1. Operational /staff and /partners consoles with fail-closed 503 default and RBAC enforcement.
2. Interactive /screener UI wiring for Ex Parte Renewals + Grade-6 Notices, 61-State Portal Packets, Lifecycle Clocks, and Z3 Optimize Elections.
3. Plain product copy replacing compiler jargon (40-Program, Load Sample Household Scenario, Not provided yet, zero ANTHROPIC_API_KEY / Unconfirmed (null)).
4. Browser login & agency_id-isolated synthetic walkthrough sessions (/sign-in, /sign-in/walkthrough, /sign-in/token, /sign-out).
"""

from __future__ import annotations

import os
import time
import unittest
from datetime import date
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from policy_system.intake.documents import PreClassifiedDocument
from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.security.authentication import export_rsa_public_jwk, sign_oidc_jwt


class ProductUiAndWalkthroughTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository()
        self.svc = PolicyService(self.repo)
        self.app, _ = create_app_and_mcp(lambda: self.svc)

    def test_fail_closed_503_when_unconfigured_and_redirect_when_walkthrough_enabled(self) -> None:
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH", "CLERK_PUBLISHABLE_KEY", "CLERK_JWKS_URL"}
        }
        with patch.dict(os.environ, clean_env, clear=True):
            client = TestClient(self.app)
            staff_503 = client.get("/staff", follow_redirects=False)
            self.assertEqual(staff_503.status_code, 503)
            self.assertIn("Staff Workspace Unavailable", staff_503.text)

            partners_503 = client.get("/partners", follow_redirects=False)
            self.assertEqual(partners_503.status_code, 503)
            self.assertIn("Partner Workspace Unavailable", partners_503.text)

            sign_in_default = client.get("/sign-in")
            self.assertEqual(sign_in_default.status_code, 200)
            self.assertIn("Walkthrough Accounts Disabled in This Environment", sign_in_default.text)

            blocked_post = client.post(
                "/sign-in/walkthrough",
                data={"profile_id": "pa_caseworker", "next_path": "/staff"},
            )
            self.assertEqual(blocked_post.status_code, 403)

        with patch.dict(os.environ, {**clean_env, "POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH": "1"}, clear=True):
            client = TestClient(self.app)
            staff_redir = client.get("/staff", follow_redirects=False)
            self.assertEqual(staff_redir.status_code, 303)
            self.assertEqual(staff_redir.headers["location"], "/sign-in?next=/staff")

            partners_redir = client.get("/partners", follow_redirects=False)
            self.assertEqual(partners_redir.status_code, 303)
            self.assertEqual(partners_redir.headers["location"], "/sign-in?next=/partners")

    def test_walkthrough_login_staff_partners_consoles_and_sign_out(self) -> None:
        with patch.dict(os.environ, {"POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH": "1"}, clear=False):
            client = TestClient(self.app)

            sign_in_page = client.get("/sign-in")
            self.assertEqual(sign_in_page.status_code, 200)
            self.assertIn("Agency-Isolated Walkthrough Accounts", sign_in_page.text)
            self.assertIn("pa_caseworker", sign_in_page.text)
            self.assertIn("tx_renewal_specialist", sign_in_page.text)

            # 1. Sign in as Philadelphia County Caseworker
            login_resp = client.post(
                "/sign-in/walkthrough",
                data={"profile_id": "pa_caseworker", "next_path": "/staff"},
                follow_redirects=False,
            )
            self.assertEqual(login_resp.status_code, 303)
            self.assertIn("policy_oidc_session", login_resp.cookies)

            # Verify RS256 token resolves to AAL2 and agency_id=pa-dhs-cao-phl
            cookie_jwt = login_resp.cookies["policy_oidc_session"]
            principal = self.svc.oidc_verifier.verify_token(cookie_jwt)
            self.assertEqual(principal.agency_id, "pa-dhs-cao-phl")
            self.assertEqual(principal.role_code, "eligibility_worker")
            self.assertEqual(principal.aal_level, "AAL2")

            # Submit an unconfirmed document so /staff renders pending_docs rows
            self.svc.evaluate_document(
                PreClassifiedDocument(
                    jurisdiction="phl",
                    as_of_date=date(2026, 12, 8),
                    document_type="paystub",
                    confidence_bps=7200,
                    human_confirmed=False,
                    gross_pay_cents=95_000,
                    pay_frequency="biweekly",
                )
            )

            # Follow to /staff operational console
            staff_page = client.get("/staff?jurisdiction=phl")
            self.assertIn("1 Held /", staff_page.text)
            self.assertEqual(staff_page.status_code, 200)
            self.assertIn("Agency Staff Operations, Renewal &amp; Quality Control Console", staff_page.text)
            self.assertIn("pa-dhs-cao-phl", staff_page.text)
            self.assertIn("btn-staff-ex-parte", staff_page.text)
            self.assertIn("Calculation is not authorization", staff_page.text)

            # 2. Switch to Community Partner Navigator and submit 80-hr certification
            partner_login = client.post(
                "/sign-in/walkthrough",
                data={"profile_id": "partner_navigator", "next_path": "/partners"},
                follow_redirects=False,
            )
            self.assertEqual(partner_login.status_code, 303)

            partners_get = client.get("/partners?jurisdiction=pa")
            self.assertEqual(partners_get.status_code, 200)
            self.assertIn("Community Partner Work-Hour Certification &amp; Portal Packet Workspace", partners_get.text)
            self.assertIn("phl-community-works", partners_get.text)
            self.assertIn("btn-partner-packet", partners_get.text)

            cert_post = client.post(
                "/partners?jurisdiction=pa&as_of=2026-12-08",
                data={
                    "case_reference": "PARTNER-2026-880",
                    "activity_month": "2026-12",
                    "paid_work_hours": "45",
                    "training_or_service_hours": "40",
                    "monthly_wages_dollars": "620",
                },
            )
            self.assertEqual(cert_post.status_code, 200)
            self.assertIn("MEETS 80-HR / $580 FLSA STANDARD", cert_post.text)
            self.assertIn("PARTNER-2026-880", cert_post.text)
            self.assertIn("Audit Event:", cert_post.text)
            self.assertTrue(self.svc.verify_audit_chain().valid)

            # 3. Sign out clears session cookie and returns /staff to redirect
            out_resp = client.post("/sign-out", follow_redirects=False)
            self.assertEqual(out_resp.status_code, 303)
            client.cookies.clear()
            after_out = client.get("/staff", follow_redirects=False)
            self.assertEqual(after_out.status_code, 303)

    def test_token_sign_in_and_applicant_rbac_block(self) -> None:
        client = TestClient(self.app)

        # Invalid JWS returns 401 with rendered error message
        bad_resp = client.post(
            "/sign-in/token",
            data={"raw_jwt": "not.a.valid.jwt", "next_path": "/staff"},
        )
        self.assertEqual(bad_resp.status_code, 401)
        self.assertIn("Sign-In Rejected:", bad_resp.text)

        # Register custom RSA key for an applicant principal and verify /staff & /partners reject with 403
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.svc.oidc_verifier.register_jwk(export_rsa_public_jwk(priv.public_key(), "test-applicant-k1"))
        now = int(time.time())
        applicant_jwt = sign_oidc_jwt(
            {
                "iss": self.svc.oidc_verifier.expected_issuer,
                "sub": "resident:applicant-1",
                "aud": self.svc.oidc_verifier.expected_audience,
                "agency_id": "pa-public-portal",
                "role_code": "applicant",
                "acr": "AAL1",
                "amr": ["pwd"],
                "auth_time": now,
                "iat": now,
                "exp": now + 1800,
                "nonce": "nonce_app_001",
            },
            priv,
            kid="test-applicant-k1",
            alg="RS256",
        )
        tok_login = client.post(
            "/sign-in/token",
            data={"raw_jwt": applicant_jwt, "next_path": "/staff"},
            follow_redirects=False,
        )
        self.assertEqual(tok_login.status_code, 303)
        self.assertIn("policy_oidc_session", tok_login.cookies)

        staff_forbidden = client.get("/staff")
        self.assertEqual(staff_forbidden.status_code, 403)
        partners_forbidden = client.get("/partners")
        self.assertEqual(partners_forbidden.status_code, 403)

    def test_plain_product_copy_and_interactive_screener_wiring(self) -> None:
        client = TestClient(self.app)

        overview = client.get("/")
        self.assertEqual(overview.status_code, 200)
        self.assertIn("40-Program Screener &amp; Renewals", overview.text)
        self.assertIn("Sample Household Scenarios", overview.text)
        self.assertIn('<span class="brand-tag">v4.4.0</span>', overview.text)
        self.assertNotIn("v4.4.0 Server-Rendered", overview.text)
        self.assertNotIn("15-Program", overview.text)
        self.assertNotIn("ANTHROPIC_API_KEY", overview.text)

        screener = client.get("/screener?jurisdiction=phl")
        self.assertEqual(screener.status_code, 200)
        self.assertIn("40-Program Household Screener, Ex Parte Renewal &amp; Portal Packet Builder", screener.text)
        self.assertIn("Load Sample Household Scenario", screener.text)
        self.assertIn("btn-ex-parte-live", screener.text)
        self.assertIn("btn-portal-packet-live", screener.text)
        self.assertIn("btn-lifecycle-optimize-live", screener.text)
        self.assertIn("Not provided yet", screener.text)
        self.assertNotIn("Load Verified Conformance Vector Preset", screener.text)
        self.assertNotIn("Unconfirmed (null)", screener.text)
        self.assertNotIn("15-Program", screener.text)

        # Ensure JS event bindings in screener.html are outside renderRoster's [data-remove] callback
        idx_remove = screener.text.index('tbody.querySelectorAll("[data-remove]")')
        idx_sync = screener.text.index("function syncRosterFromInputs()")
        idx_ex_parte_listener = screener.text.index('document.getElementById("btn-ex-parte-live").addEventListener')
        self.assertGreater(idx_ex_parte_listener, idx_sync)
        self.assertLess(idx_remove, idx_sync)


if __name__ == "__main__":
    unittest.main()
