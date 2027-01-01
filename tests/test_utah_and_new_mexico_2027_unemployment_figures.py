"""Utah's 2027 maximum weekly benefit and New Mexico's 2027 taxable wage base (migration 056)."""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


@pytest.mark.parametrize(
    ("jurisdiction", "key", "on", "cents"),
    [
        ("ut", "ui_max_wba_cents", date(2026, 12, 31), 80_600),
        ("ut", "ui_max_wba_cents", date(2027, 1, 1), 83_800),
        ("nm", "ui_taxable_wage_base_cents", date(2026, 12, 31), 3_480_000),
        ("nm", "ui_taxable_wage_base_cents", date(2027, 1, 1), 3_600_000),
    ],
)
def test_the_2027_amount_starts_on_january_1(
    jurisdiction: str, key: str, on: date, cents: int
) -> None:
    rows = REPO.resolve_parameters(
        jurisdiction=jurisdiction, as_of=on, keys_and_dimensions=[(key, "default")]
    )
    record = rows[(key, "default")]
    assert record.value_int == cents
    if on.year == 2027:
        assert "2027" in record.source_quote
        assert "no source for later dates" not in record.citation
