from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import WorksheetLine

CompareOperator = Literal["<=", "<", ">=", ">", "==", "!="]
EligibilityModality = Literal["CERTAIN_ELIGIBLE", "CERTAIN_INELIGIBLE", "CONTINGENT"]


IRProgramName = Literal[
    "SNAP",
    "Territory Nutrition Assistance (NAP/PAN)",
    "WIC",
    "National School Lunch Program",
    "Summer EBT",
    "Medicaid",
    "CHIP",
    "Basic Health Program",
    "ACA Marketplace and Premium Tax Credit",
    "Medicare Savings Programs",
    "Part D Low-Income Subsidy",
    "TANF",
    "LIHEAP",
    "Child Care Assistance (CCDF)",
    "SSI",
    "Section 8 Housing Choice Voucher",
    "Lifeline",
    "Unemployment Insurance",
    "Paid Family and Medical Leave",
    "EITC",
    "Child Tax Credit",
    "Additional Child Tax Credit",
    "Child and Dependent Care Tax Credit",
    "Saver's Credit and Saver's Match",
    "State Individual Income Tax",
    "State Earned Income Tax Credit",
    "State Child Tax Credit",
    "PA Schedule SP Tax Forgiveness",
    "Pennsylvania Property Tax Rent Rebate Program",
    "Philadelphia Wage Tax Refund",
    "Philadelphia Tiered Assistance Program (TAP)",
    "Philadelphia Basic Systems Repair Program",
    "Philadelphia Utility Emergency Services Fund",
    "Chicago Utility Billing Relief",
    "Chicago Emergency Rental Assistance",
    "Cook County Property Tax Relief",
    "NYC Fair Fares",
    "NYC School Tax Credit",
    "NYC Rent Freeze (SCRIE/DRIE)",
    "CrossProgram_SSI_TANF_SNAP_DAG",
]

ALL_IR_PROGRAM_NAMES: tuple[str, ...] = (
    "SNAP",
    "Territory Nutrition Assistance (NAP/PAN)",
    "WIC",
    "National School Lunch Program",
    "Summer EBT",
    "Medicaid",
    "CHIP",
    "Basic Health Program",
    "ACA Marketplace and Premium Tax Credit",
    "Medicare Savings Programs",
    "Part D Low-Income Subsidy",
    "TANF",
    "LIHEAP",
    "Child Care Assistance (CCDF)",
    "SSI",
    "Section 8 Housing Choice Voucher",
    "Lifeline",
    "Unemployment Insurance",
    "Paid Family and Medical Leave",
    "EITC",
    "Child Tax Credit",
    "Additional Child Tax Credit",
    "Child and Dependent Care Tax Credit",
    "Saver's Credit and Saver's Match",
    "State Individual Income Tax",
    "State Earned Income Tax Credit",
    "State Child Tax Credit",
    "PA Schedule SP Tax Forgiveness",
    "Pennsylvania Property Tax Rent Rebate Program",
    "Philadelphia Wage Tax Refund",
    "Philadelphia Tiered Assistance Program (TAP)",
    "Philadelphia Basic Systems Repair Program",
    "Philadelphia Utility Emergency Services Fund",
    "Chicago Utility Billing Relief",
    "Chicago Emergency Rental Assistance",
    "Cook County Property Tax Relief",
    "NYC Fair Fares",
    "NYC School Tax Credit",
    "NYC Rent Freeze (SCRIE/DRIE)",
    "CrossProgram_SSI_TANF_SNAP_DAG",
)


# ============================================================================
# 1. Declarative QF_LIA Typed Rule IR / AST
# ============================================================================


class IntExpr:
    """Base node for integer-cent / basis-point linear arithmetic expressions in QF_LIA."""


@dataclass(frozen=True)
class ConstInt(IntExpr):
    value: int


@dataclass(frozen=True)
class ParamRef(IntExpr):
    key: str
    dimension: str = "default"


@dataclass(frozen=True)
class VarRef(IntExpr):
    name: str
    lower_bound: int = 0
    upper_bound: int = 50_000_000
    description: str = ""
    controllable: bool = False
    l1_weight: int = 1


@dataclass(frozen=True)
class StepRef(IntExpr):
    """References a previously defined topological worksheet step to keep AST and Z3 DAG O(N)."""

    step_id: str


@dataclass(frozen=True)
class LinearComb(IntExpr):
    terms: tuple[tuple[int, IntExpr], ...]
    offset: int = 0


@dataclass(frozen=True)
class FloorDivConst(IntExpr):
    """
    Exact Euclidean floor division by a positive integer constant d > 0:
    numerator = q * d + r, 0 <= r < d, matching Python's `numerator // divisor` for all Z.
    """

    numerator: IntExpr
    divisor: int

    def __post_init__(self) -> None:
        if self.divisor <= 0:
            raise ValueError(f"FloorDivConst requires positive divisor, got {self.divisor}")


@dataclass(frozen=True)
class CeilDivConst(IntExpr):
    """
    Exact ceiling division by a positive integer constant d > 0:
    (numerator + d - 1) = q * d + r, 0 <= r < d, matching `(numerator + d - 1) // d`.
    """

    numerator: IntExpr
    divisor: int

    def __post_init__(self) -> None:
        if self.divisor <= 0:
            raise ValueError(f"CeilDivConst requires positive divisor, got {self.divisor}")


@dataclass(frozen=True)
class MaxZero(IntExpr):
    expr: IntExpr


@dataclass(frozen=True)
class MinExpr(IntExpr):
    left: IntExpr
    right: IntExpr


@dataclass(frozen=True)
class MaxExpr(IntExpr):
    left: IntExpr
    right: IntExpr


@dataclass(frozen=True)
class IteInt(IntExpr):
    cond: BoolExpr
    then_expr: IntExpr
    else_expr: IntExpr


class BoolExpr:
    """Base node for quantifier-free linear integer boolean formulas in QF_LIA."""


@dataclass(frozen=True)
class BoolConst(BoolExpr):
    value: bool


@dataclass(frozen=True)
class CompareOp(BoolExpr):
    op: CompareOperator
    left: IntExpr
    right: IntExpr


@dataclass(frozen=True)
class AndExpr(BoolExpr):
    args: tuple[BoolExpr, ...]


@dataclass(frozen=True)
class OrExpr(BoolExpr):
    args: tuple[BoolExpr, ...]


@dataclass(frozen=True)
class NotExpr(BoolExpr):
    arg: BoolExpr


@dataclass(frozen=True)
class ImpliesExpr(BoolExpr):
    antecedent: BoolExpr
    consequent: BoolExpr


@dataclass(frozen=True)
class NamedRuleGuard:
    rule_id: str
    citation: str
    condition: BoolExpr
    description: str = ""


@dataclass(frozen=True)
class WorksheetStepSpec:
    step_id: str
    label: str
    citation: str
    expr: IntExpr


@dataclass(frozen=True)
class ProgramRuleSpec:
    program: str
    jurisdiction: str
    as_of_date: date
    variables: tuple[VarRef, ...]
    parameters: tuple[ParamRef, ...]
    steps: tuple[WorksheetStepSpec, ...]
    guards: tuple[NamedRuleGuard, ...]
    monthly_benefit_expr: IntExpr
    annual_benefit_expr: IntExpr
    citations: tuple[str, ...] = ()


def add_expr(*exprs: IntExpr, offset: int = 0) -> IntExpr:
    return LinearComb(tuple((1, e) for e in exprs), offset=offset)


def sub_expr(left: IntExpr, right: IntExpr, offset: int = 0) -> IntExpr:
    return LinearComb(((1, left), (-1, right)), offset=offset)


def scale_expr(coeff: int, expr: IntExpr, offset: int = 0) -> IntExpr:
    return LinearComb(((coeff, expr),), offset=offset)


# ============================================================================
# 2. Compiler Target A: Deterministic Integer-Cent Python Evaluator
# ============================================================================


class ConcreteIRResult(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    eligible: bool
    monthly_benefit_cents: int
    annual_benefit_cents: int
    violated_rule_ids: list[str] = Field(default_factory=list)
    violated_citations: list[str] = Field(default_factory=list)
    step_values: dict[str, int] = Field(default_factory=dict)
    worksheet: list[WorksheetLine] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


def _eval_int_node(
    node: IntExpr,
    params: dict[tuple[str, str], int],
    env: dict[str, int],
    steps: dict[str, int],
) -> int:
    if isinstance(node, ConstInt):
        return node.value
    if isinstance(node, ParamRef):
        pkey = (node.key, node.dimension)
        if pkey not in params:
            raise KeyError(f"Missing resolved parameter {pkey} during Rule IR evaluation.")
        return params[pkey]
    if isinstance(node, VarRef):
        if node.name not in env:
            raise KeyError(f"Missing concrete input variable '{node.name}' during Rule IR evaluation.")
        return env[node.name]
    if isinstance(node, StepRef):
        if node.step_id not in steps:
            raise KeyError(f"StepRef '{node.step_id}' referenced before topological definition.")
        return steps[node.step_id]
    if isinstance(node, LinearComb):
        acc = node.offset
        for coeff, sub_node in node.terms:
            acc += coeff * _eval_int_node(sub_node, params, env, steps)
        return acc
    if isinstance(node, FloorDivConst):
        num = _eval_int_node(node.numerator, params, env, steps)
        return num // node.divisor
    if isinstance(node, CeilDivConst):
        num = _eval_int_node(node.numerator, params, env, steps)
        return (num + node.divisor - 1) // node.divisor
    if isinstance(node, MaxZero):
        val = _eval_int_node(node.expr, params, env, steps)
        return val if val > 0 else 0
    if isinstance(node, MinExpr):
        lv = _eval_int_node(node.left, params, env, steps)
        rv = _eval_int_node(node.right, params, env, steps)
        return lv if lv <= rv else rv
    if isinstance(node, MaxExpr):
        lv = _eval_int_node(node.left, params, env, steps)
        rv = _eval_int_node(node.right, params, env, steps)
        return lv if lv >= rv else rv
    if isinstance(node, IteInt):
        cond_val = _eval_bool_node(node.cond, params, env, steps)
        branch = node.then_expr if cond_val else node.else_expr
        return _eval_int_node(branch, params, env, steps)
    raise TypeError(f"Unsupported IntExpr node: {type(node)!r}")


def _eval_bool_node(
    node: BoolExpr,
    params: dict[tuple[str, str], int],
    env: dict[str, int],
    steps: dict[str, int],
) -> bool:
    if isinstance(node, BoolConst):
        return node.value
    if isinstance(node, CompareOp):
        lv = _eval_int_node(node.left, params, env, steps)
        rv = _eval_int_node(node.right, params, env, steps)
        if node.op == "<=":
            return lv <= rv
        if node.op == "<":
            return lv < rv
        if node.op == ">=":
            return lv >= rv
        if node.op == ">":
            return lv > rv
        if node.op == "==":
            return lv == rv
        if node.op == "!=":
            return lv != rv
        raise ValueError(f"Unknown CompareOp: {node.op!r}")
    if isinstance(node, AndExpr):
        return all(_eval_bool_node(a, params, env, steps) for a in node.args)
    if isinstance(node, OrExpr):
        return any(_eval_bool_node(a, params, env, steps) for a in node.args)
    if isinstance(node, NotExpr):
        return not _eval_bool_node(node.arg, params, env, steps)
    if isinstance(node, ImpliesExpr):
        return (not _eval_bool_node(node.antecedent, params, env, steps)) or _eval_bool_node(
            node.consequent, params, env, steps
        )
    raise TypeError(f"Unsupported BoolExpr node: {type(node)!r}")


def evaluate_concrete(
    spec: ProgramRuleSpec,
    params: dict[tuple[str, str], int],
    env: dict[str, int],
) -> ConcreteIRResult:
    """Evaluates a declarative ProgramRuleSpec deterministically in integer-cent Python."""
    step_vals: dict[str, int] = {}
    worksheet: list[WorksheetLine] = []
    for st in spec.steps:
        val = _eval_int_node(st.expr, params, env, step_vals)
        step_vals[st.step_id] = val
        worksheet.append(
            WorksheetLine(
                step=st.step_id,
                label=st.label,
                amount_cents=val,
                citation=st.citation,
            )
        )

    violated_ids: list[str] = []
    violated_cites: list[str] = []
    for g in spec.guards:
        if not _eval_bool_node(g.condition, params, env, step_vals):
            violated_ids.append(g.rule_id)
            violated_cites.append(g.citation)

    eligible = len(violated_ids) == 0
    monthly_c = (
        _eval_int_node(spec.monthly_benefit_expr, params, env, step_vals) if eligible else 0
    )
    annual_c = (
        _eval_int_node(spec.annual_benefit_expr, params, env, step_vals) if eligible else 0
    )

    return ConcreteIRResult(
        program=spec.program,
        jurisdiction=spec.jurisdiction,
        as_of_date=spec.as_of_date,
        eligible=eligible,
        monthly_benefit_cents=monthly_c,
        annual_benefit_cents=annual_c,
        violated_rule_ids=violated_ids,
        violated_citations=sorted(set(violated_cites)),
        step_values=step_vals,
        worksheet=worksheet,
        citations=sorted(set(spec.citations) | {g.citation for g in spec.guards}),
    )


# ============================================================================
# 3. Compiler Target B: Z3 QF_LIA Symbolic Compiler (Exact Euclidean Division)
# ============================================================================
