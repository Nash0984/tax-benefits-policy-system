"""
Declarative QF_LIA Rule IR Compilers for Cash, Housing, Telecom & Social Insurance Programs Across All 61 Jurisdictions:
  - 61-Jurisdiction SSI + State Supplementary Payments (SSP) with Title XVI territorial boundaries
    (PR, GU, VI, AS excluded under 42 U.S.C. sec. 1382c(e); MP included under Covenant sec. 502(a)(1))
  - HUD Section 8 Housing Choice Voucher (Brooke Amendment 30% adjusted / 10% gross / $50 min rent share
    + HOTMA $525 dependent, $575 elderly/disabled deductions, $50,000 passbook imputed asset income,
    $100,000 net family asset cap, and local PHA ZIP SAFMR * 90%-110% payment standard + utility allowance)
  - FCC Lifeline Broadband/Voice Support (47 CFR sec. 54.409: 135% FPL or SNAP/Medicaid/SSI/FPHA adjunct)
  - 61-Jurisdiction Unemployment Insurance (4-quarter regular + alternate base-period monetary/distribution
    worksheets, state high-quarter divisor WBA, partial-earnings disregard, non-monetary separation reason,
    and FUTA territorial gate)
  - 61-Jurisdiction Paid Family and Medical Leave / State TDI (16 mandatory public PFML/TDI jurisdictions
    with 4-quarter regular + alternate base-period monetary floor and qualifying leave-event gate)
"""

from __future__ import annotations

from datetime import date, datetime

from policy_system.decide_eligibility.rules.asset_resources import _resolve_params_with_us
from policy_system.decide_eligibility.rules.healthcare_ir import (
    _resolve_fpl_any_jurisdiction,
)
from policy_system.decide_eligibility.rules.household_units import (
    JobSeparationReason,
    LeaveEventReason,
)
from policy_system.decide_eligibility.rules.ir_ast import (
    AndExpr,
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
    LinearComb,
    MaxExpr,
    MaxZero,
    MinExpr,
    NamedRuleGuard,
    OrExpr,
    ParamRef,
    ProgramRuleSpec,
    StepRef,
    VarRef,
    WorksheetStepSpec,
    add_expr,
    scale_expr,
    sub_expr,
)
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    resolve_scaled_smi_annual_cents,
)
from policy_system.decide_eligibility.rules.ir_ssi_income import ssi_countable_income_exprs
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def build_ssi_with_state_ssp_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    is_couple: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. secs. 1382-1382e Title XVI SSI + Optional State Supplementary Payments (SSP)
    across all 61 jurisdictions, enforcing 42 U.S.C. sec. 1382c(e) exclusion in PR, GU, VI, AS and
    Covenant sec. 502(a)(1) inclusion in MP.
    """
    unit_dim = "couple" if is_couple else "individual"
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("ssi_fbr_monthly_cents", unit_dim),
            ("ssi_resource_limit_cents", unit_dim),
            ("ssi_general_income_exclusion_cents", "default"),
            ("ssi_earned_income_exclusion_cents", "default"),
            ("ssi_jurisdiction_eligible_flag", "default"),
            ("ssi_ssp_monthly_cents", unit_dim),
        ],
        as_of_recorded,
    )
    if ("ssi_fbr_monthly_cents", unit_dim) not in res:
        raise ValueError(f"Missing SSI parameters on {as_of_date}")

    fbr_rec = res[("ssi_fbr_monthly_cents", unit_dim)]
    res_rec = res[("ssi_resource_limit_cents", unit_dim)]
    gen_rec = res[("ssi_general_income_exclusion_cents", "default")]
    earn_rec = res[("ssi_earned_income_exclusion_cents", "default")]
    jur_ok = res[("ssi_jurisdiction_eligible_flag", "default")].value_int if ("ssi_jurisdiction_eligible_flag", "default") in res else 1
    ssp_c = res[("ssi_ssp_monthly_cents", unit_dim)].value_int if ("ssi_ssp_monthly_cents", unit_dim) in res else 0
    ssp_cite = (
        res[("ssi_ssp_monthly_cents", unit_dim)].citation
        if ("ssi_ssp_monthly_cents", unit_dim) in res
        else fbr_rec.citation
    )

    param_values: dict[tuple[str, str], int] = {
        ("ssi_jurisdiction_gate", "resolved"): jur_ok,
        ("ssi_fbr_monthly_cents", unit_dim): fbr_rec.value_int,
        ("ssi_ssp_monthly_cents", unit_dim): ssp_c,
        ("ssi_combined_standard_cents", "resolved"): (fbr_rec.value_int + ssp_c) if jur_ok == 1 else 0,
        ("ssi_resource_limit_cents", unit_dim): res_rec.value_int,
        ("ssi_general_income_exclusion_cents", "default"): gen_rec.value_int,
        ("ssi_earned_income_exclusion_cents", "default"): earn_rec.value_int,
    }

    v_cat = VarRef("is_aged_blind_or_disabled", 0, 1, "1 if aged 65+, blind, or disabled under Title XVI", controllable=False)
    v_wages = VarRef("wages_cents", 0, 1_500_000, "Monthly gross earned income", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 1_500_000, "Monthly non-means-tested unearned income", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 5_000_000, "Countable Title XVI resources", controllable=True, l1_weight=1)

    p_jgate = ParamRef("ssi_jurisdiction_gate", "resolved")
    p_fbr = ParamRef("ssi_fbr_monthly_cents", unit_dim)
    p_ssp = ParamRef("ssi_ssp_monthly_cents", unit_dim)
    p_comb = ParamRef("ssi_combined_standard_cents", "resolved")
    p_rlim = ParamRef("ssi_resource_limit_cents", unit_dim)
    p_gen = ParamRef("ssi_general_income_exclusion_cents", "default")
    p_earn = ParamRef("ssi_earned_income_exclusion_cents", "default")

    countable_unearned, unused_gen, earned_after_excl, countable_earned, total_countable = (
        ssi_countable_income_exprs(v_wages, v_unearned, p_gen, p_earn)
    )
    fed_ssi = IteInt(CompareOp(">=", p_jgate, ConstInt(1)), MaxZero(sub_expr(p_fbr, StepRef("ssi_countable_income"))), ConstInt(0))
    total_ssi_ssp = IteInt(CompareOp(">=", p_jgate, ConstInt(1)), MaxZero(sub_expr(p_comb, StepRef("ssi_countable_income"))), ConstInt(0))

    steps = (
        WorksheetStepSpec("countable_unearned", "Countable Unearned Income After $20 General Exclusion", gen_rec.citation, countable_unearned),
        WorksheetStepSpec("unused_general_exclusion", "Unused Portion of $20 General Exclusion", gen_rec.citation, unused_gen),
        WorksheetStepSpec("earned_after_65_exclusion", "Earned Income After $65 + Unused General Exclusion", earn_rec.citation, earned_after_excl),
        WorksheetStepSpec("countable_earned", "Countable Earned Income After 50% Disregard", "20 CFR sec. 416.1112(c)(7)", countable_earned),
        WorksheetStepSpec("ssi_countable_income", "Total Countable SSI Monthly Income", fbr_rec.citation, total_countable),
        WorksheetStepSpec("ssi_fbr", "SSI Federal Benefit Rate", fbr_rec.citation, p_fbr),
        WorksheetStepSpec("ssi_state_ssp", "State Supplementary Payment (SSP) Standard", ssp_cite, p_ssp),
        WorksheetStepSpec("ssi_federal_component", "Monthly Federal SSI Component", fbr_rec.citation, fed_ssi),
        WorksheetStepSpec("ssi_monthly_benefit", "Combined Monthly SSI + State SSP Payment", ssp_cite, total_ssi_ssp),
    )

    guards = (
        NamedRuleGuard("SSI_TERRITORIAL_ELIGIBILITY_GATE", "42 U.S.C. sec. 1382c(e)", CompareOp(">=", p_jgate, ConstInt(1)), "Jurisdiction must be covered under Title XVI SSI (50 states, DC, and CNMI; PR/GU/VI/AS excluded)."),
        NamedRuleGuard("SSI_CATEGORICAL_AGED_BLIND_DISABLED", "42 U.S.C. sec. 1382c(a)", CompareOp(">=", v_cat, ConstInt(1)), "Applicant must be age 65+, blind, or disabled."),
        NamedRuleGuard("SSI_RESOURCE_LIMIT", res_rec.citation, CompareOp("<=", v_res, p_rlim), "Countable resources must not exceed $2,000 individual / $3,000 couple."),
        NamedRuleGuard("SSI_POSITIVE_PAYMENT_GATE", ssp_cite, CompareOp(">", StepRef("ssi_monthly_benefit"), ConstInt(0)), "Countable SSI income must be below the combined Federal Benefit Rate + State SSP standard."),
    )

    spec = ProgramRuleSpec(
        program="SSI",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_cat, v_wages, v_unearned, v_res),
        parameters=(p_jgate, p_fbr, p_ssp, p_comb, p_rlim, p_gen, p_earn),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("ssi_monthly_benefit"),
        annual_benefit_expr=scale_expr(12, StepRef("ssi_monthly_benefit")),
        citations=(fbr_rec.citation, ssp_cite, res_rec.citation, gen_rec.citation, earn_rec.citation),
    )
    return spec, param_values


def build_section8_hcv_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    num_dependents: int = 0,
    has_elderly_or_disabled: bool = False,
    is_continuing_participant: bool = False,
    payment_standard_override_cents: int | None = None,
    pha_zip_safmr_monthly_cents: int | None = None,
    pha_payment_standard_pct_of_fmr: int = 100,
    pha_utility_allowance_monthly_cents: int = 0,
    hotma_annual_imputed_asset_income_cents: int = 0,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. sec. 1437a(a) (Brooke Amendment) & 24 CFR secs. 5.609, 5.611, 5.618, 982.505 (HOTMA)
    Section 8 Housing Choice Voucher into QF_LIA across all 61 jurisdictions, supporting ZIP Small Area FMR
    scaled by PHA payment-standard percentage (90%-110% basic range or exception standard), PHA utility
    allowance, and HOTMA passbook imputed asset income above $50,000.
    """
    eff_size = max(1, hh_size)
    smi_yr, smi_cite, smi_err = resolve_scaled_smi_annual_cents(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    if smi_err or smi_yr is None or smi_cite is None:
        smi_yr, smi_cite, _ = resolve_scaled_smi_annual_cents(repo, "us", as_of_date, eff_size, as_of_recorded)
    median_yr = smi_yr or 12_342_200
    cite_smi = smi_cite or "24 CFR sec. 982.201"

    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("sec8_ttp_adjusted_bps", "default"),
            ("sec8_ttp_gross_bps", "default"),
            ("sec8_min_rent_monthly_cents", "default"),
            ("sec8_dependent_deduction_annual_cents", "default"),
            ("sec8_elderly_disabled_deduction_annual_cents", "default"),
            ("sec8_hotma_asset_limit_cents", "default"),
            ("sec8_vli_median_income_bps", "default"),
            ("sec8_low_income_median_bps", "default"),
        ],
        as_of_recorded,
    )
    adj_bps = res[("sec8_ttp_adjusted_bps", "default")].value_int if ("sec8_ttp_adjusted_bps", "default") in res else 3_000
    grs_bps = res[("sec8_ttp_gross_bps", "default")].value_int if ("sec8_ttp_gross_bps", "default") in res else 1_000
    min_rent = res[("sec8_min_rent_monthly_cents", "default")].value_int if ("sec8_min_rent_monthly_cents", "default") in res else 5_000
    dep_ded_yr = res[("sec8_dependent_deduction_annual_cents", "default")].value_int if ("sec8_dependent_deduction_annual_cents", "default") in res else 52_500
    ed_ded_yr = res[("sec8_elderly_disabled_deduction_annual_cents", "default")].value_int if ("sec8_elderly_disabled_deduction_annual_cents", "default") in res else 57_500
    asset_cap = res[("sec8_hotma_asset_limit_cents", "default")].value_int if ("sec8_hotma_asset_limit_cents", "default") in res else 10_000_000
    vli_bps = res[("sec8_vli_median_income_bps", "default")].value_int if ("sec8_vli_median_income_bps", "default") in res else 5_000
    li_bps = res[("sec8_low_income_median_bps", "default")].value_int if ("sec8_low_income_median_bps", "default") in res else 8_000

    cite = (
        res[("sec8_ttp_adjusted_bps", "default")].citation
        if ("sec8_ttp_adjusted_bps", "default") in res
        else "42 U.S.C. sec. 1437a(a) & 24 CFR sec. 5.611"
    )
    inc_lim_bps = li_bps if is_continuing_participant else vli_bps
    inc_lim_mo = ((median_yr * inc_lim_bps) // 10_000) // 12
    fixed_ded_mo = (max(0, num_dependents) * dep_ded_yr + (ed_ded_yr if has_elderly_or_disabled else 0)) // 12

    if payment_standard_override_cents is not None:
        pay_std = max(0, payment_standard_override_cents)
    elif pha_zip_safmr_monthly_cents is not None:
        eff_pct = max(50, min(150, pha_payment_standard_pct_of_fmr))
        pay_std = (max(0, pha_zip_safmr_monthly_cents) * eff_pct) // 100
    else:
        pay_std = max(95_000, (median_yr // 12) * 22 // 100)

    util_allow_mo = max(0, pha_utility_allowance_monthly_cents)
    imputed_asset_mo = max(0, hotma_annual_imputed_asset_income_cents) // 12

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly unearned income", controllable=False)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly contract rent", controllable=True, l1_weight=1)
    v_dep_care = VarRef("dependent_care_cents", 0, 400_000, "Monthly unreimbursed child care expenses", controllable=True, l1_weight=1)
    v_res = VarRef("countable_resources_cents", 0, 20_000_000, "Net family assets under HOTMA 24 CFR sec. 5.618", controllable=True, l1_weight=1)

    param_values: dict[tuple[str, str], int] = {
        ("sec8_income_limit_monthly_cents", "resolved"): inc_lim_mo,
        ("sec8_fixed_hotma_deduction_monthly_cents", "resolved"): fixed_ded_mo,
        ("sec8_payment_standard_monthly_cents", "resolved"): pay_std,
        ("sec8_pha_utility_allowance_monthly_cents", "resolved"): util_allow_mo,
        ("sec8_hotma_imputed_asset_monthly_cents", "resolved"): imputed_asset_mo,
        ("sec8_min_rent_monthly_cents", "resolved"): min_rent,
        ("sec8_hotma_asset_limit_cents", "resolved"): asset_cap,
    }
    p_ilim = ParamRef("sec8_income_limit_monthly_cents", "resolved")
    p_fded = ParamRef("sec8_fixed_hotma_deduction_monthly_cents", "resolved")
    p_pstd = ParamRef("sec8_payment_standard_monthly_cents", "resolved")
    p_uall = ParamRef("sec8_pha_utility_allowance_monthly_cents", "resolved")
    p_impa = ParamRef("sec8_hotma_imputed_asset_monthly_cents", "resolved")
    p_mrent = ParamRef("sec8_min_rent_monthly_cents", "resolved")
    p_acap = ParamRef("sec8_hotma_asset_limit_cents", "resolved")

    gross_mo = add_expr(v_wages, v_unearned, p_impa)
    adj_mo = MaxZero(LinearComb(((1, StepRef("sec8_gross_monthly_income")), (-1, p_fded), (-1, v_dep_care))))
    ttp_30 = FloorDivConst(scale_expr(adj_bps, StepRef("sec8_adjusted_monthly_income")), 10_000)
    ttp_10 = FloorDivConst(scale_expr(grs_bps, StepRef("sec8_gross_monthly_income")), 10_000)
    ttp_expr = MaxExpr(p_mrent, MaxExpr(ttp_30, ttp_10))
    gross_rent_with_util = add_expr(v_rent, p_uall)
    elig_rent = MinExpr(StepRef("sec8_gross_rent_with_utilities"), p_pstd)
    raw_hap = MaxZero(sub_expr(StepRef("sec8_capped_gross_rent"), StepRef("sec8_brooke_rent_share")))

    elig_cond = AndExpr(
        (
            CompareOp("<=", StepRef("sec8_gross_monthly_income"), p_ilim),
            CompareOp("<=", v_res, p_acap),
            CompareOp(">", StepRef("sec8_raw_hap"), ConstInt(0)),
        )
    )
    final_hap: IntExpr = IteInt(elig_cond, StepRef("sec8_raw_hap"), ConstInt(0))

    steps = (
        WorksheetStepSpec("sec8_gross_monthly_income", "Monthly Gross Family Income (Incl. HOTMA Imputed Asset Income)", cite, gross_mo),
        WorksheetStepSpec("sec8_adjusted_monthly_income", "HOTMA Adjusted Monthly Income", "24 CFR sec. 5.611", adj_mo),
        WorksheetStepSpec("sec8_brooke_rent_share", "Brooke Amendment Family Rent Share (max 30% adj, 10% gross, $50)", cite, ttp_expr),
        WorksheetStepSpec("sec8_gross_rent_with_utilities", "Gross Rent (Contract Rent Plus PHA Utility Allowance)", "24 CFR sec. 982.505(b)", gross_rent_with_util),
        WorksheetStepSpec("sec8_capped_gross_rent", "Lesser of Gross Rent and Local PHA Payment Standard", "24 CFR sec. 982.505", elig_rent),
        WorksheetStepSpec("sec8_raw_hap", "Raw Housing Assistance Payment (HAP)", "24 CFR sec. 982.505", raw_hap),
        WorksheetStepSpec("sec8_monthly_hap", "Monthly Section 8 Housing Assistance Payment", cite, final_hap),
    )
    guards = (
        NamedRuleGuard("SEC8_INCOME_ELIGIBILITY_GATE", "24 CFR sec. 982.201", CompareOp("<=", StepRef("sec8_gross_monthly_income"), p_ilim), "Gross income must not exceed the HUD Section 8 median-income admission/continuing limit."),
        NamedRuleGuard("SEC8_HOTMA_100K_ASSET_LIMIT_GATE", "24 CFR sec. 5.618", CompareOp("<=", v_res, p_acap), "Net family assets must not exceed the $100,000 HOTMA statutory cap."),
        NamedRuleGuard("SEC8_POSITIVE_SUBSIDY_GATE", "24 CFR sec. 982.505", CompareOp(">", StepRef("sec8_monthly_hap"), ConstInt(0)), "Capped gross rent must exceed the family's 30% Brooke Amendment rent share."),
    )
    spec = ProgramRuleSpec(
        program="Section 8 Housing Choice Voucher",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_rent, v_dep_care, v_res),
        parameters=(p_ilim, p_fded, p_pstd, p_uall, p_impa, p_mrent, p_acap),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("sec8_monthly_hap"),
        annual_benefit_expr=scale_expr(12, StepRef("sec8_monthly_hap")),
        citations=(cite, cite_smi, "24 CFR secs. 5.609, 5.611, 5.618 & 982.505"),
    )
    return spec, param_values


def build_lifeline_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    is_tribal_lands: bool = False,
    adjunct_snap_medicaid_ssi_or_fpha: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles 47 CFR sec. 54.409 FCC Lifeline broadband/voice discount (135% FPL or SNAP/Medicaid/SSI/FPHA adjunct)."""
    eff_size = max(1, hh_size)
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    dim = "tribal" if is_tribal_lands else "standard"
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("lifeline_fpl_limit_bps", "default"),
            ("lifeline_monthly_credit_cents", dim),
        ],
        as_of_recorded,
    )
    ll_bps = res[("lifeline_fpl_limit_bps", "default")].value_int if ("lifeline_fpl_limit_bps", "default") in res else 13_500
    cred_c = res[("lifeline_monthly_credit_cents", dim)].value_int if ("lifeline_monthly_credit_cents", dim) in res else (3_425 if is_tribal_lands else 925)
    cite = (
        res[("lifeline_fpl_limit_bps", "default")].citation
        if ("lifeline_fpl_limit_bps", "default") in res
        else "47 CFR sec. 54.409"
    )
    ll_ceil = (fpl_100 * ll_bps) // 10_000

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly unearned income", controllable=False)
    v_adj = VarRef("adjunct_qualifying_program_flag", 0, 1, "1 if enrolled in SNAP, Medicaid, SSI, or FPHA", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no Lifeline asset test)", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("lifeline_ceiling_cents", "resolved"): ll_ceil,
        ("lifeline_monthly_credit_cents", "resolved"): cred_c,
        ("lifeline_static_adjunct_flag", "resolved"): 1 if adjunct_snap_medicaid_ssi_or_fpha else 0,
    }
    p_ceil = ParamRef("lifeline_ceiling_cents", "resolved")
    p_cred = ParamRef("lifeline_monthly_credit_cents", "resolved")
    p_sadj = ParamRef("lifeline_static_adjunct_flag", "resolved")

    gross_inc = add_expr(v_wages, v_unearned)
    elig_cond = OrExpr(
        (
            CompareOp("<=", StepRef("lifeline_gross_income"), p_ceil),
            CompareOp(">=", v_adj, ConstInt(1)),
            CompareOp(">=", p_sadj, ConstInt(1)),
        )
    )
    mo_ben: IntExpr = IteInt(elig_cond, p_cred, ConstInt(0))

    steps = (
        WorksheetStepSpec("lifeline_gross_income", "Monthly Gross Household Income", cite, gross_inc),
        WorksheetStepSpec("lifeline_135_fpl_ceiling", "Lifeline 135% FPL Ceiling", cite, p_ceil),
        WorksheetStepSpec("lifeline_monthly_benefit", "Monthly FCC Lifeline Broadband Support", "47 CFR sec. 54.403", mo_ben),
    )
    guards = (
        NamedRuleGuard("LIFELINE_135_FPL_OR_ADJUNCT_GATE", cite, elig_cond, "Household must meet 135% FPL or participate in SNAP, Medicaid, SSI, or Federal Public Housing Assistance."),
    )
    spec = ProgramRuleSpec(
        program="Lifeline",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_adj, v_res),
        parameters=(p_ceil, p_cred, p_sadj),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("lifeline_monthly_benefit"),
        annual_benefit_expr=scale_expr(12, StepRef("lifeline_monthly_benefit")),
        citations=(cite, fpl_cite, "47 CFR sec. 54.403"),
    )
    return spec, param_values


def build_unemployment_insurance_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    has_involuntary_job_separation: bool = True,
    job_separation_reason: JobSeparationReason | None = None,
    use_quarterly_base_period: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles Federal-State Unemployment Insurance (26 U.S.C. sec. 3304; DOL ETA July 2026 State UI Laws)
    across all 61 jurisdictions, enforcing:
      - 26 U.S.C. sec. 3306(j) FUTA territorial non-participation in AS, GU, MP
      - Non-monetary separation-reason eligibility (lack_of_work_layoff and good_cause_quit eligible;
        voluntary_quit_without_good_cause and misconduct disqualified)
      - 4-quarter regular base period (Q1..Q4) + Alternate Base Period (Q2..Q4 + recent lag quarter),
        state high-quarter divisor WBA, state minimum base-period earnings, multi-quarter distribution
        ratio (effective_bp >= hq * ui_bp_to_hq_multiplier_bps / 10,000), and partial-earnings disregard.
    """
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("ui_futa_active_flag", "default"),
            ("ui_max_wba_cents", "default"),
            ("ui_max_weeks", "default"),
            ("ui_high_quarter_divisor", "default"),
            ("ui_min_base_period_wages_cents", "default"),
            ("ui_bp_to_hq_multiplier_bps", "default"),
            ("ui_partial_earnings_disregard_bps", "default"),
        ],
        as_of_recorded,
    )
    ui_ok = res[("ui_futa_active_flag", "default")].value_int if ("ui_futa_active_flag", "default") in res else 1
    max_wba = res[("ui_max_wba_cents", "default")].value_int if ("ui_max_wba_cents", "default") in res else 45_000
    max_wks = res[("ui_max_weeks", "default")].value_int if ("ui_max_weeks", "default") in res else 26
    hq_div = max(1, res[("ui_high_quarter_divisor", "default")].value_int if ("ui_high_quarter_divisor", "default") in res else 26)
    min_bp = res[("ui_min_base_period_wages_cents", "default")].value_int if ("ui_min_base_period_wages_cents", "default") in res else 250_000
    dist_bps = res[("ui_bp_to_hq_multiplier_bps", "default")].value_int if ("ui_bp_to_hq_multiplier_bps", "default") in res else 15_000
    dis_bps = res[("ui_partial_earnings_disregard_bps", "default")].value_int if ("ui_partial_earnings_disregard_bps", "default") in res else 3_000

    cite = (
        res[("ui_max_wba_cents", "default")].citation
        if ("ui_max_wba_cents", "default") in res
        else "26 U.S.C. sec. 3304 & DOL ETA State UI Laws"
    )
    bp_cite = (
        res[("ui_high_quarter_divisor", "default")].citation
        if ("ui_high_quarter_divisor", "default") in res
        else cite
    )

    if job_separation_reason is not None:
        sep_qualifies = job_separation_reason in {"lack_of_work_layoff", "good_cause_quit"}
    else:
        sep_qualifies = has_involuntary_job_separation

    v_curr_mo = VarRef("current_monthly_wages_cents", 0, 3_000_000, "Current monthly earnings while claiming UI", controllable=True, l1_weight=2)
    param_values: dict[tuple[str, str], int] = {
        ("ui_active_gate", "resolved"): 1 if (ui_ok == 1 and sep_qualifies) else 0,
        ("ui_max_wba_cents", "resolved"): max_wba,
        ("ui_min_base_period_wages_cents", "resolved"): min_bp,
        ("ui_max_weeks", "resolved"): max_wks,
    }
    p_act = ParamRef("ui_active_gate", "resolved")
    p_wba = ParamRef("ui_max_wba_cents", "resolved")
    p_min_bp = ParamRef("ui_min_base_period_wages_cents", "resolved")

    if use_quarterly_base_period:
        v_q1 = VarRef("base_period_q1_wages_cents", 0, 10_000_000, "Regular base period Quarter 1 covered wages", controllable=False)
        v_q2 = VarRef("base_period_q2_wages_cents", 0, 10_000_000, "Regular base period Quarter 2 covered wages", controllable=False)
        v_q3 = VarRef("base_period_q3_wages_cents", 0, 10_000_000, "Regular base period Quarter 3 covered wages", controllable=False)
        v_q4 = VarRef("base_period_q4_wages_cents", 0, 10_000_000, "Regular base period Quarter 4 covered wages", controllable=False)
        v_abp = VarRef("alternate_base_period_recent_quarter_wages_cents", 0, 10_000_000, "Most recent lag quarter covered wages for Alternate Base Period", controllable=False)

        reg_tot = add_expr(v_q1, v_q2, v_q3, v_q4)
        reg_hq = MaxExpr(MaxExpr(v_q1, v_q2), MaxExpr(v_q3, v_q4))
        reg_dist_req = FloorDivConst(scale_expr(dist_bps, StepRef("ui_regular_high_quarter")), 10_000)
        reg_ok = AndExpr(
            (
                CompareOp(">=", StepRef("ui_regular_bp_total"), p_min_bp),
                CompareOp(">=", StepRef("ui_regular_bp_total"), StepRef("ui_regular_distribution_floor")),
            )
        )

        abp_tot = add_expr(v_q2, v_q3, v_q4, v_abp)
        abp_hq = MaxExpr(MaxExpr(v_q2, v_q3), MaxExpr(v_q4, v_abp))

        eff_bp = IteInt(reg_ok, StepRef("ui_regular_bp_total"), StepRef("ui_alternate_bp_total"))
        eff_hq = IteInt(reg_ok, StepRef("ui_regular_high_quarter"), StepRef("ui_alternate_high_quarter"))
        eff_dist_req = FloorDivConst(scale_expr(dist_bps, StepRef("ui_effective_high_quarter")), 10_000)
        monetary_ok: AndExpr | CompareOp = AndExpr(
            (
                CompareOp(">=", StepRef("ui_effective_bp_total"), p_min_bp),
                CompareOp(">=", StepRef("ui_effective_bp_total"), StepRef("ui_effective_distribution_floor")),
            )
        )

        raw_wba = MinExpr(p_wba, FloorDivConst(StepRef("ui_effective_high_quarter"), hq_div))
        curr_wk = FloorDivConst(scale_expr(3, v_curr_mo), 13)
        disregard_wk = FloorDivConst(scale_expr(dis_bps, StepRef("ui_gross_wba")), 10_000)
        countable_curr_wk = MaxZero(sub_expr(StepRef("ui_current_weekly_earnings"), StepRef("ui_partial_earnings_disregard")))
        net_wba = MaxZero(sub_expr(StepRef("ui_gross_wba"), StepRef("ui_countable_weekly_earnings")))

        elig_cond = AndExpr(
            (
                CompareOp(">=", p_act, ConstInt(1)),
                monetary_ok,
                CompareOp(">", StepRef("ui_net_weekly_benefit"), ConstInt(0)),
            )
        )
        wk_ben: IntExpr = IteInt(elig_cond, StepRef("ui_net_weekly_benefit"), ConstInt(0))
        yr_ben = scale_expr(max(0, max_wks), StepRef("ui_payable_weekly_benefit"))
        mo_ben = FloorDivConst(scale_expr(13, StepRef("ui_payable_weekly_benefit")), 3)

        steps: tuple[WorksheetStepSpec, ...] = (
            WorksheetStepSpec("ui_regular_bp_total", "Regular 4-Quarter Base-Period Total Wages", bp_cite, reg_tot),
            WorksheetStepSpec("ui_regular_high_quarter", "Regular Base-Period High-Quarter Wages", bp_cite, reg_hq),
            WorksheetStepSpec("ui_regular_distribution_floor", f"Regular Multi-Quarter Distribution Floor ({dist_bps / 100:g}% HQ)", bp_cite, reg_dist_req),
            WorksheetStepSpec("ui_alternate_bp_total", "Alternate Base-Period Total Wages (Q2-Q4 + Lag Quarter)", bp_cite, abp_tot),
            WorksheetStepSpec("ui_alternate_high_quarter", "Alternate Base-Period High-Quarter Wages", bp_cite, abp_hq),
            WorksheetStepSpec("ui_effective_bp_total", "Effective Base-Period Wages (Regular or Alternate)", bp_cite, eff_bp),
            WorksheetStepSpec("ui_effective_high_quarter", "Effective High-Quarter Wages", bp_cite, eff_hq),
            WorksheetStepSpec("ui_effective_distribution_floor", f"Required Multi-Quarter Distribution Floor ({dist_bps / 100:g}% HQ)", bp_cite, eff_dist_req),
            WorksheetStepSpec("ui_gross_wba", f"Gross Weekly Benefit Amount (HQ / {hq_div}, Capped)", bp_cite, raw_wba),
            WorksheetStepSpec("ui_current_weekly_earnings", "Current Weekly Earnings", cite, curr_wk),
            WorksheetStepSpec("ui_partial_earnings_disregard", f"Partial Unemployment Earnings Disregard ({dis_bps / 100:g}% WBA)", bp_cite, disregard_wk),
            WorksheetStepSpec("ui_countable_weekly_earnings", "Countable Weekly Earnings Offset", bp_cite, countable_curr_wk),
            WorksheetStepSpec("ui_net_weekly_benefit", "Net Weekly UI Benefit After Partial Disregard", cite, net_wba),
            WorksheetStepSpec("ui_payable_weekly_benefit", "Payable Weekly UI Benefit", cite, wk_ben),
            WorksheetStepSpec("ui_monthly_equivalent", "Monthly Equivalent UI Benefit", cite, mo_ben),
            WorksheetStepSpec("ui_max_benefit_year_total", f"Maximum Benefit-Year UI Total ({max_wks} Weeks)", cite, yr_ben),
        )
        variables: tuple[VarRef, ...] = (v_q1, v_q2, v_q3, v_q4, v_abp, v_curr_mo)
    else:
        v_prior_mo = VarRef("prior_monthly_wages_cents", 0, 3_000_000, "Base-period average monthly wages", controllable=False)
        prior_qtr = scale_expr(3, v_prior_mo)
        prior_bp = scale_expr(12, v_prior_mo)
        prior_wk = FloorDivConst(scale_expr(3, v_prior_mo), 13)
        curr_wk = FloorDivConst(scale_expr(3, v_curr_mo), 13)
        raw_wba = MinExpr(p_wba, FloorDivConst(StepRef("ui_estimated_high_quarter"), hq_div))
        disregard_wk = FloorDivConst(scale_expr(dis_bps, StepRef("ui_gross_wba")), 10_000)
        countable_curr_wk = MaxZero(sub_expr(StepRef("ui_current_weekly_earnings"), StepRef("ui_partial_earnings_disregard")))
        net_wba = MaxZero(sub_expr(StepRef("ui_gross_wba"), StepRef("ui_countable_weekly_earnings")))
        monetary_ok = CompareOp(">=", StepRef("ui_estimated_bp_total"), p_min_bp)

        elig_cond = AndExpr(
            (
                CompareOp(">=", p_act, ConstInt(1)),
                monetary_ok,
                CompareOp(">", StepRef("ui_net_weekly_benefit"), ConstInt(0)),
            )
        )
        wk_ben = IteInt(elig_cond, StepRef("ui_net_weekly_benefit"), ConstInt(0))
        yr_ben = scale_expr(max(0, max_wks), StepRef("ui_payable_weekly_benefit"))
        mo_ben = FloorDivConst(scale_expr(13, StepRef("ui_payable_weekly_benefit")), 3)

        steps = (
            WorksheetStepSpec("ui_prior_weekly_wage", "Base-Period Average Weekly Wage", cite, prior_wk),
            WorksheetStepSpec("ui_estimated_high_quarter", "Base-Period High-Quarter Wages", bp_cite, prior_qtr),
            WorksheetStepSpec("ui_estimated_bp_total", "4-Quarter Base-Period Total Wages", bp_cite, prior_bp),
            WorksheetStepSpec("ui_gross_wba", f"Gross Weekly Benefit Amount (HQ / {hq_div}, Capped)", bp_cite, raw_wba),
            WorksheetStepSpec("ui_current_weekly_earnings", "Current Weekly Earnings", cite, curr_wk),
            WorksheetStepSpec("ui_partial_earnings_disregard", f"Partial Unemployment Earnings Disregard ({dis_bps / 100:g}% WBA)", bp_cite, disregard_wk),
            WorksheetStepSpec("ui_countable_weekly_earnings", "Countable Weekly Earnings Offset", bp_cite, countable_curr_wk),
            WorksheetStepSpec("ui_net_weekly_benefit", "Net Weekly UI Benefit After Partial Disregard", cite, net_wba),
            WorksheetStepSpec("ui_payable_weekly_benefit", "Payable Weekly UI Benefit", cite, wk_ben),
            WorksheetStepSpec("ui_monthly_equivalent", "Monthly Equivalent UI Benefit", cite, mo_ben),
            WorksheetStepSpec("ui_max_benefit_year_total", f"Maximum Benefit-Year UI Total ({max_wks} Weeks)", cite, yr_ben),
        )
        variables = (v_prior_mo, v_curr_mo)

    guards = (
        NamedRuleGuard("UI_FUTA_JURISDICTION_AND_SEPARATION_GATE", cite, CompareOp(">=", p_act, ConstInt(1)), "Jurisdiction must operate FUTA UI (excludes AS, GU, MP) and claimant must have qualifying non-fault separation."),
        NamedRuleGuard("UI_MONETARY_BASE_PERIOD_GATE", bp_cite, monetary_ok, "Claimant must meet state 4-quarter regular or alternate base-period wage and multi-quarter distribution thresholds."),
        NamedRuleGuard("UI_POSITIVE_PAYABLE_WBA_GATE", cite, CompareOp(">", StepRef("ui_payable_weekly_benefit"), ConstInt(0)), "Current earnings after partial disregard must not fully offset the weekly benefit amount."),
    )
    spec = ProgramRuleSpec(
        program="Unemployment Insurance",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=variables,
        parameters=(p_act, p_wba, p_min_bp),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("ui_monthly_equivalent"),
        annual_benefit_expr=StepRef("ui_max_benefit_year_total"),
        citations=tuple(sorted({cite, bp_cite, "26 U.S.C. sec. 3304"})),
    )
    return spec, param_values


def build_pfml_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    has_qualifying_care_or_medical_leave: bool = True,
    qualifying_leave_reason: LeaveEventReason | None = None,
    use_quarterly_base_period: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles State Paid Family and Medical Leave / Temporary Disability Insurance across all 61 jurisdictions
    (active in CA, CO, CT, DC, DE, HI, MA, MD, ME, MN, NJ, NY, OR, PR, RI, WA; 0 in FMLA-only states),
    honoring 4-quarter regular + alternate base-period earnings floors and qualifying leave-event reasons.
    """
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("pfml_mandatory_active_flag", "default"),
            ("pfml_replacement_rate_bps", "default"),
            ("pfml_max_weekly_benefit_cents", "default"),
            ("pfml_max_weeks", "default"),
            ("pfml_min_base_period_wages_cents", "default"),
        ],
        as_of_recorded,
    )
    act = res[("pfml_mandatory_active_flag", "default")].value_int if ("pfml_mandatory_active_flag", "default") in res else 0
    rep_bps = res[("pfml_replacement_rate_bps", "default")].value_int if ("pfml_replacement_rate_bps", "default") in res else 0
    max_wk = res[("pfml_max_weekly_benefit_cents", "default")].value_int if ("pfml_max_weekly_benefit_cents", "default") in res else 0
    wks = res[("pfml_max_weeks", "default")].value_int if ("pfml_max_weeks", "default") in res else 0
    min_bp = res[("pfml_min_base_period_wages_cents", "default")].value_int if ("pfml_min_base_period_wages_cents", "default") in res else 100_000
    cite = (
        res[("pfml_mandatory_active_flag", "default")].citation
        if ("pfml_mandatory_active_flag", "default") in res
        else "BPC & NCSL State Paid Family Leave Laws 2026"
    )
    bp_cite = (
        res[("pfml_min_base_period_wages_cents", "default")].citation
        if ("pfml_min_base_period_wages_cents", "default") in res
        else cite
    )

    if qualifying_leave_reason is not None:
        leave_ok = qualifying_leave_reason != "none"
    else:
        leave_ok = has_qualifying_care_or_medical_leave

    param_values: dict[tuple[str, str], int] = {
        ("pfml_active_gate", "resolved"): 1 if (act == 1 and leave_ok) else 0,
        ("pfml_max_weekly_cents", "resolved"): max_wk,
        ("pfml_min_base_period_wages_cents", "resolved"): min_bp,
    }
    p_act = ParamRef("pfml_active_gate", "resolved")
    p_cap = ParamRef("pfml_max_weekly_cents", "resolved")
    p_min_bp = ParamRef("pfml_min_base_period_wages_cents", "resolved")

    if use_quarterly_base_period:
        v_q1 = VarRef("base_period_q1_wages_cents", 0, 10_000_000, "Regular base period Quarter 1 covered wages", controllable=False)
        v_q2 = VarRef("base_period_q2_wages_cents", 0, 10_000_000, "Regular base period Quarter 2 covered wages", controllable=False)
        v_q3 = VarRef("base_period_q3_wages_cents", 0, 10_000_000, "Regular base period Quarter 3 covered wages", controllable=False)
        v_q4 = VarRef("base_period_q4_wages_cents", 0, 10_000_000, "Regular base period Quarter 4 covered wages", controllable=False)
        v_abp = VarRef("alternate_base_period_recent_quarter_wages_cents", 0, 10_000_000, "Lag quarter wages for Alternate Base Period", controllable=False)

        reg_tot = add_expr(v_q1, v_q2, v_q3, v_q4)
        abp_tot = add_expr(v_q2, v_q3, v_q4, v_abp)
        reg_hq = MaxExpr(MaxExpr(v_q1, v_q2), MaxExpr(v_q3, v_q4))
        abp_hq = MaxExpr(MaxExpr(v_q2, v_q3), MaxExpr(v_q4, v_abp))
        use_reg = CompareOp(">=", StepRef("pfml_regular_bp_total"), p_min_bp)
        eff_bp = IteInt(use_reg, StepRef("pfml_regular_bp_total"), StepRef("pfml_alternate_bp_total"))
        eff_hq = IteInt(use_reg, StepRef("pfml_regular_high_quarter"), StepRef("pfml_alternate_high_quarter"))
        aww = FloorDivConst(StepRef("pfml_effective_high_quarter"), 13)
        raw_wk = MinExpr(p_cap, FloorDivConst(scale_expr(rep_bps, StepRef("pfml_average_weekly_wage")), 10_000))
        monetary_ok = CompareOp(">=", StepRef("pfml_effective_bp_total"), p_min_bp)
        elig_cond = AndExpr(
            (
                CompareOp(">=", p_act, ConstInt(1)),
                monetary_ok,
                CompareOp(">", StepRef("pfml_raw_weekly_benefit"), ConstInt(0)),
            )
        )
        pay_wk: IntExpr = IteInt(elig_cond, StepRef("pfml_raw_weekly_benefit"), ConstInt(0))
        yr_tot = scale_expr(max(0, wks), StepRef("pfml_weekly_benefit"))
        mo_eq = FloorDivConst(scale_expr(13, StepRef("pfml_weekly_benefit")), 3)

        steps: tuple[WorksheetStepSpec, ...] = (
            WorksheetStepSpec("pfml_regular_bp_total", "Regular 4-Quarter Base-Period Covered Wages", bp_cite, reg_tot),
            WorksheetStepSpec("pfml_alternate_bp_total", "Alternate Base-Period Covered Wages", bp_cite, abp_tot),
            WorksheetStepSpec("pfml_regular_high_quarter", "Regular High-Quarter Covered Wages", bp_cite, reg_hq),
            WorksheetStepSpec("pfml_alternate_high_quarter", "Alternate High-Quarter Covered Wages", bp_cite, abp_hq),
            WorksheetStepSpec("pfml_effective_bp_total", "Effective Base-Period Covered Wages", bp_cite, eff_bp),
            WorksheetStepSpec("pfml_effective_high_quarter", "Effective High-Quarter Covered Wages", bp_cite, eff_hq),
            WorksheetStepSpec("pfml_average_weekly_wage", "High-Quarter Covered Average Weekly Wage (HQ / 13)", bp_cite, aww),
            WorksheetStepSpec("pfml_raw_weekly_benefit", "Statutory Wage-Replacement Weekly Benefit", cite, raw_wk),
            WorksheetStepSpec("pfml_weekly_benefit", "Payable Weekly PFML/TDI Benefit", cite, pay_wk),
            WorksheetStepSpec("pfml_monthly_equivalent", "Monthly Equivalent PFML/TDI Benefit", cite, mo_eq),
            WorksheetStepSpec("pfml_leave_episode_total", f"Maximum Leave Episode Benefit ({wks} Weeks)", cite, yr_tot),
        )
        variables: tuple[VarRef, ...] = (v_q1, v_q2, v_q3, v_q4, v_abp)
    else:
        v_prior_mo = VarRef("prior_monthly_wages_cents", 0, 3_000_000, "Covered base-period monthly wages", controllable=True, l1_weight=2)
        est_bp = scale_expr(12, v_prior_mo)
        aww = FloorDivConst(scale_expr(3, v_prior_mo), 13)
        raw_wk = MinExpr(p_cap, FloorDivConst(scale_expr(rep_bps, StepRef("pfml_average_weekly_wage")), 10_000))
        monetary_ok = CompareOp(">=", StepRef("pfml_effective_bp_total"), p_min_bp)
        elig_cond = AndExpr(
            (
                CompareOp(">=", p_act, ConstInt(1)),
                monetary_ok,
                CompareOp(">", StepRef("pfml_raw_weekly_benefit"), ConstInt(0)),
            )
        )
        pay_wk = IteInt(elig_cond, StepRef("pfml_raw_weekly_benefit"), ConstInt(0))
        yr_tot = scale_expr(max(0, wks), StepRef("pfml_weekly_benefit"))
        mo_eq = FloorDivConst(scale_expr(13, StepRef("pfml_weekly_benefit")), 3)

        steps = (
            WorksheetStepSpec("pfml_effective_bp_total", "4-Quarter Covered Base-Period Wages", bp_cite, est_bp),
            WorksheetStepSpec("pfml_average_weekly_wage", "Covered Average Weekly Wage", cite, aww),
            WorksheetStepSpec("pfml_raw_weekly_benefit", "Statutory Wage-Replacement Weekly Benefit", cite, raw_wk),
            WorksheetStepSpec("pfml_weekly_benefit", "Payable Weekly PFML/TDI Benefit", cite, pay_wk),
            WorksheetStepSpec("pfml_monthly_equivalent", "Monthly Equivalent PFML/TDI Benefit", cite, mo_eq),
            WorksheetStepSpec("pfml_leave_episode_total", f"Maximum Leave Episode Benefit ({wks} Weeks)", cite, yr_tot),
        )
        variables = (v_prior_mo,)

    guards = (
        NamedRuleGuard("PFML_MANDATORY_PUBLIC_PROGRAM_GATE", cite, CompareOp(">=", p_act, ConstInt(1)), "Jurisdiction must enact mandatory public PFML or State TDI coverage and claimant must have qualifying leave."),
        NamedRuleGuard("PFML_MONETARY_BASE_PERIOD_GATE", bp_cite, monetary_ok, "Claimant must meet state PFML/TDI 4-quarter base-period covered earnings floor."),
        NamedRuleGuard("PFML_COVERED_WAGES_GATE", cite, CompareOp(">", StepRef("pfml_weekly_benefit"), ConstInt(0)), "Claimant must qualify for a positive weekly PFML/TDI benefit."),
    )
    spec = ProgramRuleSpec(
        program="Paid Family and Medical Leave",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=variables,
        parameters=(p_act, p_cap, p_min_bp),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("pfml_monthly_equivalent"),
        annual_benefit_expr=StepRef("pfml_leave_episode_total"),
        citations=tuple(sorted({cite, bp_cite})),
    )
    return spec, param_values
