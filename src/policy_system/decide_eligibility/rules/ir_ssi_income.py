from __future__ import annotations

from policy_system.decide_eligibility.rules.ir_ast import (
    FloorDivConst,
    IntExpr,
    LinearComb,
    MaxZero,
    StepRef,
    add_expr,
    sub_expr,
)


def ssi_countable_income_exprs(
    v_wages: IntExpr, v_unearned: IntExpr, p_gen: IntExpr, p_earn: IntExpr
) -> tuple[IntExpr, IntExpr, IntExpr, IntExpr, IntExpr]:
    """The SSI income worksheet shared by the federal and state-supplement programs.

    Returns countable unearned income, the unused general exclusion, earned income after the
    exclusions, countable earned income, and total countable income, in that order. The
    expressions refer to each other through the worksheet step names the callers declare.
    """
    countable_unearned = MaxZero(sub_expr(v_unearned, p_gen))
    unused_gen = MaxZero(sub_expr(p_gen, v_unearned))
    earned_after_excl = MaxZero(
        LinearComb(((1, v_wages), (-1, p_earn), (-1, StepRef("unused_general_exclusion"))))
    )
    countable_earned = FloorDivConst(StepRef("earned_after_65_exclusion"), 2)
    total_countable = add_expr(StepRef("countable_unearned"), StepRef("countable_earned"))
    return countable_unearned, unused_gen, earned_after_excl, countable_earned, total_countable
