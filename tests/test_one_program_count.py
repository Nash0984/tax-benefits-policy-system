"""The home page counts programs, credits and tax rules, and lists shared reference rules apart.

It counted 44 "programs", among them "Cross Program" and "State Median Income", which are rules
several programs share, not programs a person applies for.
"""

from __future__ import annotations

import re
from datetime import date

from fastapi.testclient import TestClient

from policy_system.interfaces.api_models import REFERENCE_TOPICS
from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository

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
