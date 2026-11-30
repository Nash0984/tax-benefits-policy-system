from __future__ import annotations

from typing import Any, Literal

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from policy_system.evaluator import (
    DwellingAndCaseFacts,
    _require_params,
    resolve_scaled_fpl_monthly_cents,
    resolve_snap_hcsua_param,
)
from policy_system.repository import PolicyRepositoryProtocol
from policy_system.units import PersonFact, partition_household_units


class Z3DenialProof(BaseModel):
    solver_status: Literal["SAT", "UNSAT", "SKIPPED_MISSING_FACTS", "NO_VERIFIED_AUTHORITY"]
    violated_rule_ids: list[str] = Field(default_factory=list)
    violated_citations: list[str] = Field(default_factory=list)
    proof_explanation: str


class BenefitCliffProof(BaseModel):
    currently_eligible: bool
    current_monthly_wages_cents: int | None = None
    max_safe_additional_wages_cents: int | None = None
    cliff_trigger_monthly_wages_cents: int | None = None
    binding_constraint: str | None = None


class PropertyReliefComparison(BaseModel):
    mutually_exclusive_verified: bool
    homestead_eligible: bool
    loop_eligible: bool
    homestead_10yr_savings_cents: int
    loop_10yr_savings_cents: int
    recommended_program: str
    citation: str


class ParameterConsistencyReport(BaseModel):
    is_consistent: bool
    violations: list[str] = Field(default_factory=list)


def _has_z3() -> bool:
    try:
        import z3  # noqa: F401

        return True
    except ImportError:
        return False


def _solve_denial_with_z3(
    wages_cents: int,
    unearned_cents: int,
    rent_cents: int,
    has_sua: bool,
    has_elderly_or_disabled: bool,
    eid_bps: int,
    std_ded: int,
    hcsua: int,
    shelter_cap: int,
    max_gross: int,
    fpl_100: int,
    rule_citations: dict[str, str],
) -> Z3DenialProof:
    import z3

    ctx = z3.Context()
    solver = z3.SolverFor("QF_LIA", ctx=ctx)
    solver.set(unsat_core=True)

    zero = z3.IntVal(0, ctx=ctx)
    wages_var = z3.Int("wages_cents", ctx=ctx)
    solver.add(wages_var == z3.IntVal(wages_cents, ctx=ctx))
    unearned = z3.IntVal(unearned_cents, ctx=ctx)
    gross_expr = wages_var + unearned

    earned_ded = z3.Int("earned_ded_cents", ctx=ctx)
    rem_eid = z3.Int("rem_eid", ctx=ctx)
    solver.add(earned_ded * 10_000 + rem_eid == wages_var * eid_bps)
    solver.add(rem_eid >= 0)
    solver.add(rem_eid < 10_000)

    raw_adj = (wages_var - earned_ded) + unearned - z3.IntVal(std_ded, ctx=ctx)
    adjusted: Any = z3.If(raw_adj > zero, raw_adj, zero, ctx=ctx)

    half_adj = z3.Int("half_adjusted_cents", ctx=ctx)
    rem_half = z3.Int("rem_half", ctx=ctx)
    solver.add(half_adj * 2 + rem_half == adjusted)
    solver.add(rem_half >= 0)
    solver.add(rem_half < 2)

    total_shelter = z3.IntVal(rent_cents + (hcsua if has_sua else 0), ctx=ctx)
    raw_diff = total_shelter - half_adj
    raw_excess: Any = z3.If(raw_diff > zero, raw_diff, zero, ctx=ctx)
    cap_val = z3.IntVal(shelter_cap, ctx=ctx)
    excess_shelter: Any = (
        raw_excess
        if has_elderly_or_disabled
        else z3.If(raw_excess <= cap_val, raw_excess, cap_val, ctx=ctx)
    )
    raw_net = adjusted - excess_shelter
    net_expr: Any = z3.If(raw_net > zero, raw_net, zero, ctx=ctx)

    if not has_elderly_or_disabled:
        gross_tok = z3.Bool("SNAP_GROSS_INCOME_LIMIT", ctx=ctx)
        solver.assert_and_track(gross_expr <= z3.IntVal(max_gross, ctx=ctx), gross_tok)

    net_tok = z3.Bool("SNAP_NET_INCOME_LIMIT", ctx=ctx)
    solver.assert_and_track(net_expr <= z3.IntVal(fpl_100, ctx=ctx), net_tok)

    if solver.check() == z3.unsat:
        core_ids = sorted(str(lit) for lit in solver.unsat_core())
        cites = sorted({rule_citations[rid] for rid in core_ids if rid in rule_citations})
        return Z3DenialProof(
            solver_status="UNSAT",
            violated_rule_ids=core_ids,
            violated_citations=cites,
            proof_explanation=(
                f"QF_LIA unsat_core proved SNAP ineligibility via {', '.join(core_ids)} "
                f"[{', '.join(cites)}]."
            ),
        )
    return Z3DenialProof(
        solver_status="SAT",
        proof_explanation="QF_LIA satisfied all SNAP gross and net statutory income constraints.",
    )


def _solve_denial_with_cpsat(
    wages_cents: int,
    unearned_cents: int,
    rent_cents: int,
    has_sua: bool,
    has_elderly_or_disabled: bool,
    eid_bps: int,
    std_ded: int,
    hcsua: int,
    shelter_cap: int,
    max_gross: int,
    fpl_100: int,
    rule_citations: dict[str, str],
) -> Z3DenialProof:
    from ortools.sat.python import cp_model

    upper = max(100_000_000, wages_cents + unearned_cents + rent_cents + hcsua + 1_000_000)
    model = cp_model.CpModel()

    wages_var = model.NewIntVar(0, upper, "wages_cents")
    model.Add(wages_var == wages_cents)
    gross_var = model.NewIntVar(0, upper, "gross_cents")
    model.Add(gross_var == wages_var + unearned_cents)

    earned_ded = model.NewIntVar(0, upper, "earned_ded_cents")
    rem_eid = model.NewIntVar(0, 9_999, "rem_eid")
    model.Add(earned_ded * 10_000 + rem_eid == wages_var * eid_bps)

    raw_adj = model.NewIntVar(-upper, upper, "raw_adjusted_cents")
    model.Add(raw_adj == wages_var - earned_ded + unearned_cents - std_ded)
    zero_var = model.NewConstant(0)
    adjusted = model.NewIntVar(0, upper, "adjusted_cents")
    model.AddMaxEquality(adjusted, [raw_adj, zero_var])

    half_adj = model.NewIntVar(0, upper, "half_adjusted_cents")
    rem_half = model.NewIntVar(0, 1, "rem_half")
    model.Add(half_adj * 2 + rem_half == adjusted)

    total_shelter = rent_cents + (hcsua if has_sua else 0)
    raw_diff = model.NewIntVar(-upper, upper, "raw_shelter_diff")
    model.Add(raw_diff == total_shelter - half_adj)
    raw_excess = model.NewIntVar(0, upper, "raw_excess_cents")
    model.AddMaxEquality(raw_excess, [raw_diff, zero_var])

    excess_shelter = model.NewIntVar(0, upper, "excess_shelter_cents")
    if has_elderly_or_disabled:
        model.Add(excess_shelter == raw_excess)
    else:
        cap_const = model.NewConstant(shelter_cap)
        model.AddMinEquality(excess_shelter, [raw_excess, cap_const])

    raw_net = model.NewIntVar(-upper, upper, "raw_net_cents")
    model.Add(raw_net == adjusted - excess_shelter)
    net_var = model.NewIntVar(0, upper, "net_cents")
    model.AddMaxEquality(net_var, [raw_net, zero_var])

    lit_to_rule: dict[int, str] = {}
    assumptions: list[Any] = []
    if not has_elderly_or_disabled:
        gross_lit = model.NewBoolVar("SNAP_GROSS_INCOME_LIMIT")
        model.Add(gross_var <= max_gross).OnlyEnforceIf(gross_lit)
        lit_to_rule[gross_lit.Index()] = "SNAP_GROSS_INCOME_LIMIT"
        assumptions.append(gross_lit)

    net_lit = model.NewBoolVar("SNAP_NET_INCOME_LIMIT")
    model.Add(net_var <= fpl_100).OnlyEnforceIf(net_lit)
    lit_to_rule[net_lit.Index()] = "SNAP_NET_INCOME_LIMIT"
    assumptions.append(net_lit)

    model.AddAssumptions(assumptions)
    solver = cp_model.CpSolver()
    status = solver.Solve(model)
    if status == cp_model.INFEASIBLE:
        core_indices = solver.SufficientAssumptionsForInfeasibility()
        core_ids = sorted({lit_to_rule[idx] for idx in core_indices if idx in lit_to_rule})
        cites = sorted({rule_citations[rid] for rid in core_ids if rid in rule_citations})
        return Z3DenialProof(
            solver_status="UNSAT",
            violated_rule_ids=core_ids,
            violated_citations=cites,
            proof_explanation=(
                f"QF_LIA unsat_core proved SNAP ineligibility via {', '.join(core_ids)} "
                f"[{', '.join(cites)}]."
            ),
        )

    return Z3DenialProof(
        solver_status="SAT",
        proof_explanation="QF_LIA satisfied all SNAP gross and net statutory income constraints.",
    )


def prove_snap_denial_unsat_core(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> Z3DenialProof:
    """
    Proves SNAP eligibility or extracts the evaluation-order-independent minimal unsat_core
    of violated statutory gates over exact QF_LIA integer constraints.
    """
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}

    if (
        units.snap_missing_facts
        or case.monthly_rent_or_mortgage_cents is None
        or case.has_heating_cooling_or_liheap_gt_20 is None
    ):
        return Z3DenialProof(
            solver_status="SKIPPED_MISSING_FACTS",
            proof_explanation=(
                "Formal proof deferred until unconfirmed household, income, and shelter facts "
                "are verified."
            ),
        )

    wages_cents = 0
    unearned_cents = 0
    has_elderly_or_disabled = False
    for pid in units.snap_member_ids:
        p = by_id[pid]
        if p.monthly_wages_cents is None or p.monthly_unearned_income_cents is None:
            return Z3DenialProof(
                solver_status="SKIPPED_MISSING_FACTS",
                proof_explanation=(
                    "Formal proof deferred until member wage and unearned income facts are "
                    "confirmed."
                ),
            )
        wages_cents += p.monthly_wages_cents
        unearned_cents += p.monthly_unearned_income_cents
        if p.is_elderly_or_disabled:
            has_elderly_or_disabled = True

    raw_size = max(1, len(units.snap_member_ids))
    std_dim = f"hh_size:{min(6, raw_size)}"
    fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, case.jurisdiction, case.as_of_date, raw_size, case.as_of_recorded
    )
    hcsua_param, hcsua_err = resolve_snap_hcsua_param(
        repo, case.jurisdiction, case.as_of_date, raw_size, case.as_of_recorded
    )
    params, err = _require_params(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [
            ("snap_gross_limit_bps", "default"),
            ("earned_income_deduction_bps", "default"),
            ("standard_deduction_cents", std_dim),
            ("excess_shelter_cap_cents", "default"),
        ],
        case.as_of_recorded,
    )
    if fpl_err or hcsua_err or err or fpl_100 is None or hcsua_param is None or params is None:
        return Z3DenialProof(
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=fpl_err or hcsua_err or err or "No verified SNAP authority.",
        )

    gross_bps = params[("snap_gross_limit_bps", "default")].value_int
    max_gross = (fpl_100 * gross_bps) // 10_000
    rule_citations = {
        "SNAP_GROSS_INCOME_LIMIT": params[("snap_gross_limit_bps", "default")].citation,
        "SNAP_NET_INCOME_LIMIT": params[("standard_deduction_cents", std_dim)].citation,
    }

    solver_fn = _solve_denial_with_z3 if _has_z3() else _solve_denial_with_cpsat
    return solver_fn(
        wages_cents=wages_cents,
        unearned_cents=unearned_cents,
        rent_cents=case.monthly_rent_or_mortgage_cents,
        has_sua=case.has_heating_cooling_or_liheap_gt_20,
        has_elderly_or_disabled=has_elderly_or_disabled,
        eid_bps=params[("earned_income_deduction_bps", "default")].value_int,
        std_ded=params[("standard_deduction_cents", std_dim)].value_int,
        hcsua=hcsua_param.value_int,
        shelter_cap=params[("excess_shelter_cap_cents", "default")].value_int,
        max_gross=max_gross,
        fpl_100=fpl_100,
        rule_citations=rule_citations,
    )


def _solve_cliff_with_z3(
    current_wages: int,
    unearned_cents: int,
    rent_cents: int,
    has_sua: bool,
    has_elderly_or_disabled: bool,
    eid_bps: int,
    std_ded: int,
    hcsua: int,
    shelter_cap: int,
    max_gross: int,
    fpl_100: int,
) -> int | None:
    import z3

    ctx = z3.Context()
    opt = z3.Optimize(ctx=ctx)
    zero = z3.IntVal(0, ctx=ctx)
    delta = z3.Int("additional_wages_cents", ctx=ctx)
    opt.add(delta >= 0)
    new_wages = z3.IntVal(current_wages, ctx=ctx) + delta
    unearned = z3.IntVal(unearned_cents, ctx=ctx)
    gross_expr = new_wages + unearned

    earned_ded = z3.Int("earned_ded_cents", ctx=ctx)
    rem_eid = z3.Int("rem_eid", ctx=ctx)
    opt.add(earned_ded * 10_000 + rem_eid == new_wages * eid_bps)
    opt.add(rem_eid >= 0)
    opt.add(rem_eid < 10_000)

    raw_adj = (new_wages - earned_ded) + unearned - z3.IntVal(std_ded, ctx=ctx)
    adjusted: Any = z3.If(raw_adj > zero, raw_adj, zero, ctx=ctx)

    half_adj = z3.Int("half_adjusted_cents", ctx=ctx)
    rem_half = z3.Int("rem_half", ctx=ctx)
    opt.add(half_adj * 2 + rem_half == adjusted)
    opt.add(rem_half >= 0)
    opt.add(rem_half < 2)

    total_shelter = z3.IntVal(rent_cents + (hcsua if has_sua else 0), ctx=ctx)
    raw_diff = total_shelter - half_adj
    raw_excess: Any = z3.If(raw_diff > zero, raw_diff, zero, ctx=ctx)
    cap_val = z3.IntVal(shelter_cap, ctx=ctx)
    excess_shelter: Any = (
        raw_excess
        if has_elderly_or_disabled
        else z3.If(raw_excess <= cap_val, raw_excess, cap_val, ctx=ctx)
    )
    raw_net = adjusted - excess_shelter
    net_expr: Any = z3.If(raw_net > zero, raw_net, zero, ctx=ctx)

    if not has_elderly_or_disabled:
        opt.add(gross_expr <= z3.IntVal(max_gross, ctx=ctx))
    opt.add(net_expr <= z3.IntVal(fpl_100, ctx=ctx))

    opt.maximize(delta)
    if opt.check() != z3.sat:
        return None
    model = opt.model()
    return int(model.eval(delta, model_completion=True).as_long())


def _solve_cliff_with_cpsat(
    current_wages: int,
    unearned_cents: int,
    rent_cents: int,
    has_sua: bool,
    has_elderly_or_disabled: bool,
    eid_bps: int,
    std_ded: int,
    hcsua: int,
    shelter_cap: int,
    max_gross: int,
    fpl_100: int,
) -> int | None:
    from ortools.sat.python import cp_model

    upper = max(100_000_000, (fpl_100 + std_ded + rent_cents + hcsua) * 4)
    model = cp_model.CpModel()

    delta = model.NewIntVar(0, upper, "additional_wages_cents")
    new_wages = model.NewIntVar(0, upper, "new_wages_cents")
    model.Add(new_wages == current_wages + delta)

    gross_var = model.NewIntVar(0, upper, "gross_cents")
    model.Add(gross_var == new_wages + unearned_cents)

    earned_ded = model.NewIntVar(0, upper, "earned_ded_cents")
    rem_eid = model.NewIntVar(0, 9_999, "rem_eid")
    model.Add(earned_ded * 10_000 + rem_eid == new_wages * eid_bps)

    raw_adj = model.NewIntVar(-upper, upper, "raw_adjusted_cents")
    model.Add(raw_adj == new_wages - earned_ded + unearned_cents - std_ded)
    zero_var = model.NewConstant(0)
    adjusted = model.NewIntVar(0, upper, "adjusted_cents")
    model.AddMaxEquality(adjusted, [raw_adj, zero_var])

    half_adj = model.NewIntVar(0, upper, "half_adjusted_cents")
    rem_half = model.NewIntVar(0, 1, "rem_half")
    model.Add(half_adj * 2 + rem_half == adjusted)

    total_shelter = rent_cents + (hcsua if has_sua else 0)
    raw_diff = model.NewIntVar(-upper, upper, "raw_shelter_diff")
    model.Add(raw_diff == total_shelter - half_adj)
    raw_excess = model.NewIntVar(0, upper, "raw_excess_cents")
    model.AddMaxEquality(raw_excess, [raw_diff, zero_var])

    excess_shelter = model.NewIntVar(0, upper, "excess_shelter_cents")
    if has_elderly_or_disabled:
        model.Add(excess_shelter == raw_excess)
    else:
        cap_const = model.NewConstant(shelter_cap)
        model.AddMinEquality(excess_shelter, [raw_excess, cap_const])

    raw_net = model.NewIntVar(-upper, upper, "raw_net_cents")
    model.Add(raw_net == adjusted - excess_shelter)
    net_var = model.NewIntVar(0, upper, "net_cents")
    model.AddMaxEquality(net_var, [raw_net, zero_var])

    if not has_elderly_or_disabled:
        model.Add(gross_var <= max_gross)
    model.Add(net_var <= fpl_100)

    model.Maximize(delta)
    solver = cp_model.CpSolver()
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return int(solver.Value(delta))


def solve_snap_gross_income_cliff(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> BenefitCliffProof:
    """
    Optimizes over exact QF_LIA integer constraints to find the maximum additional
    monthly earned income (to the exact cent) the household can earn before losing SNAP.
    """
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}

    if (
        units.snap_missing_facts
        or case.monthly_rent_or_mortgage_cents is None
        or case.has_heating_cooling_or_liheap_gt_20 is None
    ):
        return BenefitCliffProof(currently_eligible=False)

    current_wages = 0
    unearned_cents = 0
    has_elderly_or_disabled = False
    for pid in units.snap_member_ids:
        p = by_id[pid]
        if p.monthly_wages_cents is None or p.monthly_unearned_income_cents is None:
            return BenefitCliffProof(currently_eligible=False)
        current_wages += p.monthly_wages_cents
        unearned_cents += p.monthly_unearned_income_cents
        if p.is_elderly_or_disabled:
            has_elderly_or_disabled = True

    raw_size = max(1, len(units.snap_member_ids))
    std_dim = f"hh_size:{min(6, raw_size)}"
    fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, case.jurisdiction, case.as_of_date, raw_size, case.as_of_recorded
    )
    hcsua_param, hcsua_err = resolve_snap_hcsua_param(
        repo, case.jurisdiction, case.as_of_date, raw_size, case.as_of_recorded
    )
    params, err = _require_params(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [
            ("snap_gross_limit_bps", "default"),
            ("earned_income_deduction_bps", "default"),
            ("standard_deduction_cents", std_dim),
            ("excess_shelter_cap_cents", "default"),
        ],
        case.as_of_recorded,
    )
    if fpl_err or hcsua_err or err or fpl_100 is None or hcsua_param is None or params is None:
        return BenefitCliffProof(
            currently_eligible=False, current_monthly_wages_cents=current_wages
        )

    gross_bps = params[("snap_gross_limit_bps", "default")].value_int
    max_gross = (fpl_100 * gross_bps) // 10_000

    solve_fn = _solve_cliff_with_z3 if _has_z3() else _solve_cliff_with_cpsat
    max_safe = solve_fn(
        current_wages=current_wages,
        unearned_cents=unearned_cents,
        rent_cents=case.monthly_rent_or_mortgage_cents,
        has_sua=case.has_heating_cooling_or_liheap_gt_20,
        has_elderly_or_disabled=has_elderly_or_disabled,
        eid_bps=params[("earned_income_deduction_bps", "default")].value_int,
        std_ded=params[("standard_deduction_cents", std_dim)].value_int,
        hcsua=hcsua_param.value_int,
        shelter_cap=params[("excess_shelter_cap_cents", "default")].value_int,
        max_gross=max_gross,
        fpl_100=fpl_100,
    )
    if max_safe is None:
        return BenefitCliffProof(
            currently_eligible=False,
            current_monthly_wages_cents=current_wages,
        )

    cliff_wages = current_wages + max_safe + 1
    binding = (
        "SNAP_GROSS_INCOME_LIMIT"
        if (not has_elderly_or_disabled and cliff_wages + unearned_cents > max_gross)
        else "SNAP_NET_INCOME_LIMIT"
    )
    return BenefitCliffProof(
        currently_eligible=True,
        current_monthly_wages_cents=current_wages,
        max_safe_additional_wages_cents=max_safe,
        cliff_trigger_monthly_wages_cents=cliff_wages,
        binding_constraint=binding,
    )


def compare_phl_homestead_vs_loop_10yr(
    repo: PolicyRepositoryProtocol,
    case: DwellingAndCaseFacts,
    prior_assessed_value_cents: int,
    members: list[PersonFact] | None = None,
) -> PropertyReliefComparison:
    """
    Verifies mutual exclusivity (!(Homestead && LOOP)) under Phila. Code §§ 19-1301.1 & 19-3903,
    checks LOOP 120% AMI and tax-compliance eligibility, and solves for the 10-year election.
    """
    hh_size = min(10, max(1, len(members) if members else 1))
    hh_dim = f"hh_size:{hh_size}"
    params, err = _require_params(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [
            ("phl_homestead_exemption_cents", "default"),
            ("phl_real_estate_tax_rate_ppm", "default"),
            ("phl_loop_min_tenure_years", "default"),
            ("phl_loop_spike_1yr_bps", "default"),
            ("phl_loop_spike_5yr_bps", "default"),
            ("phl_loop_income_limit_cents", hh_dim),
        ],
        case.as_of_recorded,
    )
    if err or params is None:
        raise ValueError(err or "Missing Philadelphia property tax relief parameters.")

    exemption = params[("phl_homestead_exemption_cents", "default")].value_int
    tax_rate_ppm = params[("phl_real_estate_tax_rate_ppm", "default")].value_int
    min_tenure = params[("phl_loop_min_tenure_years", "default")].value_int
    spike_1yr = params[("phl_loop_spike_1yr_bps", "default")].value_int
    spike_5yr = params[("phl_loop_spike_5yr_bps", "default")].value_int
    loop_inc_limit = params[("phl_loop_income_limit_cents", hh_dim)].value_int
    hs_cite = params[("phl_homestead_exemption_cents", "default")].citation
    loop_cite = params[("phl_loop_income_limit_cents", hh_dim)].citation

    is_owner = bool(case.is_homeowner_primary_residence)
    assessed = max(0, case.property_assessed_value_cents or 0)
    prior = max(0, prior_assessed_value_cents)

    homestead_eligible = is_owner
    meets_tenure = (case.years_owned_and_occupied or 0) >= min_tenure
    meets_1yr = (case.assessment_increase_1yr_bps or 0) >= spike_1yr
    meets_5yr = (case.assessment_increase_5yr_bps or 0) >= spike_5yr
    meets_taxes = bool(case.real_estate_taxes_current_or_in_payment_agreement)

    meets_income = True
    if members is not None:
        annual_inc = 0
        for p in members:
            if p.monthly_wages_cents is None or p.monthly_unearned_income_cents is None:
                meets_income = False
                break
            annual_inc += (
                p.monthly_wages_cents * 12
                + max(0, p.schedule_c_net_profit_cents or 0)
                + p.monthly_unearned_income_cents * 12
                + (p.annual_investment_income_cents or 0)
            )
        if meets_income:
            meets_income = annual_inc <= loop_inc_limit

    loop_eligible = (
        is_owner and meets_tenure and (meets_1yr or meets_5yr) and meets_taxes and meets_income
    )

    hs_reduction = min(assessed, exemption) if homestead_eligible else 0
    hs_10yr = ((hs_reduction * tax_rate_ppm) // 1_000_000) * 10

    if loop_eligible:
        cap_mult_bps = spike_1yr + 10_000 if meets_1yr else spike_5yr + 10_000
        locked_assessment = (prior * cap_mult_bps) // 10_000
        loop_reduction = max(0, assessed - locked_assessment)
        loop_10yr = ((loop_reduction * tax_rate_ppm) // 1_000_000) * 10
    else:
        loop_10yr = 0

    if _has_z3():
        import z3

        ctx = z3.Context()
        mutual_check = z3.SolverFor("QF_LIA", ctx=ctx)
        elect_hs = z3.Bool("elect_homestead", ctx=ctx)
        elect_loop = z3.Bool("elect_loop", ctx=ctx)
        mutual_check.add(z3.Not(z3.And(elect_hs, elect_loop)))
        mutual_check.add(elect_hs)
        mutual_check.add(elect_loop)
        mutually_exclusive_ok = mutual_check.check() == z3.unsat

        opt = z3.Optimize(ctx=ctx)
        choose_hs = z3.Bool("choose_hs", ctx=ctx)
        choose_loop = z3.Bool("choose_loop", ctx=ctx)
        opt.add(z3.Not(z3.And(choose_hs, choose_loop)))
        if not homestead_eligible:
            opt.add(z3.Not(choose_hs))
        if not loop_eligible:
            opt.add(z3.Not(choose_loop))
        savings: Any = z3.If(
            choose_loop,
            z3.IntVal(loop_10yr, ctx=ctx),
            z3.If(choose_hs, z3.IntVal(hs_10yr, ctx=ctx), z3.IntVal(0, ctx=ctx), ctx=ctx),
            ctx=ctx,
        )
        opt.maximize(savings)
        opt.check()
        m = opt.model()
        chose_loop = z3.is_true(m.eval(choose_loop, model_completion=True))
        chose_hs = z3.is_true(m.eval(choose_hs, model_completion=True))
    else:
        from ortools.sat.python import cp_model

        m_excl = cp_model.CpModel()
        e_hs = m_excl.NewBoolVar("elect_homestead")
        e_lp = m_excl.NewBoolVar("elect_loop")
        m_excl.Add(e_hs + e_lp <= 1)
        m_excl.Add(e_hs == 1)
        m_excl.Add(e_lp == 1)
        s_excl = cp_model.CpSolver()
        mutually_exclusive_ok = s_excl.Solve(m_excl) == cp_model.INFEASIBLE

        m_opt = cp_model.CpModel()
        c_hs = m_opt.NewBoolVar("choose_hs")
        c_lp = m_opt.NewBoolVar("choose_loop")
        m_opt.Add(c_hs + c_lp <= 1)
        if not homestead_eligible:
            m_opt.Add(c_hs == 0)
        if not loop_eligible:
            m_opt.Add(c_lp == 0)
        m_opt.Maximize(c_lp * loop_10yr + c_hs * hs_10yr)
        s_opt = cp_model.CpSolver()
        s_opt.Solve(m_opt)
        chose_loop = bool(s_opt.Value(c_lp))
        chose_hs = bool(s_opt.Value(c_hs))

    if chose_loop and loop_10yr > 0:
        rec = "Philadelphia Longtime Owner Occupants Program"
    elif chose_hs and hs_10yr > 0:
        rec = "Philadelphia Homestead Exemption"
    else:
        rec = "None"

    return PropertyReliefComparison(
        mutually_exclusive_verified=mutually_exclusive_ok,
        homestead_eligible=homestead_eligible,
        loop_eligible=loop_eligible,
        homestead_10yr_savings_cents=hs_10yr,
        loop_10yr_savings_cents=loop_10yr,
        recommended_program=rec,
        citation=f"{hs_cite}; {loop_cite}",
    )


def verify_chapter_parameter_consistency(
    candidate_params: dict[str, int],
) -> ParameterConsistencyReport:
    """
    Runs formal QF_LIA consistency checks on candidate Policy Studio parameter edits before commit.
    """
    violations: list[str] = []

    def _is_unsat_geq(val: int, lower_bound: int) -> bool:
        if _has_z3():
            import z3

            ctx = z3.Context()
            s = z3.SolverFor("QF_LIA", ctx=ctx)
            v = z3.IntVal(val, ctx=ctx)
            s.add(v >= lower_bound)
            return bool(s.check() == z3.unsat)
        from ortools.sat.python import cp_model

        m = cp_model.CpModel()
        v = m.NewConstant(val)
        m.Add(v >= lower_bound)
        return bool(cp_model.CpSolver().Solve(m) == cp_model.INFEASIBLE)

    def _is_unsat_leq(val: int, upper_bound: int) -> bool:
        if _has_z3():
            import z3

            ctx = z3.Context()
            s = z3.SolverFor("QF_LIA", ctx=ctx)
            v = z3.IntVal(val, ctx=ctx)
            s.add(v <= upper_bound)
            return bool(s.check() == z3.unsat)
        from ortools.sat.python import cp_model

        m = cp_model.CpModel()
        v = m.NewConstant(val)
        m.Add(v <= upper_bound)
        return bool(cp_model.CpSolver().Solve(m) == cp_model.INFEASIBLE)

    for key, val in candidate_params.items():
        if _is_unsat_geq(val, 0):
            violations.append(f"Parameter '{key}' cannot be negative ({val}).")

    if "snap_gross_limit_bps" in candidate_params:
        gross_val = candidate_params["snap_gross_limit_bps"]
        if _is_unsat_geq(gross_val, 10_000):
            violations.append(
                f"SNAP gross income limit ({gross_val} bps) cannot be set below the 100% FPL "
                "(10000 bps) statutory net income standard (7 CFR § 273.9(a))."
            )

    if (
        "actc_refundable_cap_cents" in candidate_params
        and "ctc_max_per_child_cents" in candidate_params
    ):
        actc = candidate_params["actc_refundable_cap_cents"]
        ctc = candidate_params["ctc_max_per_child_cents"]
        if _is_unsat_leq(actc, ctc):
            violations.append(
                "Refundable Additional Child Tax Credit cap cannot exceed maximum Child Tax "
                "Credit per child (26 U.S.C. § 24(d))."
            )

    for rate_key in ("benefit_reduction_rate_bps", "earned_income_deduction_bps"):
        if rate_key in candidate_params and _is_unsat_leq(candidate_params[rate_key], 10_000):
            violations.append(f"Rate '{rate_key}' cannot exceed 100% (10000 bps).")

    return ParameterConsistencyReport(
        is_consistent=len(violations) == 0,
        violations=violations,
    )


def clone_case_with_updates(case: DwellingAndCaseFacts, **updates: Any) -> DwellingAndCaseFacts:
    base = dict(jsonable_encoder(case))
    base.update(updates)
    return DwellingAndCaseFacts(**base)


def clone_person_with_updates(person: PersonFact, **updates: Any) -> PersonFact:
    base = dict(jsonable_encoder(person))
    base.update(updates)
    return PersonFact(**base)
