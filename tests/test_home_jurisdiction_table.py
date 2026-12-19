"""The home page shows where the chosen jurisdiction's rules come from, not every jurisdiction.

Maryland is never used as the example jurisdiction on a public screen. The Jurisdiction menu still
lists every jurisdiction, Maryland included; the home page table lists only the chosen
jurisdiction's chain.
"""

from __future__ import annotations

import re
import unittest

from fastapi.testclient import TestClient

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository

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

    def test_default_home_lists_philadelphia_then_the_jurisdictions_above_it(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Where the rules for Philadelphia come from", home.text)
        self.assertEqual(_table_codes(home.text), ["phl", "pa", "us"])

    def test_default_home_names_maryland_only_in_the_jurisdiction_menu(self) -> None:
        home = self.client.get("/").text
        self.assertIn(">Maryland (state)</option>", home)
        self.assertNotIn("Maryland", _without_jurisdiction_menu(home))

    def test_a_state_lists_its_chain_then_the_jurisdictions_below_it(self) -> None:
        home = self.client.get("/?jurisdiction=pa").text
        self.assertIn("Where the rules for Pennsylvania come from", home)
        self.assertEqual(_table_codes(home), ["pa", "us", "phl"])

    def test_unknown_jurisdiction_falls_back_to_pennsylvania(self) -> None:
        home = self.client.get("/?jurisdiction=nowhere").text
        self.assertEqual(_table_codes(home)[:2], ["pa", "us"])


if __name__ == "__main__":
    unittest.main()
