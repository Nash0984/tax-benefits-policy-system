"""Pages, API calls and tools that name no date read rules for today in their jurisdiction.

"Today" is read on the clock of the jurisdiction's seat of government, never the server's, and an
as_of date in the address still wins.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules import jurisdiction_calendar
from policy_system.decide_eligibility.rules.jurisdiction_calendar import (
    TIME_ZONE_BY_JURISDICTION,
    a_year_before,
    today_in,
)
from policy_system.read_and_change_rules.chapter_addresses import chapter_path
from policy_system.read_and_change_rules.chat_models import RuleMapRequest
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()

# 11:30 PM Eastern on December 31, 2026, which is already January 1 on the UTC clock.
NEW_YEARS_EVE_EASTERN = datetime(2027, 1, 1, 4, 30, tzinfo=UTC)


def _set_now(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    monkeypatch.setattr(jurisdiction_calendar, "_now", lambda: moment)


def _client() -> TestClient:
    service = PolicyService(REPO)
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def _page_date(html: str) -> str:
    field = re.search(r'<input[^>]*id="ctx-as-of"[^>]*>', html)
    assert field is not None, "the page shows the date it reads rules for"
    value = re.search(r'value="([0-9-]+)"', field.group(0))
    assert value is not None
    return value.group(1)


def test_today_turns_over_at_midnight_in_each_jurisdiction(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_now(monkeypatch, NEW_YEARS_EVE_EASTERN)
    assert today_in("phl") == date(2026, 12, 31)
    assert today_in("pa") == date(2026, 12, 31)
    assert today_in("hi") == date(2026, 12, 31)
    assert today_in("gu") == date(2027, 1, 1)
    assert today_in("pr") == date(2027, 1, 1)


def test_federal_and_unknown_jurisdictions_use_eastern_time(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_now(monkeypatch, NEW_YEARS_EVE_EASTERN)
    assert today_in() == today_in("us") == today_in("nowhere") == date(2026, 12, 31)
    assert today_in(" PA ") == date(2026, 12, 31)


def test_every_stored_jurisdiction_has_a_time_zone() -> None:
    stored = {jurisdiction.code for jurisdiction in REPO.list_jurisdictions()}
    assert stored <= set(TIME_ZONE_BY_JURISDICTION), stored - set(TIME_ZONE_BY_JURISDICTION)


def test_a_year_before_keeps_the_day_and_moves_leap_day_to_february_28() -> None:
    assert a_year_before(date(2027, 1, 15)) == date(2026, 1, 15)
    assert a_year_before(date(2028, 2, 29)) == date(2027, 2, 28)


def test_pages_with_no_date_open_on_today_in_their_jurisdiction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_now(monkeypatch, NEW_YEARS_EVE_EASTERN)
    with _client() as client:
        for path in ("/", "/navigator", "/chat", "/rule-map", "/documents", "/tax-consent"):
            page = client.get(path, params={"jurisdiction": "pa"})
            assert page.status_code == 200, path
            assert _page_date(page.text) == "2026-12-31", path


def test_an_as_of_date_in_the_address_still_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_now(monkeypatch, NEW_YEARS_EVE_EASTERN)
    with _client() as client:
        page = client.get("/navigator", params={"jurisdiction": "pa", "as_of": "2026-06-15"})
    assert page.status_code == 200
    assert _page_date(page.text) == "2026-06-15"
    assert re.search(r'href="/navigator/pa/[^"?]+\?as_of=2026-06-15"', page.text)


def test_chapter_links_carry_a_date_only_when_it_is_not_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_now(monkeypatch, NEW_YEARS_EVE_EASTERN)
    assert chapter_path("pa", "x", "2026-12-31", "public") == "/navigator/pa/x"
    assert chapter_path("gu", "x", "2026-12-31", "public") == "/navigator/gu/x?as_of=2026-12-31"


def test_api_calls_with_no_date_read_today_in_their_jurisdiction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_now(monkeypatch, datetime(2026, 6, 15, 16, 0, tzinfo=UTC))
    with _client() as client:
        undated = client.get("/api/v1/manual/chapters", params={"jurisdiction": "pa"})
        dated = client.get(
            "/api/v1/manual/chapters", params={"jurisdiction": "pa", "as_of": "2026-06-15"}
        )
    assert undated.status_code == dated.status_code == 200
    assert undated.json() == dated.json()


def test_rule_map_compares_with_the_same_day_a_year_earlier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_now(monkeypatch, NEW_YEARS_EVE_EASTERN)
    with _client() as client:
        page = client.get("/rule-map", params={"jurisdiction": "pa", "as_of": "2027-01-15"})
    assert page.status_code == 200
    assert 'name="compare_as_of" id="rm-compare" value="2026-01-15"' in page.text
    request = RuleMapRequest.model_validate(
        {
            "jurisdiction": "pa",
            "as_of_date": "2027-01-15",
            "members": [],
            "case": {"jurisdiction": "pa", "as_of_date": "2027-01-15"},
        }
    )
    assert request.compare_as_of_date == date(2026, 1, 15)
