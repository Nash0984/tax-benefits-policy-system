from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from policy_system.decide_eligibility.rules.evaluator import (
    _require_params,
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.decide_eligibility.rules.evaluator_params import resolve_chip_child_limit
from policy_system.decide_eligibility.rules.ir_ast import (
    AndExpr,
    CeilDivConst,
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
    NotExpr,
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
from policy_system.decide_eligibility.rules.ir_programs_core_benefits import (
    build_snap_rule_ir,
    build_ssi_rule_ir,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def smi_size_scale_pct(hh_size: int) -> int:
    """
    45 CFR sec. 96.85 official household-size percentage of 4-person State Median Income:
    52%, 68%, 84%, 100%, 116%, 132% for sizes 1..6, and +3 percentage points per person above 6.
    """
    eff = max(1, hh_size)
    table = {1: 52, 2: 68, 3: 84, 4: 100, 5: 116, 6: 132}
    if eff in table:
        return table[eff]
    return 132 + 3 * (eff - 6)


def resolve_scaled_smi_annual_cents(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    as_of_recorded: datetime | None = None,
) -> tuple[int | None, str | None, str | None]:
    """Resolves 100% annual State Median Income scaled to `hh_size` under 45 CFR sec. 96.85."""
    res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [("smi_100_annual_cents", "hh_size:4")],
        as_of_recorded,
    )
    rec = res.get(("smi_100_annual_cents", "hh_size:4"))
    if rec is None:
        return None, None, f"Missing smi_100_annual_cents (hh_size:4) for {jurisdiction}"
    pct = smi_size_scale_pct(hh_size)
    scaled = (rec.value_int * pct) // 100
    return scaled, rec.citation, None


def build_chip_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    child_magi_unit_size: int,
    *,
    has_child_under_19: bool = True,
    child_ages: tuple[int, ...] = (),
    county_fips: str | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles Title XXI Children's Health Insurance Program (CHIP, 42 CFR sec. 457.310) into QF_LIA.

    Where the CHIP limit depends on age (New Mexico: 300% to age 5, 240% from age 6), the
    household's highest limit among its children applies, since one child within it is enough.
    """
    eff_size = max(1, child_magi_unit_size)
    fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, jurisdiction, as_of_date, eff_size, as_of_recorded
    )
    if (fpl_err or fpl_100 is None or fpl_cite is None) and jurisdiction != "us":
        fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
            repo, "us", as_of_date, eff_size, as_of_recorded
        )
    if fpl_err or fpl_100 is None or fpl_cite is None:
        raise ValueError(fpl_err or f"Missing CHIP FPL authority for {jurisdiction}")

    params, err = _require_params(
        repo,
        jurisdiction,
        as_of_date,
        [("chip_child_magi_limit_bps", "default")],
        as_of_recorded,
    )
    if (err or params is None) and jurisdiction != "us":
        params, err = _require_params(
            repo,
            "us",
            as_of_date,
            [("chip_child_magi_limit_bps", "default")],
            as_of_recorded,
        )
    if err or params is None:
        raise ValueError(err or f"Missing chip_child_magi_limit_bps for {jurisdiction}")

    lim_rec = params[("chip_child_magi_limit_bps", "default")]
    by_age = [
        rec
        for age in child_ages
        if (
            rec := resolve_chip_child_limit(
                repo, jurisdiction, as_of_date, age, as_of_recorded, county_fips=county_fips
            )
        )
        is not None
    ]
    if by_age:
        lim_rec = max(by_age, key=lambda rec: rec.value_int)
    ceiling = (fpl_100 * lim_rec.value_int) // 10_000
    cite = lim_rec.citation

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly taxable unearned income", controllable=False)
    v_pretax = VarRef("pretax_deductions_cents", 0, 200_000, "Monthly pre-tax MAGI deductions", controllable=True, l1_weight=1)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly rent (non-MAGI fact)", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no CHIP MAGI asset test)", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("chip_ceiling_cents", "resolved"): ceiling,
        ("has_child_under_19", "resolved"): 1 if has_child_under_19 else 0,
    }
    p_ceil = ParamRef("chip_ceiling_cents", "resolved")
    p_kid = ParamRef("has_child_under_19", "resolved")
    magi_expr = MaxZero(LinearComb(((1, v_wages), (1, v_unearned), (-1, v_pretax))))

    steps = (
        WorksheetStepSpec("magi_income", f"Countable Child Monthly MAGI (Unit Size {eff_size})", cite, magi_expr),
        WorksheetStepSpec("chip_limit", "Children's CHIP MAGI Ceiling", cite, p_ceil),
    )
    guards = (
        NamedRuleGuard("CHIP_CHILD_UNDER_19_GATE", "42 CFR sec. 457.310", CompareOp(">=", p_kid, ConstInt(1)), "Household must include a child under age 19."),
        NamedRuleGuard("CHIP_MAGI_INCOME_LIMIT", cite, CompareOp("<=", StepRef("magi_income"), StepRef("chip_limit")), "Countable monthly MAGI must not exceed CHIP ceiling."),
    )
    spec = ProgramRuleSpec(
        program="CHIP",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_pretax, v_rent, v_res),
        parameters=(p_ceil, p_kid),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=ConstInt(0),
        annual_benefit_expr=ConstInt(0),
        citations=(cite, fpl_cite),
    )
    return spec, param_values


def build_tanf_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_dependent_child: bool = True,
    tanf_county_group: Literal["group1", "group2", "group3", "group4"] = "group2",
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles Title IV-A TANF cash assistance across all 50 states, DC, GU, PR, VI (+ AS/MP statutory
    non-operation boundaries and PA 4-group county schedule) into declarative QF_LIA.
    """
    eff_size = max(1, hh_size)
    sz_cap = min(6, eff_size)
    chain = repo.jurisdiction_chain(jurisdiction)
    pa_dim = f"{tanf_county_group}:hh_size:{sz_cap}"

    res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [
            ("tanf_program_active", "default"),
            ("pa_tanf_fsa_monthly_cents", pa_dim),
            ("pa_tanf_fsa_monthly_cents", "per_additional_person"),
            ("tanf_max_grant_cents", f"hh_size:{sz_cap}"),
            ("tanf_max_grant_cents", "hh_size:1"),
            ("tanf_max_grant_cents", "per_additional_person"),
            ("tanf_earned_disregard_flat_cents", "default"),
            ("tanf_earned_income_disregard_bps", "default"),
            ("tanf_asset_limit_eliminated", "default"),
            ("tanf_resource_limit_cents", "default"),
        ],
        as_of_recorded,
    )
    active_rec = res.get(("tanf_program_active", "default"))
    prog_active = active_rec.value_int if active_rec is not None else (1 if ("pa_tanf_fsa_monthly_cents", pa_dim) in res else 0)

    if "pa" in chain and ("pa_tanf_fsa_monthly_cents", pa_dim) in res:
        g_rec = res[("pa_tanf_fsa_monthly_cents", pa_dim)]
        step_rec = res.get(("pa_tanf_fsa_monthly_cents", "per_additional_person"))
        max_grant = g_rec.value_int + max(0, eff_size - 6) * (step_rec.value_int if step_rec else 8_300)
        grant_cite = g_rec.citation
    elif ("tanf_max_grant_cents", f"hh_size:{sz_cap}") in res:
        g_rec = res[("tanf_max_grant_cents", f"hh_size:{sz_cap}")]
        step_rec = res.get(("tanf_max_grant_cents", "per_additional_person"))
        max_grant = g_rec.value_int + max(0, eff_size - 6) * (step_rec.value_int if step_rec else 0)
        grant_cite = g_rec.citation
    elif active_rec is not None and prog_active == 0:
        max_grant = 0
        grant_cite = active_rec.citation
    else:
        raise ValueError(f"No verified TANF grant schedule for '{jurisdiction}' on {as_of_date}")

    flat_rec = res.get(("tanf_earned_disregard_flat_cents", "default"))
    bps_rec = res.get(("tanf_earned_income_disregard_bps", "default"))
    elim_rec = res.get(("tanf_asset_limit_eliminated", "default"))
    rlim_rec = res.get(("tanf_resource_limit_cents", "default"))

    dis_flat = flat_rec.value_int if flat_rec is not None else 0
    dis_bps = bps_rec.value_int if bps_rec is not None else 0
    asset_elim = elim_rec.value_int if elim_rec is not None else 0
    res_lim = rlim_rec.value_int if rlim_rec is not None else 200_000
    dis_cite = bps_rec.citation if bps_rec is not None else grant_cite
    res_cite = rlim_rec.citation if rlim_rec is not None else grant_cite

    v_wages = VarRef("wages_cents", 0, 2_000_000, "Monthly TANF assistance-unit earned income", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_000_000, "Monthly TANF assistance-unit unearned income", controllable=False)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly rent (irrelevant to flat payment-standard TANF deficit)", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Countable liquid resources", controllable=True, l1_weight=1)

    param_values: dict[tuple[str, str], int] = {
        ("tanf_program_active", "resolved"): prog_active,
        ("tanf_has_dependent_child", "resolved"): 1 if has_dependent_child else 0,
        ("tanf_max_grant_cents", "resolved"): max_grant,
        ("tanf_disregard_flat_cents", "resolved"): dis_flat,
        ("tanf_asset_eliminated", "resolved"): asset_elim,
        ("tanf_resource_limit_cents", "resolved"): res_lim,
    }

    p_act = ParamRef("tanf_program_active", "resolved")
    p_kid = ParamRef("tanf_has_dependent_child", "resolved")
    p_max = ParamRef("tanf_max_grant_cents", "resolved")
    p_flat = ParamRef("tanf_disregard_flat_cents", "resolved")
    p_elim = ParamRef("tanf_asset_eliminated", "resolved")
    p_rlim = ParamRef("tanf_resource_limit_cents", "resolved")

    gross_expr = add_expr(v_wages, v_unearned)
    after_flat_expr = MaxZero(sub_expr(v_wages, p_flat))
    pct_dis_expr = FloorDivConst(scale_expr(dis_bps, StepRef("earned_after_flat_disregard")), 10_000)
    total_dis_expr = sub_expr(v_wages, MaxZero(sub_expr(StepRef("earned_after_flat_disregard"), StepRef("pct_earned_disregard"))))
    countable_earned_expr = MaxZero(sub_expr(StepRef("earned_after_flat_disregard"), StepRef("pct_earned_disregard")))
    net_inc_expr = add_expr(StepRef("countable_earned_income"), v_unearned)
    elig_cond = AndExpr(
        (
            CompareOp("==", p_act, ConstInt(1)),
            CompareOp(">=", p_kid, ConstInt(1)),
            OrExpr((CompareOp("==", p_elim, ConstInt(1)), CompareOp("<=", v_res, p_rlim))),
        )
    )
    grant_expr: IntExpr = IteInt(
        elig_cond,
        MaxZero(sub_expr(p_max, StepRef("tanf_net_income"))),
        ConstInt(0),
    )

    steps = (
        WorksheetStepSpec("gross_income", "Assistance Unit Gross Monthly Income", grant_cite, gross_expr),
        WorksheetStepSpec("earned_after_flat_disregard", "Earned Income After Flat Disregard", dis_cite, after_flat_expr),
        WorksheetStepSpec("pct_earned_disregard", f"Percentage Earned Income Disregard ({dis_bps / 100:g}%)", dis_cite, pct_dis_expr),
        WorksheetStepSpec("total_earned_disregard", "Total Earned Income Disregarded", dis_cite, total_dis_expr),
        WorksheetStepSpec("countable_earned_income", "Countable Net Earned Income", dis_cite, countable_earned_expr),
        WorksheetStepSpec("tanf_net_income", "Total Countable TANF Net Monthly Income", dis_cite, net_inc_expr),
        WorksheetStepSpec("tanf_payment_standard", "Jurisdiction TANF Maximum Monthly Grant Standard", grant_cite, p_max),
        WorksheetStepSpec("tanf_monthly_grant", "Monthly TANF Cash Assistance Grant", grant_cite, grant_expr),
    )
    guards = (
        NamedRuleGuard("TANF_PROGRAM_ACTIVE", grant_cite, CompareOp("==", p_act, ConstInt(1)), "Jurisdiction must operate a Title IV-A TANF program."),
        NamedRuleGuard("TANF_DEPENDENT_CHILD_GATE", "42 U.S.C. sec. 608(a)(1)", CompareOp(">=", p_kid, ConstInt(1)), "Assistance unit must include an eligible minor dependent child (or qualifying pregnancy)."),
        NamedRuleGuard(
            "TANF_RESOURCE_LIMIT",
            res_cite,
            OrExpr((CompareOp("==", p_elim, ConstInt(1)), CompareOp("<=", v_res, p_rlim))),
            "Countable liquid assets must not exceed the jurisdiction TANF resource limit unless eliminated.",
        ),
        NamedRuleGuard("TANF_POSITIVE_GRANT_GATE", grant_cite, CompareOp(">", StepRef("tanf_monthly_grant"), ConstInt(0)), "Countable net income must leave a positive TANF monthly grant."),
    )
    spec = ProgramRuleSpec(
        program="TANF",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_rent, v_res),
        parameters=(p_act, p_kid, p_max, p_flat, p_elim, p_rlim),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("tanf_monthly_grant"),
        annual_benefit_expr=scale_expr(12, StepRef("tanf_monthly_grant")),
        citations=tuple(sorted({grant_cite, dis_cite, res_cite})),
    )
    return spec, param_values


def build_liheap_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. sec. 8624(b)(2)(B) & 45 CFR sec. 96.85 LIHEAP income eligibility
    (% State Median Income vs % Federal Poverty Guidelines, including AK, HI, and Attachment 3
    territorial adjusted FPG) and regular seasonal fuel benefit across all 61 jurisdictions.
    """
    eff_size = max(1, hh_size)
    res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [
            ("liheap_uses_smi_flag", "default"),
            ("liheap_smi_limit_bps", "default"),
            ("liheap_income_limit_bps", "default"),
            ("liheap_annual_benefit_cents", "default"),
            ("liheap_territorial_fpg_100_annual_cents", "hh_size:1"),
            ("liheap_territorial_fpg_100_annual_cents", "per_additional_person"),
        ],
        as_of_recorded,
    )
    if ("liheap_income_limit_bps", "default") not in res:
        raise ValueError(f"Missing liheap_income_limit_bps for '{jurisdiction}' on {as_of_date}")

    fpg_rec = res[("liheap_income_limit_bps", "default")]
    fpg_bps = fpg_rec.value_int
    uses_smi = res[("liheap_uses_smi_flag", "default")].value_int if ("liheap_uses_smi_flag", "default") in res else 0
    smi_bps = res[("liheap_smi_limit_bps", "default")].value_int if ("liheap_smi_limit_bps", "default") in res else 0
    ben_rec = res.get(("liheap_annual_benefit_cents", "default"))
    annual_ben = ben_rec.value_int if ben_rec is not None else 50_000

    # Resolve 100% monthly FPG (using Attachment 3 adjusted territorial FPG for PR/GU/AS/MP/VI when seeded)
    if (
        ("liheap_territorial_fpg_100_annual_cents", "hh_size:1") in res
        and ("liheap_territorial_fpg_100_annual_cents", "per_additional_person") in res
    ):
        t_b1 = res[("liheap_territorial_fpg_100_annual_cents", "hh_size:1")]
        t_step = res[("liheap_territorial_fpg_100_annual_cents", "per_additional_person")]
        fpl_100_mo = (t_b1.value_int + (eff_size - 1) * t_step.value_int) // 12
        fpl_cite = t_b1.citation
    else:
        fpl_100_opt, fpl_cite_opt, fpl_err = resolve_scaled_fpl_monthly_cents(
            repo, jurisdiction, as_of_date, eff_size, as_of_recorded
        )
        if fpl_err or fpl_100_opt is None or fpl_cite_opt is None:
            raise ValueError(fpl_err or f"Missing LIHEAP FPL for {jurisdiction}")
        fpl_100_mo = fpl_100_opt
        fpl_cite = fpl_cite_opt

    smi_yr, smi_cite, _ = resolve_scaled_smi_annual_cents(
        repo, jurisdiction, as_of_date, eff_size, as_of_recorded
    )
    smi_60_mo = ((smi_yr * 6_000) // 10_000) // 12 if smi_yr is not None else 0
    fpg_150_mo = (fpl_100_mo * 15_000) // 10_000
    fpg_110_mo = (fpl_100_mo * 11_000) // 10_000
    fed_statutory_max_mo = max(fpg_150_mo, smi_60_mo)

    cite = fpg_rec.citation
    if uses_smi == 1 and smi_yr is not None and smi_bps > 0:
        state_smi_mo = ((smi_yr * smi_bps) // 10_000) // 12
        if smi_bps >= 6_000:
            # 42 U.S.C. sec. 8624(b)(2)(B): 60% SMI states use max(60% SMI, 150% FPG) for large households
            ceiling_mo = max(state_smi_mo, fpg_150_mo)
        else:
            # e.g. Minnesota 50% SMI, floored at 110% FPG statutory minimum floor
            ceiling_mo = max(state_smi_mo, fpg_110_mo)
        if smi_cite:
            cite = smi_cite
    else:
        raw_fpg_mo = (fpl_100_mo * fpg_bps) // 10_000
        # States electing >150% FPG (e.g. IA/MD/SD 200% FPG, OH 175% FPG) cannot exceed federal max(150% FPG, 60% SMI)
        ceiling_mo = min(raw_fpg_mo, fed_statutory_max_mo) if fpg_bps > 15_000 and smi_60_mo > 0 else raw_fpg_mo

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly household gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly household unearned income", controllable=False)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly rent (not used in LIHEAP gross income cutoff)", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Countable assets", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("liheap_ceiling_monthly_cents", "resolved"): ceiling_mo,
        ("liheap_annual_benefit_cents", "resolved"): annual_ben,
    }
    p_ceil = ParamRef("liheap_ceiling_monthly_cents", "resolved")
    p_ben = ParamRef("liheap_annual_benefit_cents", "resolved")

    gross_expr = add_expr(v_wages, v_unearned)
    elig_cond = CompareOp("<=", StepRef("gross_income"), StepRef("liheap_limit"))
    annual_grant_expr: IntExpr = IteInt(elig_cond, p_ben, ConstInt(0))
    monthly_grant_expr: IntExpr = FloorDivConst(StepRef("liheap_annual_benefit"), 12)

    cites_list = [fpg_rec.citation, fpl_cite]
    if smi_cite and uses_smi == 1:
        cites_list.append(smi_cite)
    if ben_rec is not None:
        cites_list.append(ben_rec.citation)

    steps = (
        WorksheetStepSpec("gross_income", "Countable Gross Monthly Income", fpg_rec.citation, gross_expr),
        WorksheetStepSpec("liheap_limit", "LIHEAP Monthly Income Ceiling", cite, p_ceil),
        WorksheetStepSpec("liheap_annual_benefit", "Estimated Annual Regular LIHEAP Fuel Benefit", ben_rec.citation if ben_rec else cite, annual_grant_expr),
    )
    guards = (
        NamedRuleGuard("LIHEAP_GROSS_INCOME_LIMIT", cite, elig_cond, "Countable gross monthly income must not exceed the jurisdiction LIHEAP ceiling."),
    )
    spec = ProgramRuleSpec(
        program="LIHEAP",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_rent, v_res),
        parameters=(p_ceil, p_ben),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=monthly_grant_expr,
        annual_benefit_expr=StepRef("liheap_annual_benefit"),
        citations=tuple(sorted(set(cites_list))),
    )
    return spec, param_values


def build_ccdf_copay_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    num_children_in_care: int = 1,
    is_continuing_eligibility: bool = False,
    has_qualifying_work_or_training: bool = True,
    monthly_child_care_cost_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    With ``monthly_child_care_cost_cents`` the subsidy pays the family's own child care cost, up to
    the provider payment rate for each child; without it, the subsidy is the provider rate itself.

    Compiles 42 U.S.C. sec. 9858c & 45 CFR secs. 98.20, 98.45(l)(3)-(4) Child Care and Development Fund
    (CCDF) initial entry vs continuing/85%-SMI graduated-phaseout eligibility, poverty co-pay waivers,
    <=7% sliding-scale family co-payment, and net monthly provider subsidy across all 61 jurisdictions.
    """
    eff_size = max(1, hh_size)
    res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [
            ("ccdf_initial_limit_3p_monthly_cents", "default"),
            ("ccdf_per_person_step_monthly_cents", "default"),
            ("ccdf_continuing_exit_3p_monthly_cents", "default"),
            ("ccdf_copay_waiver_fpl_bps", "default"),
            ("ccdf_copay_rate_bps", "default"),
            ("ccdf_max_copay_income_bps", "default"),
            ("ccdf_max_monthly_subsidy_cents", "toddler_center"),
            ("ccdf_asset_limit_cents", "default"),
        ],
        as_of_recorded,
    )
    if ("ccdf_initial_limit_3p_monthly_cents", "default") not in res:
        raise ValueError(f"Missing CCDF schedule for '{jurisdiction}' on {as_of_date}")

    init3_rec = res[("ccdf_initial_limit_3p_monthly_cents", "default")]
    step_rec = res[("ccdf_per_person_step_monthly_cents", "default")]
    cont3_rec = res[("ccdf_continuing_exit_3p_monthly_cents", "default")]
    waiv_rec = res[("ccdf_copay_waiver_fpl_bps", "default")]
    rate_rec = res[("ccdf_copay_rate_bps", "default")]
    sub_rec = res[("ccdf_max_monthly_subsidy_cents", "toddler_center")]
    cap_bps_rec = res.get(("ccdf_max_copay_income_bps", "default"))
    asset_rec = res.get(("ccdf_asset_limit_cents", "default"))

    # The federal 7% cap on family co-payments ran until July 13, 2026, when 91 FR 25796 rescinded it.
    # With no cap row the co-payment is the schedule's, capped only at the family's income.
    max_copay_bps = cap_bps_rec.value_int if cap_bps_rec is not None else 10_000
    cap_label = (
        "45 CFR sec. 98.45(l)(3) 7% Maximum Co-Pay Cap"
        if cap_bps_rec is not None
        else "No federal co-payment cap (rescinded July 13, 2026, 91 FR 25796)"
    )
    cap_cite = cap_bps_rec.citation if cap_bps_rec is not None else "91 FR 25796 (May 12, 2026)"
    eff_copay_bps = min(max_copay_bps, rate_rec.value_int)
    asset_limit = asset_rec.value_int if asset_rec is not None else 100_000_000

    entry_limit = max(50_000, init3_rec.value_int + (eff_size - 3) * step_rec.value_int)
    exit_limit = max(entry_limit, cont3_rec.value_int + (eff_size - 3) * step_rec.value_int)
    active_limit = exit_limit if is_continuing_eligibility else entry_limit
    limit_cite = cont3_rec.citation if is_continuing_eligibility else init3_rec.citation

    fpl_100, _, _ = resolve_scaled_fpl_monthly_cents(
        repo, jurisdiction, as_of_date, eff_size, as_of_recorded
    )
    waiver_floor = ((fpl_100 or 0) * waiv_rec.value_int) // 10_000
    kids_care = max(0, num_children_in_care)
    gross_provider_cap = kids_care * sub_rec.value_int
    if monthly_child_care_cost_cents is not None:
        gross_provider_cap = min(gross_provider_cap, max(0, monthly_child_care_cost_cents))

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly family earned income", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly family unearned income", controllable=False)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly rent (not deducted in CCDF gross income)", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 150_000_000, "Family assets ($1,000,000 statutory cap)", controllable=True, l1_weight=1)

    param_values: dict[tuple[str, str], int] = {
        ("ccdf_has_eligible_child", "resolved"): 1 if kids_care > 0 else 0,
        ("ccdf_qualifying_activity", "resolved"): 1 if has_qualifying_work_or_training else 0,
        ("ccdf_income_limit_cents", "resolved"): active_limit,
        ("ccdf_waiver_floor_cents", "resolved"): waiver_floor,
        ("ccdf_gross_provider_cap_cents", "resolved"): gross_provider_cap,
        ("ccdf_asset_limit_cents", "resolved"): asset_limit,
    }

    p_kid = ParamRef("ccdf_has_eligible_child", "resolved")
    p_act = ParamRef("ccdf_qualifying_activity", "resolved")
    p_lim = ParamRef("ccdf_income_limit_cents", "resolved")
    p_waiv = ParamRef("ccdf_waiver_floor_cents", "resolved")
    p_prov = ParamRef("ccdf_gross_provider_cap_cents", "resolved")
    p_alim = ParamRef("ccdf_asset_limit_cents", "resolved")

    gross_expr = add_expr(v_wages, v_unearned)
    seven_pct_cap_expr = FloorDivConst(scale_expr(max_copay_bps, StepRef("gross_income")), 10_000)
    sched_copay_expr = MinExpr(
        FloorDivConst(scale_expr(eff_copay_bps, StepRef("gross_income")), 10_000),
        StepRef("federal_7pct_copay_cap"),
    )
    elig_cond = AndExpr(
        (
            CompareOp(">=", p_kid, ConstInt(1)),
            CompareOp(">=", p_act, ConstInt(1)),
            CompareOp("<=", v_res, p_alim),
            CompareOp("<=", StepRef("gross_income"), p_lim),
        )
    )
    copay_expr: IntExpr = IteInt(
        NotExpr(elig_cond),
        ConstInt(0),
        IteInt(
            CompareOp("<=", StepRef("gross_income"), p_waiv),
            ConstInt(0),
            MinExpr(sched_copay_expr, p_prov),
        ),
    )
    net_sub_expr: IntExpr = IteInt(
        elig_cond,
        MaxZero(sub_expr(p_prov, StepRef("family_copay_cents"))),
        ConstInt(0),
    )

    steps = (
        WorksheetStepSpec("gross_income", "Countable Monthly Family Income", limit_cite, gross_expr),
        WorksheetStepSpec("ccdf_income_limit", "CCDF Monthly Income Eligibility Ceiling", limit_cite, p_lim),
        WorksheetStepSpec("ccdf_copay_waiver_floor", "Family Co-Payment Poverty Waiver Floor", waiv_rec.citation, p_waiv),
        WorksheetStepSpec("federal_7pct_copay_cap", cap_label, cap_cite, seven_pct_cap_expr),
        WorksheetStepSpec("gross_provider_subsidy_cap", f"Authorized Monthly Provider Payment Rate ({kids_care} Child/ren)", sub_rec.citation, p_prov),
        WorksheetStepSpec("family_copay_cents", "Monthly Family Child Care Co-Payment", rate_rec.citation, copay_expr),
        WorksheetStepSpec("net_monthly_subsidy_cents", "Net Monthly CCDF Child Care Subsidy", sub_rec.citation, net_sub_expr),
    )
    guards = (
        NamedRuleGuard("CCDF_CHILD_UNDER_13_GATE", "42 U.S.C. sec. 9858n(4)(A)", CompareOp(">=", p_kid, ConstInt(1)), "Family must include at least one qualifying child under age 13 (or under 19 with special needs)."),
        NamedRuleGuard("CCDF_QUALIFYING_ACTIVITY_GATE", "42 U.S.C. sec. 9858n(4)(C)", CompareOp(">=", p_act, ConstInt(1)), "Parent/caretaker must participate in work, job training, or education."),
        NamedRuleGuard("CCDF_ONE_MILLION_ASSET_LIMIT", "42 U.S.C. sec. 9858n(4)(B)", CompareOp("<=", v_res, p_alim), "Family assets must not exceed $1,000,000."),
        NamedRuleGuard("CCDF_INCOME_ELIGIBILITY_LIMIT", limit_cite, CompareOp("<=", StepRef("gross_income"), p_lim), "Monthly family income must not exceed initial entry or 85% SMI continuing ceiling."),
        NamedRuleGuard("CCDF_POSITIVE_NET_SUBSIDY_GATE", sub_rec.citation, CompareOp(">", StepRef("net_monthly_subsidy_cents"), ConstInt(0)), "Authorized provider payment rate must exceed family co-payment."),
    )
    spec = ProgramRuleSpec(
        program="Child Care Assistance (CCDF)",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_rent, v_res),
        parameters=(p_kid, p_act, p_lim, p_waiv, p_prov, p_alim),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("net_monthly_subsidy_cents"),
        annual_benefit_expr=scale_expr(12, StepRef("net_monthly_subsidy_cents")),
        citations=tuple(sorted({limit_cite, waiv_rec.citation, rate_rec.citation, sub_rec.citation})),
    )
    return spec, param_values



def build_cross_program_ssi_tanf_snap_dag_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_elderly_or_disabled: bool = True,
    has_dependent_child: bool = True,
    tanf_county_group: Literal["group1", "group2", "group3", "group4"] = "group2",
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles the three-program statutory dependency DAG (`SSI -> TANF -> SNAP`) across all
    SNAP-participating jurisdictions into ONE unified QF_LIA ProgramRuleSpec:
      - SSI monthly payment (20 CFR Part 416) + State/Territory TANF grant (42 U.S.C. sec. 601 et seq.)
        flow directly into SNAP countable unearned income (7 CFR sec. 273.9(b)(2)(i)-(ii)),
        altering SNAP adjusted income, the 50% excess-shelter threshold, and SNAP allotment!
    """
    eff_size = max(1, hh_size)
    snap_spec, snap_params = build_snap_rule_ir(
        repo,
        jurisdiction,
        as_of_date,
        eff_size,
        has_elderly_or_disabled=has_elderly_or_disabled,
        as_of_recorded=as_of_recorded,
    )
    ssi_spec, ssi_params = build_ssi_rule_ir(
        repo, jurisdiction, as_of_date, is_couple=False, as_of_recorded=as_of_recorded
    )
    tanf_sz = max(1, eff_size - 1) if has_elderly_or_disabled and eff_size > 1 else eff_size
    tanf_spec, tanf_params = build_tanf_rule_ir(
        repo,
        jurisdiction,
        as_of_date,
        tanf_sz,
        has_dependent_child=has_dependent_child,
        tanf_county_group=tanf_county_group,
        as_of_recorded=as_of_recorded,
    )
    _ = (snap_spec, ssi_spec)

    tanf_fsa = tanf_params[("tanf_max_grant_cents", "resolved")]
    tanf_flat = tanf_params[("tanf_disregard_flat_cents", "resolved")]
    tanf_elim = tanf_params[("tanf_asset_eliminated", "resolved")]
    tanf_res_lim = tanf_params[("tanf_resource_limit_cents", "resolved")]
    tanf_act = tanf_params[("tanf_program_active", "resolved")]
    bps_res = repo.resolve_parameters(
        jurisdiction, as_of_date, [("tanf_earned_income_disregard_bps", "default")], as_of_recorded
    )
    tanf_dis_bps = bps_res[("tanf_earned_income_disregard_bps", "default")].value_int if ("tanf_earned_income_disregard_bps", "default") in bps_res else 0

    std_dim = f"hh_size:{min(6, eff_size)}"
    merged_params: dict[tuple[str, str], int] = {}
    merged_params.update(snap_params)
    merged_params.update(ssi_params)
    merged_params[("tanf_fsa_monthly_cents", "resolved")] = tanf_fsa
    merged_params[("tanf_disregard_flat_cents", "resolved")] = tanf_flat
    merged_params[("tanf_asset_eliminated", "resolved")] = tanf_elim
    merged_params[("tanf_resource_limit_cents", "resolved")] = tanf_res_lim
    merged_params[("tanf_has_dependent_child", "resolved")] = (
        1 if (has_dependent_child and tanf_act == 1 and tanf_fsa > 0) else 0
    )

    v_ssi_cat = VarRef("ssi_aged_blind_disabled", 0, 1, "1 if SSI member is aged/blind/disabled", controllable=False)
    v_ssi_wages = VarRef("ssi_member_wages_cents", 0, 1_000_000, "Monthly wages of SSI applicant", controllable=True, l1_weight=2)
    v_tanf_wages = VarRef("other_household_wages_cents", 0, 2_000_000, "Monthly wages of non-SSI TANF/SNAP members", controllable=True, l1_weight=2)
    v_other_unearned = VarRef("base_other_unearned_cents", 0, 1_500_000, "Monthly non-assistance unearned income (RSDI/pension)", controllable=False)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly rent or mortgage", controllable=True, l1_weight=3)
    v_sua = VarRef("sua_cents", 0, 120_000, "SNAP Standard Utility Allowance", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 5_000_000, "Household countable liquid resources", controllable=True, l1_weight=1)

    p_ssi_fbr = ParamRef("ssi_fbr_monthly_cents", "individual")
    p_ssi_rlim = ParamRef("ssi_resource_limit_cents", "individual")
    p_ssi_gen = ParamRef("ssi_general_income_exclusion_cents", "default")
    p_ssi_earn = ParamRef("ssi_earned_income_exclusion_cents", "default")

    p_tanf_fsa = ParamRef("tanf_fsa_monthly_cents", "resolved")
    p_tanf_flat = ParamRef("tanf_disregard_flat_cents", "resolved")
    p_tanf_elim = ParamRef("tanf_asset_eliminated", "resolved")
    p_tanf_rlim = ParamRef("tanf_resource_limit_cents", "resolved")
    p_tanf_kid = ParamRef("tanf_has_dependent_child", "resolved")

    p_fpl = ParamRef("fpl_100_monthly_cents", "resolved")
    p_std = ParamRef("standard_deduction_cents", std_dim)
    p_sh_cap = ParamRef("excess_shelter_cap_cents", "default")
    p_max_al = ParamRef("max_allotment_cents", "resolved")
    p_min_12 = ParamRef("min_allotment_1_2_cents", "resolved")
    p_st_min = ParamRef("state_min_allotment_cents", "resolved")
    p_ass_elim = ParamRef("bbce_asset_limit_eliminated", "default")
    p_ass_lim = ParamRef("effective_asset_limit_cents", "resolved")

    eid_val = merged_params[("earned_income_deduction_bps", "default")]
    brr_val = merged_params[("benefit_reduction_rate_bps", "default")]

    # Node 1: SSI
    ssi_cu = MaxZero(sub_expr(v_other_unearned, p_ssi_gen))
    ssi_ug = MaxZero(sub_expr(p_ssi_gen, v_other_unearned))
    ssi_ea = MaxZero(LinearComb(((1, v_ssi_wages), (-1, p_ssi_earn), (-1, StepRef("ssi_unused_gen")))))
    ssi_ce = FloorDivConst(StepRef("ssi_earned_after_65"), 2)
    ssi_ci = add_expr(StepRef("ssi_countable_unearned"), StepRef("ssi_countable_earned"))
    ssi_grant: IntExpr = IteInt(
        AndExpr((CompareOp(">=", v_ssi_cat, ConstInt(1)), CompareOp("<=", v_res, p_ssi_rlim))),
        MaxZero(sub_expr(p_ssi_fbr, StepRef("ssi_countable_income"))),
        ConstInt(0),
    )

    # Node 2: TANF (excludes SSI recipient's wages and SSI benefit under 42 U.S.C. sec. 602)
    tanf_after_flat = MaxZero(sub_expr(v_tanf_wages, p_tanf_flat))
    tanf_pct_dis = FloorDivConst(scale_expr(tanf_dis_bps, tanf_after_flat), 10_000)
    tanf_dis = sub_expr(v_tanf_wages, MaxZero(sub_expr(tanf_after_flat, tanf_pct_dis)))
    tanf_net = MaxZero(sub_expr(v_tanf_wages, StepRef("tanf_earned_disregard")))
    tanf_grant: IntExpr = IteInt(
        AndExpr(
            (
                CompareOp(">=", p_tanf_kid, ConstInt(1)),
                OrExpr((CompareOp("==", p_tanf_elim, ConstInt(1)), CompareOp("<=", v_res, p_tanf_rlim))),
            )
        ),
        MaxZero(sub_expr(p_tanf_fsa, StepRef("tanf_net_income"))),
        ConstInt(0),
    )

    # Node 3: SNAP (counts total wages + base unearned + SSI payment + TANF cash grant under 7 CFR sec. 273.9(b)(2)(i)-(ii))
    snap_wages = add_expr(v_ssi_wages, v_tanf_wages)
    snap_unearned = add_expr(v_other_unearned, StepRef("ssi_monthly_benefit"), StepRef("tanf_monthly_grant"))
    snap_gross = add_expr(StepRef("snap_total_wages"), StepRef("snap_total_unearned"))
    snap_eid = FloorDivConst(scale_expr(eid_val, StepRef("snap_total_wages")), 10_000)
    snap_adj = MaxZero(
        LinearComb(
            (
                (1, StepRef("snap_total_wages")),
                (-1, StepRef("snap_earned_deduction")),
                (1, StepRef("snap_total_unearned")),
                (-1, p_std),
            )
        )
    )
    snap_tot_sh = add_expr(v_rent, v_sua)
    snap_raw_ex = MaxZero(sub_expr(StepRef("snap_total_shelter"), FloorDivConst(StepRef("snap_adjusted_income"), 2)))
    snap_ex_sh: IntExpr = snap_raw_ex if has_elderly_or_disabled else MinExpr(snap_raw_ex, p_sh_cap)
    snap_net = MaxZero(sub_expr(StepRef("snap_adjusted_income"), StepRef("snap_excess_shelter")))
    snap_contrib = IteInt(
        CompareOp("<=", StepRef("snap_net_income"), ConstInt(0)),
        ConstInt(0),
        scale_expr(100, CeilDivConst(scale_expr(brr_val, StepRef("snap_net_income")), 1_000_000)),
    )
    snap_raw_al = MaxZero(sub_expr(p_max_al, StepRef("snap_expected_contribution")))
    snap_fed_al: IntExpr = MaxExpr(snap_raw_al, p_min_12) if eff_size <= 2 else snap_raw_al
    snap_elig_cond = AndExpr(
        (
            OrExpr((CompareOp("==", p_ass_elim, ConstInt(1)), CompareOp("<=", v_res, p_ass_lim))),
            CompareOp("<=", StepRef("snap_net_income"), p_fpl),
            CompareOp(">", snap_fed_al, ConstInt(0)),
        )
    )
    snap_final_al: IntExpr = IteInt(snap_elig_cond, MaxExpr(snap_fed_al, p_st_min), ConstInt(0))

    combined_monthly = add_expr(
        StepRef("ssi_monthly_benefit"),
        StepRef("tanf_monthly_grant"),
        StepRef("snap_monthly_allotment"),
    )
    tanf_cite = tanf_spec.citations[0] if tanf_spec.citations else "42 U.S.C. sec. 601 et seq."

    steps = (
        WorksheetStepSpec("ssi_countable_unearned", "SSI Countable Unearned Income", "20 CFR sec. 416.1124(c)(12)", ssi_cu),
        WorksheetStepSpec("ssi_unused_gen", "SSI Unused $20 General Exclusion", "20 CFR sec. 416.1124(c)(12)", ssi_ug),
        WorksheetStepSpec("ssi_earned_after_65", "SSI Earned After $65 Exclusion", "20 CFR sec. 416.1112(c)(5)", ssi_ea),
        WorksheetStepSpec("ssi_countable_earned", "SSI Countable Earned Income (50%)", "20 CFR sec. 416.1112(c)(7)", ssi_ce),
        WorksheetStepSpec("ssi_countable_income", "SSI Total Countable Income", "20 CFR sec. 416.1104", ssi_ci),
        WorksheetStepSpec("ssi_monthly_benefit", "Monthly SSI Cash Benefit", "20 CFR sec. 416.410", ssi_grant),
        WorksheetStepSpec("tanf_earned_disregard", "TANF Earned Income Disregard", tanf_cite, tanf_dis),
        WorksheetStepSpec("tanf_net_income", "TANF Countable Net Income", tanf_cite, tanf_net),
        WorksheetStepSpec("tanf_monthly_grant", "Monthly TANF Cash Grant", tanf_cite, tanf_grant),
        WorksheetStepSpec("snap_total_wages", "SNAP Combined Monthly Wages", "7 CFR sec. 273.9(b)(1)", snap_wages),
        WorksheetStepSpec("snap_total_unearned", "SNAP Unearned Income (Incl. SSI + TANF)", "7 CFR sec. 273.9(b)(2)(i)-(ii)", snap_unearned),
        WorksheetStepSpec("snap_gross_income", "SNAP Combined Gross Monthly Income", "7 CFR sec. 273.9(a)", snap_gross),
        WorksheetStepSpec("snap_earned_deduction", "SNAP 20% Earned Income Deduction", "7 CFR sec. 273.9(d)(2)", snap_eid),
        WorksheetStepSpec("snap_adjusted_income", "SNAP Adjusted Monthly Income", "7 CFR sec. 273.10(e)(1)", snap_adj),
        WorksheetStepSpec("snap_total_shelter", "SNAP Total Shelter & SUA", "7 CFR sec. 273.9(d)(6)", snap_tot_sh),
        WorksheetStepSpec("snap_excess_shelter", "SNAP Excess Shelter Deduction", "7 CFR sec. 273.9(d)(6)(ii)", snap_ex_sh),
        WorksheetStepSpec("snap_net_income", "SNAP Countable Net Monthly Income", "7 CFR sec. 273.10(e)(1)", snap_net),
        WorksheetStepSpec("snap_expected_contribution", "SNAP 30% Expected Contribution", "7 CFR sec. 273.10(e)(2)(ii)", snap_contrib),
        WorksheetStepSpec("snap_monthly_allotment", "Monthly SNAP Allotment After SSI/TANF Interaction", "7 CFR sec. 273.10(e)(2)(ii)", snap_final_al),
        WorksheetStepSpec("combined_monthly_support", "Combined Monthly SSI + TANF + SNAP Support", "7 CFR sec. 273.9(b)(2)", combined_monthly),
    )

    guards = (
        NamedRuleGuard(
            "CROSS_PROGRAM_POSITIVE_SUPPORT",
            "7 CFR sec. 273.9(b)(2)(i)-(ii) & 20 CFR Part 416",
            CompareOp(">", StepRef("combined_monthly_support"), ConstInt(0)),
            "Household qualifies for positive monthly support across at least one linked program in the SSI -> TANF -> SNAP DAG.",
        ),
    )

    spec = ProgramRuleSpec(
        program="CrossProgram_SSI_TANF_SNAP_DAG",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_ssi_cat, v_ssi_wages, v_tanf_wages, v_other_unearned, v_rent, v_sua, v_res),
        parameters=(
            p_ssi_fbr,
            p_ssi_rlim,
            p_ssi_gen,
            p_ssi_earn,
            p_tanf_fsa,
            p_tanf_flat,
            p_tanf_elim,
            p_tanf_rlim,
            p_tanf_kid,
            p_fpl,
            p_std,
            p_sh_cap,
            p_max_al,
            p_min_12,
            p_st_min,
            p_ass_elim,
            p_ass_lim,
        ),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("combined_monthly_support"),
        annual_benefit_expr=scale_expr(12, StepRef("combined_monthly_support")),
        citations=(
            "20 CFR secs. 416.410, 416.1112, 416.1124, 416.1205",
            tanf_cite,
            "7 CFR secs. 273.9(b)(2)(i)-(ii), 273.10(e)",
        ),
    )
    return spec, merged_params

