"""The state median income holds HHS's amount for each federal fiscal year (migration 041).

Each jurisdiction's amount was held from January 2025 to September 2028 at the FY2027 amount,
though LIHEAP must use each year's table from October 1.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.figure_years import figure_year_note
from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _row(jurisdiction: str, key: str, on: date):
    return REPO.resolve_parameters(jurisdiction, on, [(key, "hh_size:4")])[(key, "hh_size:4")]


@pytest.mark.parametrize(
    ("jurisdiction", "key", "on", "cents"),
    [
        ("ky", "smi_60_annual_cents", date(2025, 6, 1), 5_778_300),
        ("ky", "smi_60_annual_cents", date(2026, 6, 1), 6_055_400),
        ("ky", "smi_60_annual_cents", date(2027, 6, 1), 6_247_900),
        ("al", "smi_100_annual_cents", date(2025, 6, 1), 9_545_500),
        ("pr", "smi_100_annual_cents", date(2025, 6, 1), 3_943_800),
    ],
)
def test_each_fiscal_year_has_its_own_amount(jurisdiction: str, key: str, on: date, cents: int) -> None:
    assert _row(jurisdiction, key, on).value_int == cents


def test_the_year_after_fy2027_keeps_fy2027_and_says_so() -> None:
    row = _row("ky", "smi_60_annual_cents", date(2028, 1, 15))
    assert row.value_int == 6_247_900
    note = figure_year_note(row, date(2028, 1, 15))
    assert note is not None and "FY2027" in note


def test_every_state_median_income_row_from_this_change_quotes_its_figure() -> None:
    rows = [
        row
        for row, _, _, _, end in REPO.parameters
        if end is None
        and row.param_key in ("smi_100_annual_cents", "smi_60_annual_cents")
        and row.checked_date == date(2026, 12, 26)
    ]
    assert len(rows) == 384
    assert [row.param_id for row in rows if not verify_parameter_against_quote(row)[0]] == []
