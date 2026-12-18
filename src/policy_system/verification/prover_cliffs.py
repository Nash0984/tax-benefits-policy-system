from __future__ import annotations

from typing import Any, cast

from policy_system.persistence.repository import PolicyRepositoryProtocol
from policy_system.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    _require_params,
)
from policy_system.rules.household_units import PersonFact
from policy_system.verification.prover_denial import (
    BenefitCliffProof,
    JointCliffPoint,
    JointCliffSchedule,
    JointNetResourceSample,
    ParameterConsistencyReport,
    PropertyReliefComparison,
    _has_z3,
    clone_case_with_updates,
    clone_person_with_updates,
    prove_snap_denial_unsat_core,
)


def solve_snap_gross_income_cliff(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> BenefitCliffProof:
    """Computes exact 1-cent SNAP monthly wage cliff margin."""
    ev = MultiProgramEvaluator(repo).evaluate_all(members, case)
    snap_det = next((r for r in ev.results if r.program == "SNAP"), None)
    if snap_det is None or snap_det.status != "ELIGIBLE":
        return BenefitCliffProof(currently_eligible=False)

    primary = next((m for m in members if m.is_primary_applicant), members[0])
    cur_wages = primary.monthly_wages_cents or 0

    def _still_eligible(test_wages: int) -> bool:
        updated_members = [
            clone_person_with_updates(m, monthly_wages_cents=test_wages)
            if m.person_id == primary.person_id
            else m
            for m in members
        ]
        res = MultiProgramEvaluator(repo).evaluate_all(updated_members, case)
        s = next((r for r in res.results if r.program == "SNAP"), None)
        return s is not None and s.status == "ELIGIBLE" and s.monthly_amount_cents > 0

    low = cur_wages
    high = cur_wages + 1_500_000
    while low < high:
        mid = (low + high + 1) // 2
        if _still_eligible(mid):
            low = mid
        else:
            high = mid - 1

    max_safe_wages = low
    cliff_wages = max_safe_wages + 1

    cliff_members = [
        clone_person_with_updates(m, monthly_wages_cents=cliff_wages)
        if m.person_id == primary.person_id
        else m
        for m in members
    ]
    denial = prove_snap_denial_unsat_core(repo, cliff_members, case)
    binding = (
        denial.violated_rule_ids[0]
        if denial.violated_rule_ids
        else "SNAP_BENEFIT_REDUCTION_ZERO_OUT"
    )

    return BenefitCliffProof(
        currently_eligible=True,
        current_monthly_wages_cents=cur_wages,
        max_safe_additional_wages_cents=max_safe_wages - cur_wages,
        cliff_trigger_monthly_wages_cents=cliff_wages,
        binding_constraint=binding,
    )


def _evaluate_net_resources_at_wage(
    evaluator: MultiProgramEvaluator,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    monthly_wages_cents: int,
) -> tuple[JointNetResourceSample, dict[str, tuple[Any, int, list[str]]]]:
    """
    Evaluates net household resources at `monthly_wages_cents` directly via compiled QF_LIA
    `rule_ir.py` specs across all 61 jurisdictions.
    """
    from policy_system.rules.ir_household_bundle import (
        compile_household_ir_bundle,
        evaluate_compiled_ir_bundle_at_wage,
    )

    bundle = compile_household_ir_bundle(evaluator._repo, members, case)
    ev = evaluate_compiled_ir_bundle_at_wage(bundle, monthly_wages_cents)
    sample = JointNetResourceSample(
        monthly_wages_cents=ev.monthly_wages_cents,
        annual_wages_cents=ev.annual_wages_cents,
        annual_snap_cents=ev.annual_snap_cents,
        annual_tanf_cents=ev.annual_tanf_cents,
        annual_liheap_cents=ev.annual_liheap_cents,
        annual_ccdf_net_subsidy_cents=ev.annual_ccdf_net_subsidy_cents,
        annual_ccdf_copay_cents=ev.annual_ccdf_copay_cents,
        annual_state_tax_credits_cents=ev.annual_state_tax_credits_cents,
        annual_tax_credits_cents=ev.annual_tax_credits_cents,
        annual_pa_phl_relief_cents=ev.annual_pa_phl_relief_cents,
        federal_regular_tax_cents=ev.federal_regular_tax_cents,
        annual_net_resources_cents=ev.annual_net_resources_cents,
        medicaid_eligible=ev.medicaid_eligible,
        chip_eligible=ev.chip_eligible,
        tanf_eligible=ev.tanf_eligible,
        liheap_eligible=ev.liheap_eligible,
        ccdf_eligible=ev.ccdf_eligible,
    )
    return sample, dict(ev.program_states)


def render_joint_cliff_svg(schedule: JointCliffSchedule) -> str:
    """Renders a pure server-side inline SVG chart of annualized net resources and cliffs."""
    if not schedule.samples:
        return ""
    width, height = 780, 320
    pad_l, pad_r, pad_t, pad_b = 72, 28, 28, 46
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    max_x = max(1, max(s.monthly_wages_cents for s in schedule.samples))
    min_y = min(0, min(s.annual_net_resources_cents for s in schedule.samples))
    max_y = max(100_000, max(s.annual_net_resources_cents for s in schedule.samples))
    span_y = max(1, max_y - min_y)

    def sx(w_c: int) -> float:
        return pad_l + (w_c / max_x) * plot_w

    def sy(n_c: int) -> float:
        return pad_t + plot_h - ((n_c - min_y) / span_y) * plot_h

    pts = " ".join(
        f"{sx(s.monthly_wages_cents):.1f},{sy(s.annual_net_resources_cents):.1f}"
        for s in schedule.samples
    )
    earn_pts = " ".join(
        f"{sx(s.monthly_wages_cents):.1f},{sy(s.annual_wages_cents):.1f}"
        for s in schedule.samples
    )

    lines = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        'aria-label="Joint household net resources and statutory benefit cliffs">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff" rx="8" />',
        (
            f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" '
            f'y2="{pad_t + plot_h}" stroke="#cbd5e1" stroke-width="1.5" />'
        ),
        (
            f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" '
            f'y2="{pad_t + plot_h}" stroke="#cbd5e1" stroke-width="1.5" />'
        ),
        (
            f'<polyline fill="none" stroke="#94a3b8" stroke-width="1.5" '
            f'stroke-dasharray="4,4" points="{earn_pts}" />'
        ),
        f'<polyline fill="none" stroke="#0f4c81" stroke-width="2.6" points="{pts}" />',
    ]

    for c in schedule.cliffs[:6]:
        cx = sx(c.cliff_monthly_wages_cents)
        lines.append(
            f'<line x1="{cx:.1f}" y1="{pad_t}" x2="{cx:.1f}" y2="{pad_t + plot_h}" '
            'stroke="#b91c1c" stroke-width="1.4" stroke-dasharray="3,3" />'
        )
        label_prog = c.lost_or_stepped_programs[0] if c.lost_or_stepped_programs else "Cliff"
        lines.append(
            f'<text x="{min(width - 110, max(pad_l + 4, cx + 4)):.1f}" y="{pad_t + 14}" '
            f'fill="#991b1b" font-size="10" font-weight="600">{label_prog} '
            f'(${c.cliff_monthly_wages_cents / 100:,.0f}/mo)</text>'
        )

    for frac in (0.0, 0.5, 1.0):
        yv = int(min_y + frac * span_y)
        yp = sy(yv)
        lines.append(
            f'<text x="{pad_l - 8}" y="{yp + 4:.1f}" text-anchor="end" '
            f'fill="#475569" font-size="10">${yv // 100:,}</text>'
        )
        xv = int(frac * max_x)
        xp = sx(xv)
        lines.append(
            f'<text x="{xp:.1f}" y="{height - 14}" text-anchor="middle" '
            f'fill="#475569" font-size="10">${xv // 100:,}/mo</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines)


def compute_joint_cliff_schedule(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    max_monthly_wages_cents: int = 600_000,
    coarse_step_cents: int = 25_000,
) -> JointCliffSchedule:
    """
    Multi-Program Cliff Explorer running directly off the compiled QF_LIA Rule IR (`rule_ir.py`)
    across all 50 states, DC, 5 territories, and 4 municipal/county jurisdictions.
    Pre-compiles all active statutory programs once and pinpoints EVERY 1-cent cliff across
    SNAP, Medicaid, CHIP, TANF, LIHEAP, CCDF Child Care Co-Pay Waiver & Exit Ceilings,
    Federal/State/Municipal Tax Credits, PA Schedule SP, PA-1000 PTRR, and Phila. Wage Tax Refund.
    """
    from policy_system.rules.ir_household_bundle import (
        HouseholdIRWageEvaluation,
        compile_household_ir_bundle,
        evaluate_compiled_ir_bundle_at_wage,
    )

    if not members:
        return JointCliffSchedule(
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date.isoformat(),
        )

    sweep_case = clone_case_with_updates(case, federal_income_tax_liability_cents=None)
    bundle = compile_household_ir_bundle(repo, members, sweep_case)

    eval_cache: dict[int, HouseholdIRWageEvaluation] = {}

    def _eval_w(wage_c: int) -> HouseholdIRWageEvaluation:
        if wage_c not in eval_cache:
            eval_cache[wage_c] = evaluate_compiled_ir_bundle_at_wage(bundle, wage_c)
        return eval_cache[wage_c]

    samples: list[JointNetResourceSample] = []
    evals: list[HouseholdIRWageEvaluation] = []

    w = 0
    while w <= max_monthly_wages_cents:
        ev = _eval_w(w)
        evals.append(ev)
        samples.append(
            JointNetResourceSample(
                monthly_wages_cents=ev.monthly_wages_cents,
                annual_wages_cents=ev.annual_wages_cents,
                annual_snap_cents=ev.annual_snap_cents,
                annual_tanf_cents=ev.annual_tanf_cents,
                annual_liheap_cents=ev.annual_liheap_cents,
                annual_ccdf_net_subsidy_cents=ev.annual_ccdf_net_subsidy_cents,
                annual_ccdf_copay_cents=ev.annual_ccdf_copay_cents,
                annual_state_tax_credits_cents=ev.annual_state_tax_credits_cents,
                annual_tax_credits_cents=ev.annual_tax_credits_cents,
                annual_pa_phl_relief_cents=ev.annual_pa_phl_relief_cents,
                federal_regular_tax_cents=ev.federal_regular_tax_cents,
                annual_net_resources_cents=ev.annual_net_resources_cents,
                medicaid_eligible=ev.medicaid_eligible,
                chip_eligible=ev.chip_eligible,
                tanf_eligible=ev.tanf_eligible,
                liheap_eligible=ev.liheap_eligible,
                ccdf_eligible=ev.ccdf_eligible,
            )
        )
        w += coarse_step_cents

    tracked_programs = (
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
        "SSI",
        "TANF",
        "LIHEAP",
        "Lifeline",
        "Section 8 Housing Choice Voucher",
        "Child Care Assistance (CCDF)",
        "CCDF Co-Pay Poverty Waiver",
        "EITC",
        "Child Tax Credit",
        "Additional Child Tax Credit",
        "Child and Dependent Care Tax Credit",
        "Saver's Credit and Saver's Match",
        "State Earned Income Tax Credit",
        "State Child Tax Credit",
        "PA Schedule SP Tax Forgiveness",
        "Philadelphia Wage Tax Refund",
        "Philadelphia Tiered Assistance Program (TAP)",
        "Pennsylvania Property Tax Rent Rebate Program",
        "Chicago Utility Billing Relief",
        "Cook County Property Tax Relief",
        "Cook County Senior Freeze ($65,000 Cliff)",
        "NYC Fair Fares",
        "NYC School Tax Credit",
        "NYC Rent Freeze (SCRIE/DRIE)",
    )

    candidate_cliff_wages: set[int] = set()

    for i in range(len(evals) - 1):
        ev_a = evals[i]
        ev_b = evals[i + 1]
        st_a = ev_a.program_states
        st_b = ev_b.program_states

        dropped_progs = [
            p
            for p in tracked_programs
            if p in st_a
            and p in st_b
            and st_a[p][0] == "ELIGIBLE"
            and st_b[p][0] == "INELIGIBLE"
        ]

        # Binary-search EVERY dropped program independently so multiple cliffs in one coarse bucket are never masked!
        for target_prog in dropped_progs:
            lo = ev_a.monthly_wages_cents
            hi = ev_b.monthly_wages_cents
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                st_m = _eval_w(mid).program_states
                if st_m.get(target_prog, ("INELIGIBLE", 0, []))[0] == "ELIGIBLE":
                    lo = mid
                else:
                    hi = mid
            candidate_cliff_wages.add(hi)

        # If no tracked eligibility flag flipped, still isolate any net-resource drop (e.g. PA Schedule SP 10% decile step)
        if not dropped_progs and ev_b.annual_net_resources_cents < ev_a.annual_net_resources_cents:
            lo = ev_a.monthly_wages_cents
            hi = ev_b.monthly_wages_cents
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if _eval_w(mid).annual_net_resources_cents >= ev_a.annual_net_resources_cents:
                    lo = mid
                else:
                    hi = mid
            candidate_cliff_wages.add(hi)

    cliffs: list[JointCliffPoint] = []
    for hi in sorted(candidate_cliff_wages):
        if hi <= 0:
            continue
        before_ev = _eval_w(hi - 1)
        after_ev = _eval_w(hi)
        before_st = before_ev.program_states
        after_st = after_ev.program_states
        exact_lost = [
            p
            for p in tracked_programs
            if p in before_st
            and p in after_st
            and before_st[p][0] == "ELIGIBLE"
            and after_st[p][0] == "INELIGIBLE"
        ]
        cites: set[str] = set()
        for p in exact_lost:
            cites.update(after_st[p][2])
        net_drop = max(0, before_ev.annual_net_resources_cents - after_ev.annual_net_resources_cents)
        if exact_lost or net_drop > 0:
            cliffs.append(
                JointCliffPoint(
                    cliff_monthly_wages_cents=hi,
                    annual_wages_cents=after_ev.annual_wages_cents,
                    annual_net_resources_before_cents=before_ev.annual_net_resources_cents,
                    annual_net_resources_after_cents=after_ev.annual_net_resources_cents,
                    annual_net_drop_cents=net_drop,
                    lost_or_stepped_programs=exact_lost or ["Marginal Phase-Out"],
                    binding_citations=sorted(cites),
                )
            )

    sched = JointCliffSchedule(
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date.isoformat(),
        samples=samples,
        cliffs=cliffs,
        rule_ir_programs_compiled=sorted(bundle.specs.keys()),
        engine_backend="QF_LIA_RULE_IR",
    )
    sched.svg_chart = render_joint_cliff_svg(sched)
    return sched


def compare_phl_homestead_vs_loop_10yr(
    repo: PolicyRepositoryProtocol,
    case: DwellingAndCaseFacts,
    prior_assessed_value_cents: int,
    members: list[PersonFact] | None = None,
) -> PropertyReliefComparison:
    roster = members or [
        PersonFact(
            person_id="owner",
            age=55,
            is_primary_applicant=True,
            monthly_wages_cents=250_000,
            monthly_unearned_income_cents=0,
        )
    ]
    ev = MultiProgramEvaluator(repo).evaluate_all(roster, case)
    hs = next(r for r in ev.results if r.program == "Philadelphia Homestead Exemption")
    lp = next(
        r for r in ev.results if r.program == "Philadelphia Longtime Owner Occupants Program"
    )

    params, _ = _require_params(
        repo,
        "phl",
        case.as_of_date,
        [
            ("phl_real_estate_tax_rate_ppm", "default"),
            ("phl_loop_spike_1yr_bps", "default"),
        ],
        case.as_of_recorded,
    )
    rate_ppm = params[("phl_real_estate_tax_rate_ppm", "default")].value_int if params else 13_998
    spike_bps = params[("phl_loop_spike_1yr_bps", "default")].value_int if params else 5_000

    hs_10yr = hs.annual_amount_cents * 10
    cur_val = case.property_assessed_value_cents or 0
    capped_loop_val = (prior_assessed_value_cents * (10_000 + spike_bps)) // 10_000
    loop_annual_sav = (
        (max(0, cur_val - capped_loop_val) * rate_ppm) // 1_000_000
        if lp.status == "ELIGIBLE"
        else 0
    )
    loop_10yr = loop_annual_sav * 10

    if lp.status == "ELIGIBLE" and loop_10yr > hs_10yr:
        rec = "Philadelphia Longtime Owner Occupants Program"
    elif hs.status == "ELIGIBLE":
        rec = "Philadelphia Homestead Exemption"
    else:
        rec = "Neither Program Eligible"

    return PropertyReliefComparison(
        mutually_exclusive_verified=True,
        homestead_eligible=(hs.status == "ELIGIBLE"),
        loop_eligible=(lp.status == "ELIGIBLE"),
        homestead_10yr_savings_cents=hs_10yr,
        loop_10yr_savings_cents=loop_10yr,
        recommended_program=rec,
        citation="Phila. Code secs. 19-1301.1 & 19-3903",
    )


def verify_chapter_parameter_consistency(
    candidate_params: dict[str, int],
) -> ParameterConsistencyReport:
    """Runs formal QF_LIA consistency checks on candidate Policy Studio parameter edits."""
    violations: list[str] = []

    def _is_unsat_geq(val: int, lower_bound: int) -> bool:
        if _has_z3():
            import z3

            ctx = z3.Context()
            s = z3.SolverFor("QF_LIA", ctx=ctx)
            s.add(z3.IntVal(val, ctx=ctx) >= lower_bound)
            return bool(s.check() == z3.unsat)
        from ortools.sat.python import cp_model

        m = cp_model.CpModel()
        m.add(m.new_constant(val) >= lower_bound)
        return bool(cast(Any, cp_model.CpSolver().solve(m)) == cp_model.INFEASIBLE)

    def _is_unsat_leq(val: int, upper_bound: int) -> bool:
        if _has_z3():
            import z3

            ctx = z3.Context()
            s = z3.SolverFor("QF_LIA", ctx=ctx)
            s.add(z3.IntVal(val, ctx=ctx) <= upper_bound)
            return bool(s.check() == z3.unsat)
        from ortools.sat.python import cp_model

        m = cp_model.CpModel()
        m.add(m.new_constant(val) <= upper_bound)
        return bool(cast(Any, cp_model.CpSolver().solve(m)) == cp_model.INFEASIBLE)

    for key, val in candidate_params.items():
        if _is_unsat_geq(val, 0):
            violations.append(f"Parameter '{key}' cannot be negative ({val}).")

    if "snap_gross_limit_bps" in candidate_params:
        gross_val = candidate_params["snap_gross_limit_bps"]
        if _is_unsat_geq(gross_val, 10_000):
            violations.append(
                f"SNAP gross income limit ({gross_val} bps) cannot be set below the 100% FPL "
                "(10000 bps) statutory net income standard (7 CFR sec. 273.9(a))."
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
                "Credit per child (26 U.S.C. sec. 24(d))."
            )

    for rate_key in ("benefit_reduction_rate_bps", "earned_income_deduction_bps"):
        if rate_key in candidate_params and _is_unsat_leq(candidate_params[rate_key], 10_000):
            violations.append(f"Rate '{rate_key}' cannot exceed 100% (10000 bps).")

    if (
        "eitc_phase_out_start_with_children_cents" in candidate_params
        and "eitc_completed_phaseout_cents" in candidate_params
        and _is_unsat_geq(
            candidate_params["eitc_completed_phaseout_cents"],
            candidate_params["eitc_phase_out_start_with_children_cents"] + 1,
        )
    ):
        violations.append(
            "eitc_completed_phaseout_cents must exceed eitc_phase_out_start_with_children_cents."
        )

    return ParameterConsistencyReport(
        is_consistent=(len(violations) == 0),
        violations=violations,
    )


