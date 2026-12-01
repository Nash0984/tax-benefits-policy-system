from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from policy_system.staff_auth import clerk_browser_config


class ClerkBrowserConfigTests(unittest.TestCase):
    def test_uses_issuer_host_for_the_clerk_browser_sdk(self) -> None:
        with patch.dict(
            os.environ,
            {
                "CLERK_ISSUER": "https://staff-auth.clerk.accounts.dev/",
                "CLERK_PUBLISHABLE_KEY": "pk_test_unit",
                "CLERK_AUTHORIZED_PARTIES": "https://staff.example.test",
            },
            clear=True,
        ):
            config = clerk_browser_config()

        self.assertTrue(config["configured"])
        self.assertEqual(config["publishable_key"], "pk_test_unit")
        self.assertEqual(
            config["clerk_js_url"],
            "https://staff-auth.clerk.accounts.dev/npm/@clerk/clerk-js@6/dist/clerk.browser.js",
        )
        self.assertEqual(
            config["clerk_ui_url"],
            "https://staff-auth.clerk.accounts.dev/npm/@clerk/ui@1/dist/ui.browser.js",
        )
        self.assertNotIn("secret_key", config)

    def test_rejects_invalid_issuer_or_publishable_key(self) -> None:
        for issuer, publishable_key in (
            ("http://staff-auth.example.test", "pk_test_unit"),
            ("https://staff-auth.example.test/path", "pk_test_unit"),
            ("https://staff-auth.example.test", "not-a-publishable-key"),
        ):
            with self.subTest(issuer=issuer, publishable_key=publishable_key):
                with patch.dict(
                    os.environ,
                    {
                        "CLERK_ISSUER": issuer,
                        "CLERK_PUBLISHABLE_KEY": publishable_key,
                        "CLERK_AUTHORIZED_PARTIES": "https://staff.example.test",
                    },
                    clear=True,
                ):
                    config = clerk_browser_config()

                self.assertFalse(config["configured"])
                self.assertEqual(config["publishable_key"], "")
                self.assertEqual(config["clerk_js_url"], "")
                self.assertEqual(config["clerk_ui_url"], "")


if __name__ == "__main__":
    unittest.main()
