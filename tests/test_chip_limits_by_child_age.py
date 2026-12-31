"""CHIP limits follow each child's age where the jurisdiction sets them by age (migration 045).

California's statewide limit for children is 266 percent (children's Medi-Cal); its 322 percent
covers three counties only. New Mexico's limit is 300 percent to age 5 and 240 percent from 6.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.evaluator_params import resolve_chip_child_limit
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import build_chip_rule_ir
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
ON = date(2026, 11, 29)


@pytest.mark.parametrize(
    ("jurisdiction", "age", "bps"),
    [
        ("ca", 4, 26_600),
        ("ca", 12, 26_600),
        ("nm", 4, 30_000),
        ("nm", 5, 30_000),
        ("nm", 6, 24_000),
        ("nm", 17, 24_000),
        ("pa", 12, 31_400),
    ],
)
def test_each_child_gets_the_limit_for_its_age(jurisdiction: str, age: int, bps: int) -> None:
    rec = resolve_chip_child_limit(REPO, jurisdiction, ON, age)
    assert rec is not None and rec.value_int == bps


def test_a_household_uses_its_highest_limit_among_its_children() -> None:
    _, younger = build_chip_rule_ir(REPO, "nm", ON, 3, child_ages=(4, 12))
    _, older = build_chip_rule_ir(REPO, "nm", ON, 3, child_ages=(12,))
    assert younger[("chip_ceiling_cents", "resolved")] > older[("chip_ceiling_cents", "resolved")]


def test_californias_three_counties_have_322_percent() -> None:
    for fips in ("06075", "06081", "06085"):
        rec = resolve_chip_child_limit(REPO, "ca", ON, 8, county_fips=fips)
        assert rec is not None and rec.value_int == 32_200
    other = resolve_chip_child_limit(REPO, "ca", ON, 8, county_fips="06037")
    assert other is not None and other.value_int == 26_600
