"""The IRS Tax Table as a rule step: under $100,000 of taxable income, tax is figured on the
midpoint of the income's row (Form 1040 instructions, Tax Table). The plain evaluator does the
same with evaluator_params.tax_table_income_cents."""

from __future__ import annotations

from policy_system.decide_eligibility.rules.ir_ast import (
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
    scale_expr,
    sub_expr,
)


def tax_table_income_expr(taxable_income_cents: IntExpr) -> IntExpr:
    """The income the tax is figured on: the row midpoint under $100,000, else the income itself.

    Rows are $5 wide below $5 ($0 to $5 is taxed at $0, then $10), $15 below $25, $25 wide from
    $25 to $3,000, and $50 wide from $3,000 to $100,000."""
    dollars = FloorDivConst(taxable_income_cents, 100)
    return IteInt(
        CompareOp(">=", taxable_income_cents, ConstInt(10_000_000)),
        taxable_income_cents,
        IteInt(
            CompareOp(">=", dollars, ConstInt(3_000)),
            scale_expr(5_000, FloorDivConst(sub_expr(dollars, ConstInt(3_000)), 50), offset=302_500),
            IteInt(
                CompareOp(">=", dollars, ConstInt(25)),
                scale_expr(2_500, FloorDivConst(sub_expr(dollars, ConstInt(25)), 25), offset=3_750),
                IteInt(
                    CompareOp(">=", dollars, ConstInt(15)),
                    ConstInt(2_000),
                    IteInt(CompareOp(">=", dollars, ConstInt(5)), ConstInt(1_000), ConstInt(0)),
                ),
            ),
        ),
    )
