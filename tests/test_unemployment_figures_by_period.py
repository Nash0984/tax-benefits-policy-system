"""Unemployment insurance figures hold each agency's amount for each period it set (migration 039).

They were held at one amount from January 2025 to September 2028, most of them July 2026's.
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
    ("jurisdiction", "key", "on", "value"),
    [
        # Kentucky: $720 from July 6, 2025 and $746 from July 5, 2026; 16 weeks.
        ("ky", "ui_max_wba_cents", date(2026, 1, 15), 72_000),
        ("ky", "ui_max_wba_cents", date(2026, 8, 1), 74_600),
        # Texas: $605 from October 5, 2025 and $619 from October 4, 2026.
        ("tx", "ui_max_wba_cents", date(2026, 3, 1), 60_500),
        ("tx", "ui_max_wba_cents", date(2026, 11, 1), 61_900),
        # North Dakota's maximum went down to $800 from July 5, 2026.
        ("nd", "ui_max_wba_cents", date(2026, 8, 1), 80_000),
        # Nevada's wage base: $41,800 for 2025 and $43,700 for 2026.
        ("nv", "ui_taxable_wage_base_cents", date(2025, 6, 1), 4_180_000),
        ("nv", "ui_taxable_wage_base_cents", date(2026, 6, 1), 4_370_000),
        # Maximum weeks follow the unemployment rate: North Carolina and Tennessee pay 12.
        ("nc", "ui_max_weeks", date(2026, 6, 1), 12),
        ("tn", "ui_max_weeks", date(2026, 6, 1), 12),
        # Louisiana's weeks follow its unemployment rate from claims filed on January 5, 2025, and
        # Idaho's top row of the weeks table is 21 at a rate of 3% to 3.9%.
        ("la", "ui_max_weeks", date(2025, 1, 3), 26),
        ("la", "ui_max_weeks", date(2026, 6, 1), 12),
        ("id", "ui_max_weeks", date(2026, 6, 1), 21),
    ],
)
def test_figures_follow_each_agencys_period(jurisdiction: str, key: str, on: date, value: int) -> None:
    assert _figure(jurisdiction, key, on) == value


def test_every_unemployment_row_from_this_change_quotes_its_figure() -> None:
    rows = [
        row
        for row, _, _, _, end in REPO.parameters
        if end is None and row.param_key.startswith("ui_") and row.checked_date == date(2026, 12, 26)
    ]
    assert len(rows) > 400
    assert [row.param_id for row in rows if not verify_parameter_against_quote(row)[0]] == []
