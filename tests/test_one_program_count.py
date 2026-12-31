"""The home page counts programs, credits and tax rules, and lists shared reference rules apart.

One program is a named benefit, tax credit, tax relief or tax rule with its own chapters of rules.

It counted 44 "programs", among them "Cross Program" and "State Median Income", which are rules
several programs share, not programs a person applies for.
"""

from __future__ import annotations

import re
from datetime import date

from fastapi.testclient import TestClient

from policy_system.connect_software.api_models import REFERENCE_TOPICS
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

SERVICE = PolicyService(SeedSqlMemoryRepository())


def test_the_count_leaves_out_reference_topics() -> None:
    summary = SERVICE.provenance_summary(date(2026, 11, 29))
    client = TestClient(create_app_and_mcp(lambda: SERVICE)[0])
    page = client.get("/", params={"jurisdiction": "phl", "as_of": "2026-11-29"}).text
    count = int(re.search(r"jurisdictions, (\d+) programs", page).group(1))
    assert count == 42
    assert "Rules shared by several programs" in page
    assert not REFERENCE_TOPICS & set(summary.programs_covered)
    assert len(summary.programs_covered) == count


def test_the_home_page_uses_plain_words_for_the_shared_rules() -> None:
    client = TestClient(create_app_and_mcp(lambda: SERVICE)[0])
    page = client.get("/", params={"jurisdiction": "phl", "as_of": "2026-11-29"}).text
    assert "policy foundation" not in page.lower()
