"""
Declarative QF_LIA Rule IR Compilers for Supplemental & Territorial Nutrition Programs Across All 61 Jurisdictions:
  - Territory Nutrition Assistance Block Grants (7 U.S.C. sec. 2028: Puerto Rico ADSEF PAN,
    American Samoa ASNAP elderly/blind/disabled grant, and Northern Mariana Islands CNMI NAP)
  - 61-Jurisdiction WIC (7 CFR sec. 246.7: 185% FPL + AK/HI schedules + mandatory SNAP/TANF/Medicaid adjunct bypass)
  - 61-Jurisdiction National School Lunch & Breakfast Program (42 U.S.C. sec. 1758(b): 9 Statewide Universal
    Free School Meals states + 130% Free / 185% Reduced-Price & SNAP/TANF Direct Certification)
  - 61-Jurisdiction Summer EBT / SUN Bucks (42 U.S.C. sec. 1762 & 7 CFR Part 292: exact participating vs
    non-participating state agency gate + $120 mainland / $189 HI / $180 territory per-child benefits)
"""

from __future__ import annotations

from datetime import date, datetime

from policy_system.decide_eligibility.rules.asset_resources import _resolve_params_with_us
from policy_system.decide_eligibility.rules.healthcare_ir import (
    _resolve_fpl_any_jurisdiction,
)
from policy_system.decide_eligibility.rules.ir_ast import (
    AndExpr,
    CeilDivConst,
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
    LinearComb,
    MaxZero,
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
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def build_territory_nap_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_elderly_or_disabled: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 7 U.S.C. sec. 2028 Territory Nutrition Assistance Program (NAP / PAN) block grants
    for Puerto Rico (ADSEF PAN), American Samoa (ASNAP), and Northern Mariana Islands (CNMI NAP)
    into pure QF_LIA (and cleanly marks mainland/SNAP jurisdictions as inactive for NAP).
    """
    eff_size = max(1, hh_size)
    sz_cap = min(6, eff_size)
    res_dim = "elderly_disabled" if has_elderly_or_disabled else "standard"

    res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [
            ("nap_active", "default"),
            ("nap_elderly_disabled_only", "default"),
            ("nap_earned_disregard_bps", "default"),
            ("nap_standard_deduction_cents", "default"),
            ("nap_resource_limit_cents", res_dim),
            ("nap_max_allotment_cents", f"hh_size:{sz_cap}"),
            ("nap_max_allotment_cents", "per_additional_person"),
            ("nap_net_income_limit_cents", f"hh_size:{sz_cap}"),
        ],
        as_of_recorded,
    )

    nap_act = res[("nap_active", "default")].value_int if ("nap_active", "default") in res else 0
    ed_only = res[("nap_elderly_disabled_only", "default")].value_int if ("nap_elderly_disabled_only", "default") in res else 0
    dis_bps = res[("nap_earned_disregard_bps", "default")].value_int if ("nap_earned_disregard_bps", "default") in res else 2_000
    std_ded = res[("nap_standard_deduction_cents", "default")].value_int if ("nap_standard_deduction_cents", "default") in res else 15_200
    rlim = res[("nap_resource_limit_cents", res_dim)].value_int if ("nap_resource_limit_cents", res_dim) in res else 300_000
    base_max = res[("nap_max_allotment_cents", f"hh_size:{sz_cap}")].value_int if ("nap_max_allotment_cents", f"hh_size:{sz_cap}") in res else 0
    add_step = res[("nap_max_allotment_cents", "per_additional_person")].value_int if ("nap_max_allotment_cents", "per_additional_person") in res else 0
    base_net = res[("nap_net_income_limit_cents", f"hh_size:{sz_cap}")].value_int if ("nap_net_income_limit_cents", f"hh_size:{sz_cap}") in res else 0

    max_allot = base_max + max(0, eff_size - 6) * add_step
    net_lim = base_net + max(0, eff_size - 6) * (add_step * 3)
    cite = (
        res[("nap_active", "default")].citation
        if ("nap_active", "default") in res
        else "7 U.S.C. sec. 2028 (Nutrition Assistance Block Grant)"
    )

    cat_ok = 1 if (nap_act == 1 and (ed_only == 0 or has_elderly_or_disabled)) else 0

    v_wages = VarRef("wages_cents", 0, 2_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_000_000, "Monthly unearned income", controllable=False)
    v_dep = VarRef("dependent_care_cents", 0, 400_000, "Monthly dependent care expenses", controllable=True, l1_weight=1)
    v_rent = VarRef("rent_cents", 0, 1_000_000, "Monthly shelter cost", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 5_000_000, "Countable liquid resources", controllable=True, l1_weight=1)

    param_values: dict[tuple[str, str], int] = {
        ("nap_categorical_gate", "resolved"): cat_ok,
        ("nap_resource_limit_cents", "resolved"): rlim,
        ("nap_standard_deduction_cents", "resolved"): std_ded,
        ("nap_net_income_limit_cents", "resolved"): net_lim,
        ("nap_max_allotment_cents", "resolved"): max_allot,
    }
    p_cat = ParamRef("nap_categorical_gate", "resolved")
    p_rlim = ParamRef("nap_resource_limit_cents", "resolved")
    p_std = ParamRef("nap_standard_deduction_cents", "resolved")
    p_nlim = ParamRef("nap_net_income_limit_cents", "resolved")
    p_max = ParamRef("nap_max_allotment_cents", "resolved")

    gross_inc = add_expr(v_wages, v_unearned)
    earn_ded = FloorDivConst(scale_expr(dis_bps, v_wages), 10_000)
    prelim_net = MaxZero(LinearComb(((1, StepRef("nap_gross_income")), (-1, StepRef("nap_earned_deduction")), (-1, p_std), (-1, v_dep))))
    excess_shelt = MaxZero(sub_expr(v_rent, FloorDivConst(StepRef("nap_prelim_net"), 2)))
    net_inc = MaxZero(sub_expr(StepRef("nap_prelim_net"), StepRef("nap_excess_shelter")))
    contrib_30 = scale_expr(100, CeilDivConst(scale_expr(30, StepRef("nap_net_income")), 10_000))
    raw_allot = MaxZero(sub_expr(p_max, StepRef("nap_30pct_contribution")))

    elig_cond = AndExpr(
        (
            CompareOp(">=", p_cat, ConstInt(1)),
            CompareOp("<=", v_res, p_rlim),
            CompareOp("<=", StepRef("nap_net_income"), p_nlim),
            CompareOp(">", StepRef("nap_raw_allotment"), ConstInt(0)),
        )
    )
    final_mo: IntExpr = IteInt(elig_cond, StepRef("nap_raw_allotment"), ConstInt(0))

    steps = (
        WorksheetStepSpec("nap_gross_income", "Monthly Gross Income", cite, gross_inc),
        WorksheetStepSpec("nap_earned_deduction", "20% Earned Income Disregard", cite, earn_ded),
        WorksheetStepSpec("nap_prelim_net", "Preliminary Net Income After Standard & Care Deductions", cite, prelim_net),
        WorksheetStepSpec("nap_excess_shelter", "Excess Shelter Deduction Above 50% Net", cite, excess_shelt),
        WorksheetStepSpec("nap_net_income", "Countable Monthly NAP/PAN Net Income", cite, net_inc),
        WorksheetStepSpec("nap_30pct_contribution", "30% Net Income Contribution (Whole Dollars)", cite, contrib_30),
        WorksheetStepSpec("nap_raw_allotment", "Raw Monthly NAP/PAN Allotment", cite, raw_allot),
        WorksheetStepSpec("nap_monthly_benefit", "Monthly Territory NAP/PAN Benefit", cite, final_mo),
    )
    guards = (
        NamedRuleGuard("NAP_JURISDICTION_AND_CATEGORY_GATE", cite, CompareOp(">=", p_cat, ConstInt(1)), "Jurisdiction must operate a NAP/PAN block grant (PR, AS elderly/disabled, MP)."),
        NamedRuleGuard("NAP_RESOURCE_LIMIT_GATE", cite, CompareOp("<=", v_res, p_rlim), "Countable household resources must not exceed the territorial NAP/PAN limit."),
        NamedRuleGuard("NAP_NET_INCOME_LIMIT_GATE", cite, CompareOp("<=", StepRef("nap_net_income"), p_nlim), "Countable net monthly income must not exceed the territorial NAP/PAN ceiling."),
        NamedRuleGuard("NAP_POSITIVE_BENEFIT_GATE", cite, CompareOp(">", StepRef("nap_monthly_benefit"), ConstInt(0)), "Calculated monthly NAP/PAN benefit must be positive."),
    )
    spec = ProgramRuleSpec(
        program="Territory Nutrition Assistance (NAP/PAN)",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_dep, v_rent, v_res),
        parameters=(p_cat, p_rlim, p_std, p_nlim, p_max),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("nap_monthly_benefit"),
        annual_benefit_expr=scale_expr(12, StepRef("nap_monthly_benefit")),
        citations=(cite, "7 U.S.C. sec. 2028"),
    )
    return spec, param_values


def build_wic_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    wic_eligible_member_count: int = 1,
    adjunct_snap_tanf_or_medicaid: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 7 CFR sec. 246.7 Special Supplemental Nutrition Program for Women, Infants, and Children (WIC)
    across all 61 jurisdictions: 185% FPL gross income test OR mandatory SNAP/TANF/Medicaid adjunct bypass
    under 7 CFR sec. 246.7(d)(2)(vi)(A), with zero asset test.
    """
    eff_size = max(1, hh_size)
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("wic_gross_fpl_bps", "default"),
            ("wic_monthly_package_per_person_cents", "default"),
        ],
        as_of_recorded,
    )
    wic_bps = res[("wic_gross_fpl_bps", "default")].value_int if ("wic_gross_fpl_bps", "default") in res else 18_500
    pkg_c = res[("wic_monthly_package_per_person_cents", "default")].value_int if ("wic_monthly_package_per_person_cents", "default") in res else 7_800
    cite = (
        res[("wic_gross_fpl_bps", "default")].citation
        if ("wic_gross_fpl_bps", "default") in res
        else "7 CFR sec. 246.7(d)"
    )

    wic_ceil = (fpl_100 * wic_bps) // 10_000
    cnt = max(0, wic_eligible_member_count)

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly unearned income", controllable=False)
    v_adj = VarRef("adjunct_snap_tanf_medicaid_flag", 0, 1, "1 if enrolled in SNAP, TANF, or Medicaid", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no WIC asset test)", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("wic_participant_count", "resolved"): cnt,
        ("wic_gross_ceiling_cents", "resolved"): wic_ceil,
        ("wic_total_monthly_package_cents", "resolved"): cnt * pkg_c,
        ("wic_static_adjunct_flag", "resolved"): 1 if adjunct_snap_tanf_or_medicaid else 0,
    }
    p_cnt = ParamRef("wic_participant_count", "resolved")
    p_ceil = ParamRef("wic_gross_ceiling_cents", "resolved")
    p_pkg = ParamRef("wic_total_monthly_package_cents", "resolved")
    p_sadj = ParamRef("wic_static_adjunct_flag", "resolved")

    gross_inc = add_expr(v_wages, v_unearned)
    inc_or_adj = OrExpr(
        (
            CompareOp("<=", StepRef("wic_gross_income"), p_ceil),
            CompareOp(">=", v_adj, ConstInt(1)),
            CompareOp(">=", p_sadj, ConstInt(1)),
        )
    )
    elig_cond = AndExpr((CompareOp(">=", p_cnt, ConstInt(1)), inc_or_adj))
    mo_ben: IntExpr = IteInt(elig_cond, p_pkg, ConstInt(0))

    steps = (
        WorksheetStepSpec("wic_gross_income", "Monthly Gross Household Income", cite, gross_inc),
        WorksheetStepSpec("wic_185_fpl_ceiling", "WIC 185% FPL Gross Income Limit", cite, p_ceil),
        WorksheetStepSpec("wic_monthly_benefit", "Monthly WIC Food Package Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("WIC_CATEGORICAL_PARTICIPANT_GATE", "7 CFR sec. 246.7(c)", CompareOp(">=", p_cnt, ConstInt(1)), "Household must include a pregnant/postpartum woman, infant, or child under age 5."),
        NamedRuleGuard("WIC_185_FPL_OR_ADJUNCT_ELIGIBILITY_GATE", "7 CFR sec. 246.7(d)(2)(vi)(A)", inc_or_adj, "Household must meet 185% FPL or qualify via mandatory SNAP, TANF, or Medicaid adjunct eligibility."),
    )
    spec = ProgramRuleSpec(
        program="WIC",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_adj, v_res),
        parameters=(p_cnt, p_ceil, p_pkg, p_sadj),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("wic_monthly_benefit"),
        annual_benefit_expr=scale_expr(12, StepRef("wic_monthly_benefit")),
        citations=(cite, fpl_cite, "7 CFR sec. 246.7(d)(2)(vi)(A)"),
    )
    return spec, param_values


def build_school_meals_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    school_age_child_count: int = 1,
    direct_certified_snap_or_tanf: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. sec. 1758(b) National School Lunch & School Breakfast Program across all 61 jurisdictions:
      - 9 Statewide Universal Free School Meals states (CA, CO, MA, ME, MI, MN, NM, NY, VT) award full Free
        School Meals ($1,224/yr per student) regardless of income.
      - Other 52 jurisdictions award Free School Meals ($1,224/yr) at <= 130% FPL or SNAP/TANF Direct
        Certification, and Reduced-Price School Meals ($1,098/yr) at 131%-185% FPL.
    """
    eff_size = max(1, hh_size)
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("nslp_free_fpl_bps", "default"),
            ("nslp_reduced_fpl_bps", "default"),
            ("nslp_annual_free_value_cents", "default"),
            ("nslp_annual_reduced_value_cents", "default"),
            ("nslp_universal_free_meals_flag", "default"),
        ],
        as_of_recorded,
    )
    free_bps = res[("nslp_free_fpl_bps", "default")].value_int if ("nslp_free_fpl_bps", "default") in res else 13_000
    red_bps = res[("nslp_reduced_fpl_bps", "default")].value_int if ("nslp_reduced_fpl_bps", "default") in res else 18_500
    free_val = res[("nslp_annual_free_value_cents", "default")].value_int if ("nslp_annual_free_value_cents", "default") in res else 122_400
    red_val = res[("nslp_annual_reduced_value_cents", "default")].value_int if ("nslp_annual_reduced_value_cents", "default") in res else 109_800
    univ = res[("nslp_universal_free_meals_flag", "default")].value_int if ("nslp_universal_free_meals_flag", "default") in res else 0

    cite = (
        res[("nslp_universal_free_meals_flag", "default")].citation
        if ("nslp_universal_free_meals_flag", "default") in res
        else "42 U.S.C. sec. 1758(b)"
    )

    free_ceil = (fpl_100 * free_bps) // 10_000
    red_ceil = (fpl_100 * red_bps) // 10_000
    kids = max(0, school_age_child_count)

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly unearned income", controllable=False)
    v_dcert = VarRef("direct_cert_snap_tanf_flag", 0, 1, "1 if directly certified via SNAP or TANF", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no NSLP asset test)", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("nslp_student_count", "resolved"): kids,
        ("nslp_universal_flag", "resolved"): univ,
        ("nslp_free_ceiling_cents", "resolved"): free_ceil,
        ("nslp_reduced_ceiling_cents", "resolved"): red_ceil,
        ("nslp_total_free_annual_cents", "resolved"): kids * free_val,
        ("nslp_total_reduced_annual_cents", "resolved"): kids * red_val,
        ("nslp_static_dcert_flag", "resolved"): 1 if direct_certified_snap_or_tanf else 0,
    }
    p_kids = ParamRef("nslp_student_count", "resolved")
    p_univ = ParamRef("nslp_universal_flag", "resolved")
    p_free_c = ParamRef("nslp_free_ceiling_cents", "resolved")
    p_red_c = ParamRef("nslp_reduced_ceiling_cents", "resolved")
    p_free_v = ParamRef("nslp_total_free_annual_cents", "resolved")
    p_red_v = ParamRef("nslp_total_reduced_annual_cents", "resolved")
    p_sdcert = ParamRef("nslp_static_dcert_flag", "resolved")

    gross_inc = add_expr(v_wages, v_unearned)
    is_free = OrExpr(
        (
            CompareOp(">=", p_univ, ConstInt(1)),
            CompareOp(">=", v_dcert, ConstInt(1)),
            CompareOp(">=", p_sdcert, ConstInt(1)),
            CompareOp("<=", StepRef("nslp_gross_income"), p_free_c),
        )
    )
    is_red_or_free = OrExpr((is_free, CompareOp("<=", StepRef("nslp_gross_income"), p_red_c)))
    yr_ben: IntExpr = IteInt(
        CompareOp(">=", p_kids, ConstInt(1)),
        IteInt(is_free, p_free_v, IteInt(CompareOp("<=", StepRef("nslp_gross_income"), p_red_c), p_red_v, ConstInt(0))),
        ConstInt(0),
    )
    mo_ben = FloorDivConst(StepRef("nslp_annual_benefit"), 12)

    steps = (
        WorksheetStepSpec("nslp_gross_income", "Monthly Gross Household Income", cite, gross_inc),
        WorksheetStepSpec("nslp_free_130_ceiling", "NSLP 130% FPL Free Meals Limit", cite, p_free_c),
        WorksheetStepSpec("nslp_reduced_185_ceiling", "NSLP 185% FPL Reduced-Price Limit", cite, p_red_c),
        WorksheetStepSpec("nslp_annual_benefit", "Annual School Meals Subsidy Value", cite, yr_ben),
        WorksheetStepSpec("nslp_monthly_benefit", "Monthly Averaged School Meals Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("NSLP_SCHOOL_AGE_CHILD_GATE", "7 CFR sec. 245.2", CompareOp(">=", p_kids, ConstInt(1)), "Household must include at least one enrolled K-12 school-age child."),
        NamedRuleGuard("NSLP_INCOME_DIRECT_CERT_OR_UNIVERSAL_GATE", cite, is_red_or_free, "Household must qualify via Statewide Universal Free School Meals, SNAP/TANF Direct Certification, or <= 185% FPL."),
    )
    spec = ProgramRuleSpec(
        program="National School Lunch Program",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_dcert, v_res),
        parameters=(p_kids, p_univ, p_free_c, p_red_c, p_free_v, p_red_v, p_sdcert),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("nslp_monthly_benefit"),
        annual_benefit_expr=StepRef("nslp_annual_benefit"),
        citations=(cite, fpl_cite, "42 U.S.C. sec. 1758(b)"),
    )
    return spec, param_values


def build_summer_ebt_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    school_age_child_count: int = 1,
    categorical_snap_tanf_or_nslp: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. sec. 1762 & 7 CFR Part 292 Summer EBT (SUN Bucks) across all 61 jurisdictions,
    strictly enforcing state agency opt-in/opt-out participation status and regional benefit schedules
    ($120 contiguous, $189 HI, $180 PR/GU/VI/AS/MP).
    """
    eff_size = max(1, hh_size)
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("sebt_participating_flag", "default"),
            ("sebt_fpl_limit_bps", "default"),
            ("sebt_summer_benefit_per_child_cents", "default"),
        ],
        as_of_recorded,
    )
    part = res[("sebt_participating_flag", "default")].value_int if ("sebt_participating_flag", "default") in res else 1
    sebt_bps = res[("sebt_fpl_limit_bps", "default")].value_int if ("sebt_fpl_limit_bps", "default") in res else 18_500
    per_kid = res[("sebt_summer_benefit_per_child_cents", "default")].value_int if ("sebt_summer_benefit_per_child_cents", "default") in res else 12_000
    cite = (
        res[("sebt_participating_flag", "default")].citation
        if ("sebt_participating_flag", "default") in res
        else "42 U.S.C. sec. 1762 & 7 CFR Part 292"
    )

    sebt_ceil = (fpl_100 * sebt_bps) // 10_000
    kids = max(0, school_age_child_count)

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly unearned income", controllable=False)
    v_cat = VarRef("streamlined_cert_snap_tanf_flag", 0, 1, "1 if streamlined certified via SNAP/TANF/Medicaid", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no Summer EBT asset test)", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("sebt_participating_gate", "resolved"): part,
        ("sebt_child_count", "resolved"): kids,
        ("sebt_ceiling_cents", "resolved"): sebt_ceil,
        ("sebt_total_summer_cents", "resolved"): kids * per_kid,
        ("sebt_static_cat_flag", "resolved"): 1 if categorical_snap_tanf_or_nslp else 0,
    }
    p_part = ParamRef("sebt_participating_gate", "resolved")
    p_kids = ParamRef("sebt_child_count", "resolved")
    p_ceil = ParamRef("sebt_ceiling_cents", "resolved")
    p_tot = ParamRef("sebt_total_summer_cents", "resolved")
    p_scat = ParamRef("sebt_static_cat_flag", "resolved")

    gross_inc = add_expr(v_wages, v_unearned)
    inc_or_cat = OrExpr(
        (
            CompareOp("<=", StepRef("sebt_gross_income"), p_ceil),
            CompareOp(">=", v_cat, ConstInt(1)),
            CompareOp(">=", p_scat, ConstInt(1)),
        )
    )
    elig_cond = AndExpr((CompareOp(">=", p_part, ConstInt(1)), CompareOp(">=", p_kids, ConstInt(1)), inc_or_cat))
    yr_ben: IntExpr = IteInt(elig_cond, p_tot, ConstInt(0))
    mo_ben = FloorDivConst(StepRef("sebt_annual_benefit"), 12)

    steps = (
        WorksheetStepSpec("sebt_gross_income", "Monthly Gross Household Income", cite, gross_inc),
        WorksheetStepSpec("sebt_185_fpl_ceiling", "Summer EBT 185% FPL Ceiling", cite, p_ceil),
        WorksheetStepSpec("sebt_annual_benefit", "Annual Summer EBT Benefit Total", cite, yr_ben),
        WorksheetStepSpec("sebt_monthly_averaged", "Monthly Averaged Summer EBT Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("SEBT_STATE_AGENCY_PARTICIPATION_GATE", cite, CompareOp(">=", p_part, ConstInt(1)), "State or territorial agency must participate in USDA Summer EBT."),
        NamedRuleGuard("SEBT_SCHOOL_AGE_CHILD_GATE", "7 CFR sec. 292.6", CompareOp(">=", p_kids, ConstInt(1)), "Household must include at least one school-age child."),
        NamedRuleGuard("SEBT_185_FPL_OR_STREAMLINED_CERT_GATE", "7 CFR sec. 292.6", inc_or_cat, "Household must meet 185% FPL or qualify via SNAP/TANF streamlined certification."),
    )
    spec = ProgramRuleSpec(
        program="Summer EBT",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_cat, v_res),
        parameters=(p_part, p_kids, p_ceil, p_tot, p_scat),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("sebt_monthly_averaged"),
        annual_benefit_expr=StepRef("sebt_annual_benefit"),
        citations=(cite, fpl_cite, "7 CFR Part 292"),
    )
    return spec, param_values
