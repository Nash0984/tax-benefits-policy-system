"""Tests for product UI behavior:
1. Operational /staff and /partners consoles with fail-closed 503 default and RBAC enforcement.
2. Interactive /screener UI wiring for Ex Parte Renewals + Grade-6 Notices, 61-State Portal Packets, Lifecycle Clocks, and Z3 Optimize Elections.
3. Plain product copy replacing compiler jargon (40-Program, Load Sample Household Scenario, Not provided yet, zero ANTHROPIC_API_KEY / Unconfirmed (null)).
4. Provider-neutral OIDC staff sign-in and fail-closed behavior.
"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository


class ProductUiAndWalkthroughTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository()
        self.svc = PolicyService(self.repo)
        self.app, _ = create_app_and_mcp(lambda: self.svc)

    def test_staff_sign_in_uses_oidc_and_fails_closed_when_unconfigured(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            app, _ = create_app_and_mcp(lambda: self.svc)
            client = TestClient(app)
            staff_503 = client.get("/staff", follow_redirects=False)
            self.assertEqual(staff_503.status_code, 503)
            self.assertIn("Staff Workspace Unavailable", staff_503.text)

            partners_503 = client.get("/partners", follow_redirects=False)
            self.assertEqual(partners_503.status_code, 503)
            self.assertIn("Partner Workspace Unavailable", partners_503.text)

            sign_in_default = client.get("/sign-in")
            self.assertEqual(sign_in_default.status_code, 200)
            self.assertIn("Sign-in is not set up for this environment.", sign_in_default.text)
            self.assertNotIn("/sign-in/token", sign_in_default.text)
            self.assertNotIn("/sign-in/walkthrough", sign_in_default.text)
            self.assertEqual(client.post("/sign-in/token").status_code, 404)
            self.assertEqual(client.post("/sign-in/walkthrough").status_code, 404)

            out_resp = client.post("/sign-out", follow_redirects=False)
            self.assertEqual(out_resp.status_code, 303)
            self.assertEqual(out_resp.headers["location"], "/auth/logout?returnTo=/")
            self.assertIn("policy_oidc_auth_session", out_resp.headers["set-cookie"])
            self.assertNotIn("policy_oidc_session", out_resp.headers["set-cookie"])

    def test_plain_product_copy_and_interactive_screener_wiring(self) -> None:
        client = TestClient(self.app)

        overview = client.get("/")
        self.assertEqual(overview.status_code, 200)
        self.assertIn("One set of benefit rules with their sources. Three ways to use it.", overview.text)
        self.assertIn("Sample Household Scenarios", overview.text)
        self.assertIn('<span class="brand-tag">v5.1.0</span>', overview.text)
        self.assertNotIn("v4.4.0 Server-Rendered", overview.text)
        self.assertNotIn("15-Program", overview.text)
        self.assertNotIn("ANTHROPIC_API_KEY", overview.text)

        screener = client.get("/screener?jurisdiction=phl")
        self.assertEqual(screener.status_code, 200)
        self.assertIn("Check household options and prepare for renewals", screener.text)
        self.assertNotIn("40-Program", overview.text)
        self.assertNotIn("40-Program", screener.text)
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
