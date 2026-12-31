"""Nevada's Medicaid limit for pregnant individuals follows its two 2024 and 2025 increases."""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


@pytest.mark.parametrize(
    ("as_of", "expected_bps"),
    [(date(2025, 3, 1), 19_000), (date(2025, 7, 1), 20_500), (date(2027, 6, 1), 20_500)],
)
def test_nevada_pregnancy_limit_by_period(as_of: date, expected_bps: int) -> None:
    rows = REPO.resolve_parameters(
        jurisdiction="nv",
        as_of=as_of,
        keys_and_dimensions=[("medicaid_pregnant_magi_bps", "default")],
    )
    assert rows[("medicaid_pregnant_magi_bps", "default")].value_int == expected_bps
