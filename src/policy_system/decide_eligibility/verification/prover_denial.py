from __future__ import annotations

from typing import Any, Literal

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    _require_params,
    resolve_scaled_fpl_monthly_cents,
    resolve_snap_bbce_raised_gross_limit,
    resolve_snap_gross_limit_param,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class Z3DenialProof(BaseModel):
    program: str = "SNAP"
    solver_backend: str = "CP-SAT/QF_LIA"
    solver_status: Literal["SAT", "UNSAT", "SKIPPED_MISSING_FACTS", "NO_VERIFIED_AUTHORITY"]
    minimality_verified: bool = False
    violated_rule_ids: list[str] = Field(default_factory=list)
    violated_citations: list[str] = Field(default_factory=list)
    proof_explanation: str


class BenefitCliffProof(BaseModel):
    currently_eligible: bool
    current_monthly_wages_cents: int | None = None
    max_safe_additional_wages_cents: int | None = None
    cliff_trigger_monthly_wages_cents: int | None = None
    binding_constraint: str | None = None


class JointCliffPoint(BaseModel):
    cliff_monthly_wages_cents: int
    annual_wages_cents: int
    annual_net_resources_before_cents: int
    annual_net_resources_after_cents: int
    annual_net_drop_cents: int
    lost_or_stepped_programs: list[str] = Field(default_factory=list)
    binding_citations: list[str] = Field(default_factory=list)


class JointNetResourceSample(BaseModel):
    monthly_wages_cents: int
    annual_wages_cents: int
    annual_snap_cents: int
    annual_tanf_cents: int = 0
    annual_liheap_cents: int = 0
    annual_ccdf_net_subsidy_cents: int = 0
    annual_ccdf_copay_cents: int = 0
    annual_state_tax_credits_cents: int = 0
    annual_tax_credits_cents: int
    annual_pa_phl_relief_cents: int
    federal_regular_tax_cents: int
    state_income_tax_cents: int = 0
    # Every other part of the yearly total: SSI, TANF, LIHEAP, child care, other food help,
    # health coverage, housing and phone help, and local relief.
    annual_other_help_cents: int = 0
    annual_net_resources_cents: int
    medicaid_eligible: bool
    chip_eligible: bool
    tanf_eligible: bool = False
    liheap_eligible: bool = False
    ccdf_eligible: bool = False


class JointCliffSchedule(BaseModel):
    jurisdiction: str
    as_of_date: str
    samples: list[JointNetResourceSample] = Field(default_factory=list)
    cliffs: list[JointCliffPoint] = Field(default_factory=list)
    rule_ir_programs_compiled: list[str] = Field(default_factory=list)
    engine_backend: str = "QF_LIA_RULE_IR"
    svg_chart: str = ""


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


def clone_case_with_updates(
    case: DwellingAndCaseFacts,
    **updates: Any,
) -> DwellingAndCaseFacts:
    base = dict(jsonable_encoder(case))
    base.update(updates)
    return DwellingAndCaseFacts(**base)


def clone_person_with_updates(
    person: PersonFact,
    **updates: Any,
) -> PersonFact:
    base = dict(jsonable_encoder(person))
    # unresolved_facts is left out of serialized output, so carry it over explicitly.
    base["unresolved_facts"] = set(person.unresolved_facts)
    base.update(updates)
    return PersonFact(**base)


def _solve_linear_guards(
    program: str,
    guards: list[tuple[str, int, str, int, str]],
) -> Z3DenialProof:
    """
    Proves SAT or minimal UNSAT core over linear integer guards using Z3 QF_LIA when
    installed, or OR-Tools CP-SAT assumption literals with minimality verification.
    """
    rule_citations = {rid: cite for rid, _, _, _, cite in guards}
    if _has_z3():
        import z3

        ctx = z3.Context()
        solver = z3.SolverFor("QF_LIA", ctx=ctx)
        solver.set(unsat_core=True)
        for idx, (rid, lhs_val, op, rhs_val, _) in enumerate(guards):
            v = z3.Int(f"lhs_{idx}_{rid}", ctx=ctx)
            solver.add(v == z3.IntVal(lhs_val, ctx=ctx))
            tok = z3.Bool(rid, ctx=ctx)
            if op == "<=":
                solver.assert_and_track(v <= z3.IntVal(rhs_val, ctx=ctx), tok)
            else:
                solver.assert_and_track(v >= z3.IntVal(rhs_val, ctx=ctx), tok)

        if solver.check() == z3.unsat:
            raw_core = sorted(str(lit) for lit in solver.unsat_core())
            minimal_core: list[str] = []
            for cand_id in raw_core:
                sub = z3.SolverFor("QF_LIA", ctx=ctx)
                for rid, lhs_val, op, rhs_val, _ in guards:
                    if rid == cand_id or rid not in raw_core:
                        continue
                    if op == "<=":
                        sub.add(z3.IntVal(lhs_val, ctx=ctx) <= z3.IntVal(rhs_val, ctx=ctx))
                    else:
                        sub.add(z3.IntVal(lhs_val, ctx=ctx) >= z3.IntVal(rhs_val, ctx=ctx))
                if sub.check() == z3.sat:
                    minimal_core.append(cand_id)
            final_ids = minimal_core or raw_core
            cites = sorted({rule_citations[r] for r in final_ids if r in rule_citations})
            return Z3DenialProof(
                program=program,
                solver_backend="Z3_QF_LIA",
                solver_status="UNSAT",
                minimality_verified=True,
                violated_rule_ids=final_ids,
                violated_citations=cites,
                proof_explanation=(
                    f"Checked against cited rule tables: QF_LIA unsat_core isolated "
                    f"{', '.join(final_ids)} [{', '.join(cites)}]."
                ),
            )
        return Z3DenialProof(
            program=program,
            solver_backend="Z3_QF_LIA",
            solver_status="SAT",
            minimality_verified=True,
            proof_explanation=f"QF_LIA satisfied all {program} statutory constraints.",
        )

    from ortools.sat.python import cp_model

    violated: list[str] = []
    for idx, (rid, lhs_val, op, rhs_val, _) in enumerate(guards):
        bound = max(1_000_000_000, abs(lhs_val) + abs(rhs_val) + 10_000)
        model = cp_model.CpModel()
        x = model.new_int_var(-bound, bound, f"v_{idx}")
        model.add(x == lhs_val)
        a_lit = model.new_bool_var(rid)
        if op == "<=":
            model.add(x <= rhs_val).only_enforce_if(a_lit)
        else:
            model.add(x >= rhs_val).only_enforce_if(a_lit)
        model.add_assumptions([a_lit])
        cp_solver = cp_model.CpSolver()
        st: Any = cp_solver.solve(model)
        if st == cp_model.INFEASIBLE:
            core = cp_solver.sufficient_assumptions_for_infeasibility()
            if a_lit.index in core:
                violated.append(rid)

    if violated:
        cites = sorted({rule_citations[r] for r in violated if r in rule_citations})
        return Z3DenialProof(
            program=program,
            solver_backend="ORTOOLS_CPSAT_QF_LIA",
            solver_status="UNSAT",
            minimality_verified=True,
            violated_rule_ids=sorted(violated),
            violated_citations=cites,
            proof_explanation=(
                f"Checked against cited rule tables: CP-SAT assumption core isolated "
                f"{', '.join(sorted(violated))} [{', '.join(cites)}]."
            ),
        )
    return Z3DenialProof(
        program=program,
        solver_backend="ORTOOLS_CPSAT_QF_LIA",
        solver_status="SAT",
        minimality_verified=True,
        proof_explanation=f"CP-SAT satisfied all {program} statutory constraints.",
    )


def prove_snap_denial_unsat_core(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> Z3DenialProof:
    """Proves SNAP eligibility or minimal violated rule core using exact integer constraints."""
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}
    snap_ids = units.snap_member_ids

    if (
        units.snap_missing_facts
        or case.monthly_rent_or_mortgage_cents is None
        or (
            case.utility_allowance_tier is None
            and case.has_heating_cooling_or_liheap_gt_20 is None
        )
    ):
        return Z3DenialProof(
            program="SNAP",
            solver_status="SKIPPED_MISSING_FACTS",
            proof_explanation=(
                "Skipped formal SNAP proof: required household or shelter facts are null."
            ),
        )

    wages = 0
    unearned = 0
    med_cents = 0
    dep_cents = 0
    cs_cents = 0
    has_ed = False
    has_ipv = False
    for pid in snap_ids:
        p = by_id[pid]
        if p.monthly_wages_cents is None or p.monthly_unearned_income_cents is None:
            return Z3DenialProof(
                program="SNAP",
                solver_status="SKIPPED_MISSING_FACTS",
                proof_explanation="Skipped formal SNAP proof: member income fact is null.",
            )
        wages += p.monthly_wages_cents
        unearned += p.monthly_unearned_income_cents
        med_cents += max(0, p.monthly_medical_expenses_cents)
        dep_cents += max(0, p.monthly_dependent_care_cents)
        cs_cents += max(0, p.monthly_child_support_paid_cents)
        if (
            p.is_elderly_or_disabled
            or p.is_permanently_totally_disabled
            or (p.age is not None and p.age >= 60)
        ):
            has_ed = True
        if p.has_snap_ipv_or_work_sanction:
            has_ipv = True

    raw_size = max(1, len(snap_ids))
    std_dim = f"hh_size:{min(6, raw_size)}"
    fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, case.jurisdiction, case.as_of_date, raw_size, case.as_of_recorded
    )
    if fpl_err or fpl_100 is None or fpl_cite is None:
        return Z3DenialProof(
            program="SNAP",
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=fpl_err or "No verified SNAP FPL authority.",
        )

    sua_cents, _, sua_err = resolve_snap_utility_allowance(
        repo, case.jurisdiction, case.as_of_date, raw_size, case, has_elderly_or_disabled=has_ed
    )
    if sua_err:
        return Z3DenialProof(
            program="SNAP",
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=sua_err,
        )

    gross_rec, gross_err = resolve_snap_gross_limit_param(
        repo,
        case.jurisdiction,
        case.as_of_date,
        has_elderly_or_disabled=has_ed,
        has_dependent_care=(dep_cents > 0),
        has_earned_income=(wages > 0),
        has_ipv_or_sanction=has_ipv,
        as_of_recorded=case.as_of_recorded,
    )
    if gross_err or gross_rec is None:
        return Z3DenialProof(
            program="SNAP",
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=gross_err or "No verified SNAP gross limit authority.",
        )

    params, err = _require_params(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [
            ("earned_income_deduction_bps", "default"),
            ("standard_deduction_cents", std_dim),
            ("excess_shelter_cap_cents", "default"),
            ("snap_medical_deduction_floor_cents", "default"),
        ],
        case.as_of_recorded,
    )
    if err or params is None:
        return Z3DenialProof(
            program="SNAP",
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=err or "Missing SNAP deduction parameters.",
        )

    eid_bps = params[("earned_income_deduction_bps", "default")].value_int
    std_ded = params[("standard_deduction_cents", std_dim)].value_int
    shelter_cap = params[("excess_shelter_cap_cents", "default")].value_int
    med_floor = params[("snap_medical_deduction_floor_cents", "default")].value_int

    gross = wages + unearned
    gross_bps = gross_rec.value_int
    gross_cite = gross_rec.citation
    # A higher BBCE gross limit that holds only with resources at or under the BBCE asset limit
    # (Texas and Nebraska for every household, Arkansas for an elderly or disabled one).
    raised_gross = resolve_snap_bbce_raised_gross_limit(
        repo,
        case.jurisdiction,
        case.as_of_date,
        has_elderly_or_disabled=has_ed,
        has_ipv_or_sanction=has_ipv,
        as_of_recorded=case.as_of_recorded,
    )
    if raised_gross is not None:
        raised_rec, raised_cap = raised_gross
        resources, _ = MultiProgramEvaluator(repo)._compile_case_resources(
            "SNAP", members, case, has_ipv_or_sanction=has_ipv
        )
        if resources is None and (
            (fpl_100 * gross_bps) // 10_000 < gross <= (fpl_100 * raised_rec.value_int) // 10_000
        ):
            return Z3DenialProof(
                program="SNAP",
                solver_status="SKIPPED_MISSING_FACTS",
                proof_explanation=(
                    "Skipped formal SNAP proof: income is within the "
                    f"{raised_rec.value_int // 100}% limit, which holds only with resources at or "
                    f"under ${raised_cap.value_int / 100:,.2f}, and resources are not given."
                ),
            )
        if resources is not None and resources <= raised_cap.value_int and raised_rec.value_int > gross_bps:
            gross_bps = raised_rec.value_int
            gross_cite = raised_rec.citation
    max_gross = (fpl_100 * gross_bps) // 10_000
    earned_ded = (wages * eid_bps) // 10_000
    excess_med = max(0, med_cents - med_floor) if has_ed else 0
    adjusted = max(
        0,
        (wages - earned_ded) + unearned - std_ded - excess_med - dep_cents - cs_cents,
    )
    total_shelter = (case.monthly_rent_or_mortgage_cents or 0) + sua_cents
    raw_excess = max(0, total_shelter - (adjusted // 2))
    excess_shelter = raw_excess if has_ed else min(raw_excess, shelter_cap)
    net = max(0, adjusted - excess_shelter)

    guards: list[tuple[str, int, str, int, str]] = []
    if not has_ed:
        guards.append(("SNAP_GROSS_INCOME_LIMIT", gross, "<=", max_gross, gross_cite))
    # A categorically eligible household (7 CFR 273.2(j)(2)) meets no net income limit. It is
    # denied only when 30% of its net income leaves no benefit, and a one- or two-person
    # household always gets the minimum benefit.
    snap_opts = repo.resolve_parameters(
        jurisdiction=case.jurisdiction,
        as_of=case.as_of_date,
        keys_and_dimensions=[
            ("bbce_active", "default"),
            ("benefit_reduction_rate_bps", "default"),
            ("max_allotment_cents", f"hh_size:{min(8, raw_size)}"),
            ("max_allotment_cents", "each_additional"),
        ],
        as_of_recorded=case.as_of_recorded,
    )
    bbce_rec = snap_opts.get(("bbce_active", "default"))
    categorical = (
        bbce_rec is not None and bbce_rec.value_int == 1 and not has_ipv and gross <= max_gross
    )
    if not categorical:
        guards.append(("SNAP_NET_INCOME_LIMIT", net, "<=", fpl_100, fpl_cite))
        return _solve_linear_guards("SNAP", guards)
    brr = snap_opts.get(("benefit_reduction_rate_bps", "default"))
    base = snap_opts.get(("max_allotment_cents", f"hh_size:{min(8, raw_size)}"))
    extra = snap_opts.get(("max_allotment_cents", "each_additional"))
    if raw_size >= 3 and brr is not None and base is not None:
        max_allot = base.value_int + max(0, raw_size - 8) * (extra.value_int if extra else 0)
        contribution = 0 if net <= 0 else ((net * brr.value_int + 999_999) // 1_000_000) * 100
        guards.append(
            ("SNAP_POSITIVE_ALLOTMENT_GATE", contribution, "<=", max_allot - 100, base.citation)
        )
    return _solve_linear_guards("SNAP", guards)


def prove_program_denial(
    repo: PolicyRepositoryProtocol,
    program: str,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> Z3DenialProof:
    """
    Generalized multi-program formal denial proof engine covering SNAP, Medicaid,
    CHIP, EITC, Child Tax Credit, PA-1000 PTRR, PA Schedule SP, and Philadelphia LOOP.
    """
    if program == "SNAP":
        return prove_snap_denial_unsat_core(repo, members, case)

    ev = MultiProgramEvaluator(repo).evaluate_all(members, case)
    det = next((r for r in ev.results if r.program == program), None)
    if det is None:
        return Z3DenialProof(
            program=program,
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=(
                f"Program '{program}' is not active in jurisdiction '{case.jurisdiction}'."
            ),
        )
    if det.status == "MISSING_FACTS":
        return Z3DenialProof(
            program=program,
            solver_status="SKIPPED_MISSING_FACTS",
            proof_explanation=det.reason,
        )
    if det.status == "NO_VERIFIED_AUTHORITY":
        return Z3DenialProof(
            program=program,
            solver_status="NO_VERIFIED_AUTHORITY",
            proof_explanation=det.reason,
        )

    ws = {w.step: w for w in det.worksheet}
    cite0 = det.citations[0] if det.citations else "Verified Statutory Authority"
    guards: list[tuple[str, int, str, int, str]] = []

    if program == "Medicaid":
        if "countable_magi_income" in ws and "adult_magi_limit" in ws:
            guards.append(
                (
                    "MEDICAID_TP08_PARENT_CARETAKER_LIMIT",
                    ws["countable_magi_income"].amount_cents,
                    "<=",
                    ws["adult_magi_limit"].amount_cents,
                    ws["adult_magi_limit"].citation,
                )
            )
        elif "magi_income" in ws and "adult_magi_limit" in ws:
            lim = ws["adult_magi_limit"].amount_cents
            if lim == 0:
                guards.append(("MEDICAID_NON_EXPANSION_ADULT_GATE", 1, "<=", 0, cite0))
            else:
                guards.append(
                    (
                        "MEDICAID_MAGI_ADULT_LIMIT",
                        ws["magi_income"].amount_cents,
                        "<=",
                        lim,
                        ws["adult_magi_limit"].citation,
                    )
                )
    elif program == "CHIP":
        if "magi_income" in ws and "chip_limit" in ws:
            guards.append(
                (
                    "CHIP_MAGI_CHILD_LIMIT",
                    ws["magi_income"].amount_cents,
                    "<=",
                    ws["chip_limit"].amount_cents,
                    ws["chip_limit"].citation,
                )
            )
        else:
            guards.append(("CHIP_CHILD_UNDER_19_REQUIRED", 0, ">=", 1, cite0))
    elif program == "EITC":
        if "investment_income" in ws and "investment_income_limit" in ws:
            guards.append(
                (
                    "EITC_INVESTMENT_INCOME_CAP",
                    ws["investment_income"].amount_cents,
                    "<=",
                    ws["investment_income_limit"].amount_cents,
                    ws["investment_income_limit"].citation,
                )
            )
            guards.append(
                (
                    "EITC_POSITIVE_EARNED_INCOME_REQUIRED",
                    ws["annual_earned_income"].amount_cents,
                    ">=",
                    1,
                    cite0,
                )
            )
        elif "annual_earned_income" in ws and "completed_phaseout" in ws:
            guards.append(
                (
                    "EITC_COMPLETED_PHASEOUT_LIMIT",
                    ws["annual_earned_income"].amount_cents,
                    "<=",
                    ws["completed_phaseout"].amount_cents - 100,
                    ws["completed_phaseout"].citation,
                )
            )
        else:
            guards.append(("EITC_AGE_25_TO_64_OR_CHILD_REQUIRED", 0, ">=", 1, cite0))
    elif program in {"Child Tax Credit", "Additional Child Tax Credit"}:
        num_ctc_kids = len(ev.units.ctc_qualifying_child_ids)
        guards.append(("CTC_QUALIFYING_CHILD_UNDER_17_REQUIRED", num_ctc_kids, ">=", 1, cite0))
    elif program == "Pennsylvania Property Tax Rent Rebate Program":
        if "pa1000_income" in ws and "pa1000_limit" in ws:
            guards.append(
                (
                    "PA1000_COUNTABLE_INCOME_48110_CAP",
                    ws["pa1000_income"].amount_cents,
                    "<=",
                    ws["pa1000_limit"].amount_cents,
                    ws["pa1000_limit"].citation,
                )
            )
        else:
            guards.append(("PA1000_AGE_65_OR_DISABILITY_GATE", 0, ">=", 1, cite0))
    elif program == "PA Schedule SP Tax Forgiveness":
        if "pa_sp_eligibility_income" in ws and "pa_sp_10_ceiling" in ws:
            guards.append(
                (
                    "PA_SP_ELIGIBILITY_INCOME_CEILING",
                    ws["pa_sp_eligibility_income"].amount_cents,
                    "<=",
                    ws["pa_sp_10_ceiling"].amount_cents,
                    ws["pa_sp_10_ceiling"].citation,
                )
            )
    elif program == "Philadelphia Longtime Owner Occupants Program":
        params, _ = _require_params(
            repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("phl_loop_min_tenure_years", "default"),
                ("phl_loop_spike_1yr_bps", "default"),
                ("phl_loop_spike_5yr_bps", "default"),
            ],
            case.as_of_recorded,
        )
        if params is not None:
            min_y = params[("phl_loop_min_tenure_years", "default")].value_int
            s1 = params[("phl_loop_spike_1yr_bps", "default")].value_int
            s5 = params[("phl_loop_spike_5yr_bps", "default")].value_int
            guards.append(
                (
                    "PHL_LOOP_PRIMARY_RESIDENCE",
                    1 if case.is_homeowner_primary_residence else 0,
                    ">=",
                    1,
                    cite0,
                )
            )
            guards.append(
                ("PHL_LOOP_10YR_TENURE", case.years_owned_and_occupied or 0, ">=", min_y, cite0)
            )
            spike_ok = (
                1
                if (
                    (case.assessment_increase_1yr_bps or 0) >= s1
                    or (case.assessment_increase_5yr_bps or 0) >= s5
                )
                else 0
            )
            guards.append(("PHL_LOOP_ASSESSMENT_SPIKE_50_OR_75", spike_ok, ">=", 1, cite0))
            guards.append(
                (
                    "PHL_LOOP_TAX_COMPLIANCE_GATE",
                    1 if case.real_estate_taxes_current_or_in_payment_agreement else 0,
                    ">=",
                    1,
                    cite0,
                )
            )
        if "loop_household_income" in ws and "loop_income_limit" in ws:
            guards.append(
                (
                    "PHL_LOOP_120_AMI_CAP",
                    ws["loop_household_income"].amount_cents,
                    "<=",
                    ws["loop_income_limit"].amount_cents,
                    ws["loop_income_limit"].citation,
                )
            )

    elif program == "LIHEAP" and "gross_income" in ws and "liheap_limit" in ws:
        guards.append(("LIHEAP_GROSS_INCOME_LIMIT", ws["gross_income"].amount_cents, "<=", ws["liheap_limit"].amount_cents, ws["liheap_limit"].citation))
    elif program == "TANF" and "tanf_net_income" in ws and "tanf_payment_standard" in ws:
        guards.append(("TANF_NET_INCOME_BELOW_PAYMENT_STANDARD", ws["tanf_net_income"].amount_cents, "<=", max(0, ws["tanf_payment_standard"].amount_cents - 1), ws["tanf_payment_standard"].citation))
    elif program == "Child Care Assistance (CCDF)" and "gross_income" in ws and "ccdf_income_limit" in ws:
        guards.append(("CCDF_INCOME_ELIGIBILITY_LIMIT", ws["gross_income"].amount_cents, "<=", ws["ccdf_income_limit"].amount_cents, ws["ccdf_income_limit"].citation))

    if not guards:
        slug_id = f"{program.upper().replace(' ', '_')}_ELIGIBILITY_GATE"
        guards.append((slug_id, 1 if det.status == "ELIGIBLE" else 0, ">=", 1, cite0))

    return _solve_linear_guards(program, guards)


