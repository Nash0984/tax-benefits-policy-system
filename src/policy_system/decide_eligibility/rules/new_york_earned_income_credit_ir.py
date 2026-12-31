"""Rule steps for New York State's and New York City's earned income credits.

The State credit is reduced by the household credit (Form IT-215 line 16).

N.Y. Tax Law sec. 606(d) gives 30% of the federal credit, less the smaller of the New York State
tax and the household credit of sec. 606(b). The household credit tables 1 and 2 of the IT-201-I
are figures in migration 034."""

from __future__ import annotations

from datetime import date, datetime

from policy_system.decide_eligibility.rules.household_units import FilingStatus
from policy_system.decide_eligibility.rules.ir_ast import (
    CompareOp,
    ConstInt,
    IntExpr,
    IteInt,
    MaxZero,
    MinExpr,
    StepRef,
    VarRef,
    WorksheetStepSpec,
    scale_expr,
    sub_expr,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def nys_household_credit_rows(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus,
    num_dependents: int,
    as_of_recorded: datetime | None = None,
) -> list[tuple[int, int]]:
    """The New York State household credit by federal AGI for this household, as (AGI upper bound
    in cents, credit in cents), lowest bound first; empty outside New York. Table 1 is for a single
    filer; table 2 counts the dependents plus one for the filer and one for a spouse on a joint
    return, adding the "over 7" column for each person over 7."""
    single = filing_status == "single"
    bounds = (5_000, 6_000, 7_000, 20_000, 25_000, 28_000) if single else (5_000, 6_000, 7_000, 20_000, 22_000, 25_000, 28_000, 32_000)
    people = max(0, num_dependents) + (2 if filing_status == "married_filing_jointly" else 1)
    keys: list[tuple[str, str]] = []
    for upper in bounds:
        if single:
            keys.append(("nys_household_credit_cents", f"single:agi_to_{upper}"))
        else:
            keys.append(("nys_household_credit_cents", f"household:agi_to_{upper}:size_{min(7, people)}"))
            keys.append(("nys_household_credit_cents", f"household:agi_to_{upper}:each_over_7"))
    res = repo.resolve_parameters(jurisdiction, as_of_date, keys, as_of_recorded)
    rows: list[tuple[int, int]] = []
    for upper in bounds:
        if single:
            rec = res.get(("nys_household_credit_cents", f"single:agi_to_{upper}"))
            if rec is None:
                return []
            rows.append((upper * 100, rec.value_int))
            continue
        base = res.get(("nys_household_credit_cents", f"household:agi_to_{upper}:size_{min(7, people)}"))
        extra = res.get(("nys_household_credit_cents", f"household:agi_to_{upper}:each_over_7"))
        if base is None or extra is None:
            return []
        rows.append((upper * 100, base.value_int + max(0, people - 7) * extra.value_int))
    return rows


def new_york_eitc_less_household_credit(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus,
    num_qualifying_children: int,
    v_agi: VarRef,
    eitc_before_household_credit: IntExpr,
    eitc_cite: str,
    state_tax_liability_override_cents: int | None,
    as_of_recorded: datetime | None,
) -> tuple[list[WorksheetStepSpec], set[str], IntExpr]:
    """The worksheet steps, their citations and the credit after the household credit. Outside New
    York, where no household credit table is held, the credit comes back unchanged."""
    hc_rows = nys_household_credit_rows(
        repo, jurisdiction, as_of_date, filing_status, num_qualifying_children, as_of_recorded
    )
    if not hc_rows:
        return [], set(), eitc_before_household_credit
    from policy_system.decide_eligibility.rules.state_income_tax_ir import (
        build_state_pit_steps_and_expr,
    )

    ny_pit_steps, ny_pit_ref, _, ny_pit_cite = build_state_pit_steps_and_expr(
        repo,
        jurisdiction,
        as_of_date,
        filing_status=filing_status,
        num_dependents=num_qualifying_children,
        v_agi=v_agi,
        step_prefix="nys_pit",
        state_tax_liability_override_cents=state_tax_liability_override_cents,
        as_of_recorded=as_of_recorded,
    )
    hc_expr: IntExpr = ConstInt(0)
    for upper_cents, amount_cents in reversed(hc_rows):
        hc_expr = IteInt(CompareOp("<=", v_agi, ConstInt(upper_cents)), ConstInt(amount_cents), hc_expr)
    hc_cite = "N.Y. Tax Law sec. 606(b); Form IT-201-I, New York State household credit"
    steps = [
        *ny_pit_steps,
        WorksheetStepSpec("nys_household_credit", "New York State Household Credit", hc_cite, hc_expr),
        WorksheetStepSpec(
            "nys_eitc_before_household_credit",
            "New York State Earned Income Credit Before Household Credit (30%)",
            eitc_cite,
            eitc_before_household_credit,
        ),
    ]
    after = MaxZero(
        sub_expr(
            StepRef("nys_eitc_before_household_credit"),
            MinExpr(ny_pit_ref, StepRef("nys_household_credit")),
        )
    )
    return steps, {ny_pit_cite, hc_cite}, after


def nyc_exact_1bps_scaled_tree(
    nyagi_d_ref: IntExpr,
    fed_eitc_ref: IntExpr,
    lo_d: int,
    hi_d: int,
    base_bps: int,
    t_start_minus_1: int,
    slope_ppm: int,
) -> IntExpr:
    """
    Partitions an NYC EITC $2,500 ramp [lo_d, hi_d] into exact 1-bps sub-intervals and emits
    a balanced O(log K) QF_LIA IteInt tree returning `bps * fed_eitc_ref` (with zero FloorDivConst
    nodes inside the tree so Z3 solves in <5 ms with exact single-cent parity!).
    """
    intervals: list[tuple[int, int, int]] = []
    cur_lo = lo_d
    cur_bps = base_bps - ((cur_lo - t_start_minus_1) * slope_ppm + 50) // 100
    for d in range(lo_d + 1, hi_d + 1):
        b = base_bps - ((d - t_start_minus_1) * slope_ppm + 50) // 100
        if b != cur_bps:
            intervals.append((cur_lo, d - 1, cur_bps))
            cur_lo = d
            cur_bps = b
    intervals.append((cur_lo, hi_d, cur_bps))

    def _rec(arr: list[tuple[int, int, int]]) -> IntExpr:
        if len(arr) == 1:
            return scale_expr(arr[0][2], fed_eitc_ref)
        mid = len(arr) // 2
        split_hi = arr[mid - 1][1]
        return IteInt(
            CompareOp("<=", nyagi_d_ref, ConstInt(split_hi)),
            _rec(arr[:mid]),
            _rec(arr[mid:]),
        )

    return _rec(intervals)
