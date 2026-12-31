"""Federal tax on taxable income under $100,000 comes from the IRS Tax Table.

The Form 1040 instructions require the Tax Table for taxable income under $100,000. Its rows are
$0 to $5, $5 to $15, $15 to $25, then $25 wide up to $3,000 and $50 wide up to $100,000, and each
row's tax is the tax on its midpoint, rounded to the dollar. The Navigator taxed the exact amount,
so a head of household with $11,850 of taxable income owed $1,185 instead of the table's $1,188,
and the Child Tax Credit and Additional Child Tax Credit split moved with it.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.evaluator_params import (
    TAX_TABLE_LIMIT_CENTS,
    compute_federal_regular_tax_cents,
    tax_table_income_cents,
)
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_programs_tax import build_ctc_actc_rule_ir
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
ON = date(2026, 11, 27)


@pytest.mark.parametrize(
    ("taxable_dollars", "midpoint_cents"),
    [(0, 0), (4, 0), (5, 1_000), (14, 1_000), (15, 2_000), (24, 2_000), (25, 3_750), (49, 3_750),
     (2_999, 298_750), (3_000, 302_500), (11_850, 1_187_500), (11_899, 1_187_500), (99_999, 9_997_500)],
)
def test_each_row_is_taxed_at_its_midpoint(taxable_dollars: int, midpoint_cents: int) -> None:
    assert tax_table_income_cents(taxable_dollars * 100) == midpoint_cents


def test_from_100000_the_tax_is_on_the_income_itself() -> None:
    assert tax_table_income_cents(TAX_TABLE_LIMIT_CENTS) == TAX_TABLE_LIMIT_CENTS
    assert tax_table_income_cents(TAX_TABLE_LIMIT_CENTS + 1_234) == TAX_TABLE_LIMIT_CENTS + 1_234


def _tax(agi_cents: int) -> int:
    tax, _, _, error = compute_federal_regular_tax_cents(REPO, "pa", ON, "head_of_household", agi_cents, 0)
    assert error is None and tax is not None
    return tax


def test_the_head_of_household_11850_row_owes_1188() -> None:
    # $36,000 less the $24,150 TY2026 head of household standard deduction is $11,850.
    assert _tax(3_600_000) == 118_800


@pytest.mark.parametrize("agi_cents", [2_500_000, 3_600_000, 5_000_000, 9_000_000, 13_000_000])
def test_the_rule_map_calculation_uses_the_same_table(agi_cents: int) -> None:
    spec, values = build_ctc_actc_rule_ir(REPO, "pa", ON, "head_of_household", 2)
    out = evaluate_concrete(spec, values, {"annual_earned_income_cents": agi_cents, "annual_agi_cents": agi_cents})
    steps = {line.step: line.amount_cents for line in out.worksheet}
    assert steps["regular_tax_liability"] == _tax(agi_cents)
