"""The home page shows where the chosen jurisdiction's rules come from, not every jurisdiction.

Maryland is never used as the example jurisdiction on a public screen. The Jurisdiction menu still
lists every jurisdiction, Maryland included; the home page table lists only the chosen
jurisdiction's chain.
"""

from __future__ import annotations

import re
import unittest

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

_ROW_LINK = re.compile(r'<td class="mono">\s*<a href="/navigator\?jurisdiction=([a-z_-]+)&amp;')


def _table_codes(html: str) -> list[str]:
    return _ROW_LINK.findall(html)


def _without_jurisdiction_menu(html: str) -> str:
    return re.sub(r'<select[^>]*id="ctx-jurisdiction".*?</select>', "", html, flags=re.S)


class HomeJurisdictionTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        repo = SeedSqlMemoryRepository()
        svc = PolicyService(repo)
        app, _ = create_app_and_mcp(lambda: svc)
        cls.client = TestClient(app)

    def test_default_home_lists_pennsylvania_then_the_jurisdictions_above_it(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Where the rules for Pennsylvania come from", home.text)
        self.assertEqual(_table_codes(home.text), ["pa", "us", "phl"])

    def test_public_pages_share_pennsylvania_and_public_defaults(self) -> None:
        for path in ("/", "/navigator", "/chat", "/rule-map", "/screener", "/cliffs", "/notices"):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200, path)
            self.assertRegex(page.text, r'<option value="pa"\s+selected>')
            self.assertRegex(page.text, r'<option value="public"\s+selected>')

    def test_document_check_keeps_its_philadelphia_example_and_public_audience(self) -> None:
        page = self.client.get("/documents")
        self.assertEqual(page.status_code, 200)
        self.assertRegex(page.text, r'<option value="phl"\s+selected>')
        self.assertRegex(page.text, r'<option value="public"\s+selected>')

    def test_default_home_names_maryland_only_in_the_jurisdiction_menu(self) -> None:
        home = self.client.get("/").text
        self.assertIn(">Maryland (state)</option>", home)
        self.assertNotIn("Maryland", _without_jurisdiction_menu(home))

    def test_a_state_lists_its_chain_then_the_jurisdictions_below_it(self) -> None:
        home = self.client.get("/?jurisdiction=pa").text
        self.assertIn("Where the rules for Pennsylvania come from", home)
        self.assertEqual(_table_codes(home), ["pa", "us", "phl"])

    def test_explicit_philadelphia_selection_keeps_its_own_rule_chain(self) -> None:
        home = self.client.get("/?jurisdiction=phl").text
        self.assertIn("Where the rules for Philadelphia come from", home)
        self.assertEqual(_table_codes(home), ["phl", "pa", "us"])

    def test_unknown_jurisdiction_falls_back_to_pennsylvania(self) -> None:
        home = self.client.get("/?jurisdiction=nowhere").text
        self.assertEqual(_table_codes(home)[:2], ["pa", "us"])


if __name__ == "__main__":
    unittest.main()
