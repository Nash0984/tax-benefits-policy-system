"""The rule map and chapter pages use plain words, and the rule map asks about heating costs.

The rule map counted a heating and cooling allowance for every household without asking, and
labelled its parts "Topological Worksheet Nodes", "Coded Formula" and "Terminal Determination".
"""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

CLIENT = TestClient(create_app_and_mcp(lambda: PolicyService(SeedSqlMemoryRepository()))[0])
JARGON = (
    "Topological", "Coded Formula", "Upstream Inputs", "Downstream Dependents",
    "Terminal Determination", "Recompute Rule Graph", "Statutory Root", "Formal cliff proof",
    "Quote-Attested", "Parameter Key", "Verbatim Source Quote", "Verbatim SHA-256",
)


def _rule_map(**params: str) -> str:
    response = CLIENT.get(
        "/rule-map",
        params={"jurisdiction": "pa", "as_of": "2026-11-29", "program": "SNAP", **params},
    )
    assert response.status_code == 200, response.text
    return response.text


def test_the_rule_map_and_chapter_page_use_plain_words() -> None:
    page = _rule_map()
    chapter = CLIENT.get("/navigator/pa/pa-snap-bbce-200", params={"as_of": "2026-11-29"}).text
    assert [word for word in JARGON if word in page or word in chapter] == []
    assert "Pays heating or cooling costs?" in page


def test_the_heating_answer_changes_the_snap_result() -> None:
    def benefit(page: str) -> str:
        return re.search(r"On 2026-11-29: <strong>([^<]+)</strong>", page).group(1)

    assert benefit(_rule_map(pays_heating_or_cooling="true")) != benefit(
        _rule_map(pays_heating_or_cooling="false")
    )
