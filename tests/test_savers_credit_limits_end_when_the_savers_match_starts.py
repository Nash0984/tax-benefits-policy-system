"""The Saver's Credit limits end on December 31, 2026, when the Saver's Match starts (migration 057)."""

from __future__ import annotations

from datetime import date

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
CREDIT = ("savers_25b_50pct_cap_cents", "single")
MATCH = ("savers_match_phaseout_start_cents", "single")


def test_the_savers_credit_limit_holds_through_2026_only() -> None:
    before = REPO.resolve_parameters(jurisdiction="us", as_of=date(2026, 12, 31), keys_and_dimensions=[CREDIT])
    after = REPO.resolve_parameters(jurisdiction="us", as_of=date(2027, 1, 1), keys_and_dimensions=[CREDIT])
    assert before[CREDIT].value_int == 2_425_000
    assert CREDIT not in after


def test_the_savers_match_limit_starts_in_2027() -> None:
    rows = REPO.resolve_parameters(jurisdiction="us", as_of=date(2027, 1, 1), keys_and_dimensions=[MATCH])
    assert rows[MATCH].value_int == 2_050_000
