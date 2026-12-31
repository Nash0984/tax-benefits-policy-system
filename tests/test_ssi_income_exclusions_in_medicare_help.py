"""Medicare Savings Programs and Part D Extra Help count income the SSI way.

Each takes the $20 general exclusion from unearned income first, the unused part and $65 from
wages, then half of the wages left (20 CFR 416.1112 and 416.1124, as 42 U.S.C. 1396d(p) and
1395w-114 apply them). A test run that set the $65 exclusion to zero passed every test before.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.healthcare_ir import (
    build_medicare_savings_program_rule_ir,
    build_part_d_lis_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
ON = date(2026, 11, 29)


@pytest.mark.parametrize(
    ("build", "prefix"),
    [(build_medicare_savings_program_rule_ir, "msp"), (build_part_d_lis_rule_ir, "lis")],
)
def test_wages_count_after_the_20_and_65_dollar_exclusions_and_half_the_rest(build, prefix) -> None:
    spec, params = build(REPO, "pa", ON)
    # $1,000 in Social Security and $585 in wages: $980 unearned, ($585 - $65) / 2 = $260 earned.
    result = evaluate_concrete(
        spec, params, {"wages_cents": 58_500, "unearned_cents": 100_000, "countable_resources_cents": 0}
    )
    steps = result.step_values
    assert steps[f"{prefix}_countable_unearned"] == 98_000
    assert steps[f"{prefix}_earned_after_65"] == 52_000
    assert steps[f"{prefix}_countable_income"] == 98_000 + 26_000


@pytest.mark.parametrize(
    ("build", "prefix"),
    [(build_medicare_savings_program_rule_ir, "msp"), (build_part_d_lis_rule_ir, "lis")],
)
def test_the_unused_20_dollars_comes_off_the_wages(build, prefix) -> None:
    spec, params = build(REPO, "pa", ON)
    # No unearned income: ($585 - $20 - $65) / 2 = $250.
    result = evaluate_concrete(
        spec, params, {"wages_cents": 58_500, "unearned_cents": 0, "countable_resources_cents": 0}
    )
    assert result.step_values[f"{prefix}_countable_income"] == 25_000
