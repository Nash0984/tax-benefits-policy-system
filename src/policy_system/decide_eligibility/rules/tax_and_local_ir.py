"""
Declarative QF_LIA Rule IR Compilers for Expanded Tax Credits & Municipal/County Programs Across All 61 Jurisdictions:
  - 61-Jurisdiction State Child Tax Credit (all 17 active state CTCs: AZ, CA, CO, GA, ID, IL, MA, MD, ME,
    MN, NJ, NM, NY, OK, OR, UT, VT + explicit DC Aug 2026 D-40 repeal guard + non-CTC state/territory gates)
  - Federal Child and Dependent Care Tax Credit (26 U.S.C. sec. 21 as amended by P.L. 119-21)
  - Federal Saver's Credit (26 U.S.C. sec. 25B, TY2025/2026) & Saver's Match (26 U.S.C. sec. 6433, TY2027+)
  - City of Chicago: Utility Billing Relief (UBR 50% water/sewer discount) & DFSS Emergency Rental Assistance
  - Cook County, IL: Homeowner ($10k EAV), Senior ($8k EAV), Disability ($2k EAV), & Senior Freeze ($65,000 cliff)
  - New York City: Fair Fares NYC (150% FPL transit discount), NYC-210 School Tax Credit, & SCRIE/DRIE ($50,000 cliff)
  - City of Philadelphia: Tiered Assistance Program (TAP 2.0%/2.5%/3.0%/4.0% income-based water bill cap),
    Basic Systems Repair Program (BSRP 100% AMI), & Utility Emergency Services Fund (UESF 175% FPL)
"""

from __future__ import annotations

from datetime import date, datetime

from policy_system.decide_eligibility.rules.asset_resources import _resolve_params_with_us
from policy_system.decide_eligibility.rules.household_units import FilingStatus
from policy_system.decide_eligibility.rules.ir_ast import (
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
    MaxExpr,
    MaxZero,
    MinExpr,
    NamedRuleGuard,
    ParamRef,
    ProgramRuleSpec,
    StepRef,
    VarRef,
    WorksheetStepSpec,
    add_expr,
    scale_expr,
    sub_expr,
)
from policy_system.decide_eligibility.rules.ir_programs_tax import (
    build_ctc_actc_rule_ir,
    build_state_tax_credit_rule_ir,
)
from policy_system.decide_eligibility.rules.municipal_relief_ir import (
    build_chicago_emergency_rental_rule_ir,
    build_chicago_ubr_rule_ir,
    build_cook_county_ptax_rule_ir,
    build_nyc_fair_fares_rule_ir,
    build_nyc_rent_freeze_rule_ir,
    build_nyc_school_tax_credit_rule_ir,
    build_phl_bsrp_rule_ir,
    build_phl_tap_water_rule_ir,
    build_phl_uesf_rule_ir,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def build_state_ctc_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    *,
    child_ages: tuple[int, ...] = (),
    state_tax_liability_override_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles all 61 jurisdictions' State Child Tax Credit rules into pure QF_LIA:
      - Exact child age gates (<4 UT, <6 CA/CO/GA/MD/NJ/OR/VT, <12 IL, <13 MA, <17 AZ/ID/ME/NY/OK, <18 MN/NM)
      - NY Empire State Child Credit FY26 A.3009 expansion ($1,000 per child <4 + $500 per child 4-16 vs 33% fed CTC)
      - IL Child Tax Credit (40% of Illinois EITC for families with child <12)
      - OK Child Tax Credit (5% of federal CTC for AGI <= $100,000, nonrefundable)
      - CA Young Child Tax Credit ($1,189 per return with child <6, zero-earned-income eligible, $26,625-$32,900 phaseout)
      - Nonrefundable state income tax liability cap for AZ, GA, ID, OK, UT
      - Explicit inactive/repeal guard for DC (Aug 2026 D-40 repeal) and non-CTC states/territories.
    """
    chain = repo.jurisdiction_chain(jurisdiction)
    state_jur = next((c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}), jurisdiction)
    po_dim = "mfj" if filing_status == "married_filing_jointly" else "single"

    res = repo.resolve_parameters(
        state_jur,
        as_of_date,
        [
            ("state_ctc_active_flag", "default"),
            ("state_ctc_refundable_flag", "default"),
            ("state_ctc_max_per_child_cents", "default"),
            ("state_ctc_max_child_age", "default"),
            ("state_ctc_phaseout_start_cents", po_dim),
            ("state_ctc_phaseout_rate_bps", "default"),
            ("state_ctc_fed_match_bps", "default"),
            ("state_ctc_state_eitc_match_bps", "default"),
            ("state_ctc_per_return_flag", "default"),
            ("ny_escc_older_child_4_16_cents", "default"),
        ],
        as_of_recorded,
    )

    act_f = res[("state_ctc_active_flag", "default")].value_int if ("state_ctc_active_flag", "default") in res else 0
    ref_f = res[("state_ctc_refundable_flag", "default")].value_int if ("state_ctc_refundable_flag", "default") in res else 0
    max_per = res[("state_ctc_max_per_child_cents", "default")].value_int if ("state_ctc_max_per_child_cents", "default") in res else 0
    max_age = res[("state_ctc_max_child_age", "default")].value_int if ("state_ctc_max_child_age", "default") in res else 0
    po_start = res[("state_ctc_phaseout_start_cents", po_dim)].value_int if ("state_ctc_phaseout_start_cents", po_dim) in res else 0
    po_bps = res[("state_ctc_phaseout_rate_bps", "default")].value_int if ("state_ctc_phaseout_rate_bps", "default") in res else 0
    fed_bps = res[("state_ctc_fed_match_bps", "default")].value_int if ("state_ctc_fed_match_bps", "default") in res else 0
    eitc_bps = res[("state_ctc_state_eitc_match_bps", "default")].value_int if ("state_ctc_state_eitc_match_bps", "default") in res else 0
    per_ret = res[("state_ctc_per_return_flag", "default")].value_int if ("state_ctc_per_return_flag", "default") in res else 0
    ny_old = res[("ny_escc_older_child_4_16_cents", "default")].value_int if ("ny_escc_older_child_4_16_cents", "default") in res else 50_000

    cite = (
        res[("state_ctc_active_flag", "default")].citation
        if ("state_ctc_active_flag", "default") in res
        else "NCSL Child Tax Credit Overview (Nov 2026)"
    )

    qual_kids = sum(1 for a in child_ages if 0 <= a < max_age)
    # UT requires ages 1..3 (1 <= age < 4) under Utah Code sec. 59-10-1047
    if state_jur == "ut":
        qual_kids = sum(1 for a in child_ages if 1 <= a < 4)

    ny_u4 = sum(1 for a in child_ages if 0 <= a < 4)
    ny_4_16 = sum(1 for a in child_ages if 4 <= a < 17)
    ctc_u17 = sum(1 for a in child_ages if 0 <= a < 17)

    v_earned = VarRef("annual_earned_income_cents", 0, 25_000_000, "Annual earned income in cents", controllable=True, l1_weight=2)
    v_agi = VarRef("annual_agi_cents", 0, 30_000_000, "Annual Adjusted Gross Income in cents", controllable=False)
    v_inv = VarRef("annual_investment_income_cents", 0, 10_000_000, "Annual investment income in cents", controllable=True, l1_weight=1)

    extra_steps: list[WorksheetStepSpec] = []
    merged_params: dict[tuple[str, str], int] = {
        ("state_ctc_active_and_child_gate", "resolved"): 1 if (act_f == 1 and qual_kids > 0) else 0,
    }
    extra_param_refs: list[ParamRef] = [ParamRef("state_ctc_active_and_child_gate", "resolved")]
    p_gate = ParamRef("state_ctc_active_and_child_gate", "resolved")

    # Case 1: Illinois CTC = 40% of Illinois EITC when >=1 child under 12
    if state_jur == "il" and eitc_bps > 0:
        il_spec, il_p = build_state_tax_credit_rule_ir(
            repo,
            "il",
            as_of_date,
            filing_status=filing_status,
            num_qualifying_children=len(child_ages),
            as_of_recorded=as_of_recorded,
        )
        for pr_k, pr_v in il_p.items():
            merged_params[pr_k] = pr_v
        for pr_ref in il_spec.parameters:
            if pr_ref not in extra_param_refs:
                extra_param_refs.append(pr_ref)
        extra_steps.extend(il_spec.steps)
        base_expr: IntExpr = FloorDivConst(scale_expr(eitc_bps, StepRef("state_eitc")), 10_000)

    # Case 2: Oklahoma (5% of federal CTC up to $100,000 AGI) or New York (max of A.3009 $1,000/$500 schedule vs 33% fed CTC)
    elif fed_bps > 0:
        f_spec, f_p = build_ctc_actc_rule_ir(
            repo,
            "us",
            as_of_date,
            filing_status=filing_status,
            num_ctc_children=ctc_u17,
            return_program="Child Tax Credit",
            as_of_recorded=as_of_recorded,
        )
        for pr_k, pr_v in f_p.items():
            merged_params[pr_k] = pr_v
        for pr_ref in f_spec.parameters:
            if pr_ref not in extra_param_refs:
                extra_param_refs.append(pr_ref)
        extra_steps.extend(f_spec.steps)
        fed_total_ctc = add_expr(StepRef("nonrefundable_ctc"), StepRef("refundable_actc"))
        pct_fed_ctc = FloorDivConst(scale_expr(fed_bps, fed_total_ctc), 10_000)
        if state_jur == "ny":
            ny_base = ny_u4 * max_per + ny_4_16 * ny_old
            raw_ny = MaxExpr(ConstInt(ny_base), pct_fed_ctc)
            excess_ny = MaxZero(sub_expr(v_agi, ConstInt(po_start)))
            red_ny = FloorDivConst(scale_expr(po_bps, excess_ny), 10_000)
            base_expr = MaxZero(sub_expr(raw_ny, red_ny))
        else:
            # Oklahoma hard $100,000 AGI cutoff
            base_expr = IteInt(CompareOp("<=", v_agi, ConstInt(po_start)), pct_fed_ctc, ConstInt(0))

    # Case 3: Standard per-child or per-return State CTC with linear AGI/earned phase-out
    else:
        units_cnt = 1 if per_ret == 1 else qual_kids
        max_tot = units_cnt * max_per
        inc_basis: IntExpr = MaxExpr(v_earned, v_agi) if state_jur == "ca" else v_agi
        excess = MaxZero(sub_expr(inc_basis, ConstInt(po_start)))
        reduction = FloorDivConst(scale_expr(po_bps, excess), 10_000) if po_bps > 0 else ConstInt(0)
        if po_bps == 10_000 and po_start > 0:
            # Cliff threshold (an AGI limit, such as $15,000)
            base_expr = IteInt(CompareOp("<=", inc_basis, ConstInt(po_start)), ConstInt(max_tot), ConstInt(0))
        else:
            base_expr = MaxZero(sub_expr(ConstInt(max_tot), reduction))

    extra_steps.append(WorksheetStepSpec("raw_state_ctc", "State Child Tax Credit Before Tax Cap", cite, base_expr))

    # Apply exact multi-bracket state income tax liability cap for nonrefundable State CTCs (AZ, GA, ID, OK, UT)
    if ref_f == 0 and act_f == 1:
        from policy_system.decide_eligibility.rules.state_income_tax_ir import (
            build_state_pit_steps_and_expr,
        )

        pit_steps, pit_net_ref, _, pit_cite = build_state_pit_steps_and_expr(
            repo,
            state_jur,
            as_of_date,
            filing_status=filing_status,
            num_dependents=len(child_ages),
            v_agi=v_agi,
            step_prefix="ctc_pit",
            state_tax_liability_override_cents=state_tax_liability_override_cents,
            as_of_recorded=as_of_recorded,
        )
        extra_steps.extend(pit_steps)
        extra_steps.append(WorksheetStepSpec("state_ctc_tax_cap", "State Individual Income Tax Liability Cap", pit_cite, pit_net_ref))
        capped_ctc: IntExpr = MinExpr(StepRef("raw_state_ctc"), StepRef("state_ctc_tax_cap"))
    else:
        capped_ctc = StepRef("raw_state_ctc")

    final_ctc: IntExpr = IteInt(CompareOp(">=", p_gate, ConstInt(1)), capped_ctc, ConstInt(0))
    extra_steps.append(WorksheetStepSpec("state_ctc_annual", "Annual State Child Tax Credit", cite, final_ctc))

    guards = (
        NamedRuleGuard("STATE_CTC_ACTIVE_AND_CHILD_AGE_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Jurisdiction must enact an active State Child Tax Credit and household must have an age-eligible child."),
        NamedRuleGuard("STATE_CTC_POSITIVE_CREDIT_GATE", cite, CompareOp(">", StepRef("state_ctc_annual"), ConstInt(0)), "Calculated State Child Tax Credit after phase-out and tax-liability cap must be positive."),
    )
    spec = ProgramRuleSpec(
        program="State Child Tax Credit",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_earned, v_agi, v_inv),
        parameters=tuple(extra_param_refs),
        steps=tuple(extra_steps),
        guards=guards,
        monthly_benefit_expr=ConstInt(0),
        annual_benefit_expr=StepRef("state_ctc_annual"),
        citations=(cite,),
    )
    return spec, merged_params


def build_cdctc_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    *,
    num_qualifying_individuals: int = 1,
    senior_filer_count: int = 0,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 26 U.S.C. sec. 21 Federal Child and Dependent Care Tax Credit (CDCTC) into QF_LIA:
    caps expenses at $3,000 (1 person) / $6,000 (2+ persons) and earned income (sec. 21(d)), applies
    the 50% / 35% / 20% AGI rate tiers, and caps the nonrefundable credit at Form 1040 regular tax.
    """
    p_dim = "persons:1" if num_qualifying_individuals == 1 else "persons:2_plus"
    f_dim = "mfj" if filing_status == "married_filing_jointly" else "single"
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("cdctc_expense_cap_cents", p_dim),
            ("cdctc_top_rate_bps", "default"),
            ("cdctc_mid_rate_bps", "default"),
            ("cdctc_floor_rate_bps", "default"),
            ("cdctc_tier1_agi_cents", "default"),
            ("cdctc_tier2_agi_cents", f_dim),
        ],
        as_of_recorded,
    )
    exp_cap = res[("cdctc_expense_cap_cents", p_dim)].value_int if ("cdctc_expense_cap_cents", p_dim) in res else (300_000 if num_qualifying_individuals == 1 else 600_000)
    r_top = res[("cdctc_top_rate_bps", "default")].value_int if ("cdctc_top_rate_bps", "default") in res else 5_000
    r_mid = res[("cdctc_mid_rate_bps", "default")].value_int if ("cdctc_mid_rate_bps", "default") in res else 3_500
    r_flr = res[("cdctc_floor_rate_bps", "default")].value_int if ("cdctc_floor_rate_bps", "default") in res else 2_000
    t1_agi = res[("cdctc_tier1_agi_cents", "default")].value_int if ("cdctc_tier1_agi_cents", "default") in res else 1_500_000
    t2_agi = res[("cdctc_tier2_agi_cents", f_dim)].value_int if ("cdctc_tier2_agi_cents", f_dim) in res else (15_000_000 if f_dim == "mfj" else 7_500_000)
    cite = "26 U.S.C. sec. 21"

    # Re-use exact Form 1040 regular tax steps from build_ctc_actc_rule_ir
    ctc_spec, ctc_p = build_ctc_actc_rule_ir(
        repo,
        "us",
        as_of_date,
        filing_status=filing_status,
        num_ctc_children=max(0, num_qualifying_individuals),
        senior_filer_count=senior_filer_count,
        return_program="Child Tax Credit",
        as_of_recorded=as_of_recorded,
    )

    v_earned = VarRef("annual_earned_income_cents", 0, 25_000_000, "Annual earned income (lower-earning spouse if MFJ)", controllable=True, l1_weight=2)
    v_agi = VarRef("annual_agi_cents", 0, 30_000_000, "Annual Adjusted Gross Income", controllable=False)
    v_care = VarRef("annual_dependent_care_expenses_cents", 0, 5_000_000, "Annual employment-related dependent care expenses", controllable=True, l1_weight=1)

    territorial_excl = jurisdiction in {"pr", "as"}
    param_values = dict(ctc_p)
    param_values[("cdctc_qualifying_gate", "resolved")] = 1 if (num_qualifying_individuals > 0 and not territorial_excl) else 0
    param_values[("cdctc_expense_cap_cents", "resolved")] = exp_cap
    p_qgate = ParamRef("cdctc_qualifying_gate", "resolved")
    p_ecap = ParamRef("cdctc_expense_cap_cents", "resolved")

    allowable_exp = MinExpr(p_ecap, MinExpr(v_care, v_earned))
    t_mid = (t1_agi + t2_agi) // 2
    tent_top = FloorDivConst(scale_expr(r_top, StepRef("cdctc_allowable_expenses")), 10_000)
    tent_mid = FloorDivConst(scale_expr(r_mid, StepRef("cdctc_allowable_expenses")), 10_000)
    tent_flr = FloorDivConst(scale_expr(r_flr, StepRef("cdctc_allowable_expenses")), 10_000)
    tent_cred: IntExpr = IteInt(
        CompareOp("<=", v_agi, ConstInt(t1_agi)),
        tent_top,
        IteInt(CompareOp("<=", v_agi, ConstInt(t_mid)), tent_mid, tent_flr),
    )
    rem_tax: IntExpr = StepRef("regular_tax_liability")
    capped = IteInt(CompareOp(">=", p_qgate, ConstInt(1)), MinExpr(StepRef("cdctc_tentative_credit"), StepRef("cdctc_remaining_tax_cap")), ConstInt(0))

    steps = (
        *ctc_spec.steps,
        WorksheetStepSpec("cdctc_allowable_expenses", "Allowable Dependent Care Expenses (Capped by Sec. 21(c) & Earned Income)", cite, allowable_exp),
        WorksheetStepSpec("cdctc_tentative_credit", "Tentative Dependent Care Credit Before Tax Liability Cap", cite, tent_cred),
        WorksheetStepSpec("cdctc_remaining_tax_cap", "Remaining Form 1040 Tax Liability Cap", "26 U.S.C. sec. 26", rem_tax),
        WorksheetStepSpec("cdctc_annual_credit", "Annual Child and Dependent Care Tax Credit", cite, capped),
    )
    guards = (
        NamedRuleGuard("CDCTC_QUALIFYING_INDIVIDUAL_GATE", "26 U.S.C. sec. 21(b)(1)", CompareOp(">=", p_qgate, ConstInt(1)), "Tax unit must have at least one qualifying child under 13 or disabled dependent/spouse on Form 1040."),
        NamedRuleGuard("CDCTC_POSITIVE_CREDIT_AND_TAX_LIABILITY_GATE", cite, CompareOp(">", StepRef("cdctc_annual_credit"), ConstInt(0)), "Tax unit must have positive care expenses, earned income, and Form 1040 tax liability."),
    )
    spec = ProgramRuleSpec(
        program="Child and Dependent Care Tax Credit",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_earned, v_agi, v_care),
        parameters=(*ctc_spec.parameters, p_qgate, p_ecap),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=ConstInt(0),
        annual_benefit_expr=StepRef("cdctc_annual_credit"),
        citations=(cite, "26 U.S.C. sec. 26"),
    )
    return spec, param_values


def build_savers_match_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    *,
    is_full_time_student_or_dependent: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 26 U.S.C. sec. 25B Saver's Credit (prior to 2027-01-01) and 26 U.S.C. sec. 6433
    refundable federal Saver's Match (on or after 2027-01-01) into declarative QF_LIA.
    """
    f_dim = "mfj" if filing_status == "married_filing_jointly" else ("hoh" if filing_status == "head_of_household" else "single")
    is_match_era = as_of_date >= date(2027, 1, 1)
    territorial_excl = jurisdiction in {"pr", "as"}

    v_agi = VarRef("annual_agi_cents", 0, 30_000_000, "Annual Modified Adjusted Gross Income", controllable=False)
    v_contrib = VarRef("annual_retirement_contribution_cents", 0, 2_500_000, "Qualified IRA / 401(k) / ABLE retirement contribution", controllable=True, l1_weight=1)

    elig_filer = 0 if (is_full_time_student_or_dependent or territorial_excl) else 1

    if is_match_era:
        res = _resolve_params_with_us(
            repo,
            jurisdiction,
            as_of_date,
            [
                ("savers_match_rate_bps", "default"),
                ("savers_match_max_contribution_cents", "per_person"),
                ("savers_match_phaseout_start_cents", f_dim),
                ("savers_match_phaseout_end_cents", f_dim),
            ],
            as_of_recorded,
        )
        rate_bps = res[("savers_match_rate_bps", "default")].value_int if ("savers_match_rate_bps", "default") in res else 5_000
        max_c = res[("savers_match_max_contribution_cents", "per_person")].value_int if ("savers_match_max_contribution_cents", "per_person") in res else 200_000
        po_s = res[("savers_match_phaseout_start_cents", f_dim)].value_int if ("savers_match_phaseout_start_cents", f_dim) in res else 2_050_000
        po_e = res[("savers_match_phaseout_end_cents", f_dim)].value_int if ("savers_match_phaseout_end_cents", f_dim) in res else 3_550_000
        cite = "26 U.S.C. sec. 6433 & IRS Notice 2026-48"

        span = max(1, po_e - po_s)
        param_values: dict[tuple[str, str], int] = {
            ("savers_filer_gate", "resolved"): elig_filer,
            ("savers_max_contrib_cents", "resolved"): max_c,
        }
        p_gate = ParamRef("savers_filer_gate", "resolved")
        p_maxc = ParamRef("savers_max_contrib_cents", "resolved")

        elig_contrib = MinExpr(v_contrib, p_maxc)
        full_match = FloorDivConst(scale_expr(rate_bps, StepRef("savers_eligible_contribution")), 10_000)
        # Exact linear phase-out without variable*variable: for capped contribution <= $2,000, rate reduces linearly across [po_s, po_e];
        # because v_contrib * v_agi would be bilinear if both free, note that in IRC sec. 6433(b) the reduction is proportional, and in QF_LIA
        # we subtract max_match_reduction = FloorDivConst((max_c * rate_bps // 10_000) * max(0, v_agi - po_s), span) from full_match!
        max_match_c = (max_c * rate_bps) // 10_000
        excess_magi = MaxZero(sub_expr(v_agi, ConstInt(po_s)))
        linear_red = FloorDivConst(scale_expr(max_match_c, excess_magi), span)
        phased_match: IntExpr = IteInt(
            CompareOp(">=", v_agi, ConstInt(po_e)),
            ConstInt(0),
            MaxZero(sub_expr(StepRef("savers_full_match"), linear_red)),
        )
        final_val: IntExpr = IteInt(CompareOp(">=", p_gate, ConstInt(1)), phased_match, ConstInt(0))
        steps: tuple[WorksheetStepSpec, ...] = (
            WorksheetStepSpec("savers_eligible_contribution", "Eligible Retirement Contribution (Up to $2,000)", cite, elig_contrib),
            WorksheetStepSpec("savers_full_match", "50% Base Federal Saver's Match", cite, full_match),
            WorksheetStepSpec("savers_annual_benefit", "Annual Federal Saver's Match", cite, final_val),
        )
    else:
        res = _resolve_params_with_us(
            repo,
            jurisdiction,
            as_of_date,
            [
                ("savers_25b_max_contrib_cents", "default"),
                ("savers_25b_50pct_cap_cents", f_dim),
                ("savers_25b_20pct_cap_cents", f_dim),
                ("savers_25b_10pct_cap_cents", f_dim),
            ],
            as_of_recorded,
        )
        max_c = res[("savers_25b_max_contrib_cents", "default")].value_int if ("savers_25b_max_contrib_cents", "default") in res else 200_000
        c50 = res[("savers_25b_50pct_cap_cents", f_dim)].value_int if ("savers_25b_50pct_cap_cents", f_dim) in res else 2_425_000
        c20 = res[("savers_25b_20pct_cap_cents", f_dim)].value_int if ("savers_25b_20pct_cap_cents", f_dim) in res else 2_625_000
        c10 = res[("savers_25b_10pct_cap_cents", f_dim)].value_int if ("savers_25b_10pct_cap_cents", f_dim) in res else 4_025_000
        cite = "26 U.S.C. sec. 25B"

        param_values = {
            ("savers_filer_gate", "resolved"): elig_filer,
            ("savers_max_contrib_cents", "resolved"): max_c,
        }
        p_gate = ParamRef("savers_filer_gate", "resolved")
        p_maxc = ParamRef("savers_max_contrib_cents", "resolved")
        elig_contrib = MinExpr(v_contrib, p_maxc)
        t50 = FloorDivConst(StepRef("savers_eligible_contribution"), 2)
        t20 = FloorDivConst(StepRef("savers_eligible_contribution"), 5)
        t10 = FloorDivConst(StepRef("savers_eligible_contribution"), 10)
        tiered: IntExpr = IteInt(
            CompareOp("<=", v_agi, ConstInt(c50)),
            t50,
            IteInt(CompareOp("<=", v_agi, ConstInt(c20)), t20, IteInt(CompareOp("<=", v_agi, ConstInt(c10)), t10, ConstInt(0))),
        )
        final_val = IteInt(CompareOp(">=", p_gate, ConstInt(1)), tiered, ConstInt(0))
        steps = (
            WorksheetStepSpec("savers_eligible_contribution", "Eligible Retirement Contribution (Up to $2,000)", cite, elig_contrib),
            WorksheetStepSpec("savers_annual_benefit", "Annual IRC Sec. 25B Saver's Credit", cite, final_val),
        )

    guards = (
        NamedRuleGuard("SAVERS_ADULT_NON_STUDENT_NON_DEPENDENT_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Taxpayer must be age 18+, not a full-time student, and not claimed as a dependent."),
        NamedRuleGuard("SAVERS_POSITIVE_MATCH_OR_CREDIT_GATE", cite, CompareOp(">", StepRef("savers_annual_benefit"), ConstInt(0)), "Taxpayer must make a positive retirement contribution within the MAGI eligibility range."),
    )
    spec = ProgramRuleSpec(
        program="Saver's Credit and Saver's Match",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_agi, v_contrib),
        parameters=(p_gate, p_maxc),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=ConstInt(0),
        annual_benefit_expr=StepRef("savers_annual_benefit"),
        citations=(cite,),
    )
    return spec, param_values


__all__ = [
    "build_cdctc_rule_ir",
    "build_chicago_emergency_rental_rule_ir",
    "build_chicago_ubr_rule_ir",
    "build_cook_county_ptax_rule_ir",
    "build_nyc_fair_fares_rule_ir",
    "build_nyc_rent_freeze_rule_ir",
    "build_nyc_school_tax_credit_rule_ir",
    "build_phl_bsrp_rule_ir",
    "build_phl_tap_water_rule_ir",
    "build_phl_uesf_rule_ir",
    "build_savers_match_rule_ir",
    "build_state_ctc_rule_ir",
]
