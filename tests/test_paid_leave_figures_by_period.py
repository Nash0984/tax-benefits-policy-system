"""Paid family and medical leave figures hold each agency's amount for each period (migration 040).

They were held at one amount from January 2025 to September 2028, and every program was marked as
paying benefits for that whole time.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _figure(jurisdiction: str, key: str, on: date) -> int:
    return REPO.resolve_parameters(jurisdiction, on, [(key, "default")])[(key, "default")].value_int


@pytest.mark.parametrize(
    ("jurisdiction", "on", "paying"),
    [
        # Delaware and Minnesota began paying on January 1, 2026, Maine on May 1, 2026, and
        # Maryland pays from January 1, 2028.
        ("de", date(2025, 6, 1), 0),
        ("de", date(2026, 6, 1), 1),
        ("mn", date(2025, 6, 1), 0),
        ("me", date(2026, 3, 1), 0),
        ("me", date(2026, 6, 1), 1),
        ("md", date(2027, 6, 1), 0),
    ],
)
def test_a_program_pays_only_from_its_start_date(jurisdiction: str, on: date, paying: int) -> None:
    assert _figure(jurisdiction, "pfml_mandatory_active_flag", on) == paying


@pytest.mark.parametrize(
    ("jurisdiction", "on", "cents"),
    [
        ("ca", date(2026, 3, 1), 176_500),
        ("ma", date(2027, 3, 1), 128_461),
        ("ny", date(2026, 3, 1), 122_853),
        ("co", date(2026, 8, 1), 144_802),
    ],
)
def test_maximum_weekly_benefit_follows_each_period(jurisdiction: str, on: date, cents: int) -> None:
    assert _figure(jurisdiction, "pfml_max_weekly_benefit_cents", on) == cents


def test_every_paid_leave_row_from_this_change_quotes_its_figure() -> None:
    rows = [
        row
        for row, _, _, _, end in REPO.parameters
        if end is None and row.param_key.startswith("pfml_") and row.checked_date == date(2026, 12, 26)
    ]
    assert len(rows) > 150
    assert [row.param_id for row in rows if not verify_parameter_against_quote(row)[0]] == []
