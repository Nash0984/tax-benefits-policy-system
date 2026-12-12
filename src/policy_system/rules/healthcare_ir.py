"""
Declarative QF_LIA Rule IR Compilers for Healthcare & Coverage Programs Across All 61 Jurisdictions:
  - Enriched 61-Jurisdiction Medicaid MAGI (Children 0-1/1-5/6-18, Pregnant, Section 1931 Parents/Caretakers
    across all 10 non-expansion states + expansion states, WI 100% adult waiver, 49-state+DC+VI 12-month
    continuous postpartum protection vs AR 2-month boundary, and PR/GU/VI/AS/MP territories)
  - 61-Jurisdiction Title XXI CHIP (with Title XIX Medicaid child floor coordination under 42 CFR sec. 457.310
    and 25-state From-Conception-to-End-of-Pregnancy FCEP unborn-child option under 42 CFR sec. 457.10)
  - 61-Jurisdiction ACA Marketplace & Section 36B Premium Tax Credit (CMS 45 CFR sec. 147.102 federal & state
    age curves capped at 3 children <21, rating-area age-21 SLCSP scaling, 26 U.S.C. sec. 36B(c)(2)(C)
    employer MEC affordability test, 100%-400% FPL contribution curve, and 42 U.S.C. sec. 18043 territory gate)
  - Section 1331 Basic Health Program (DC, MN, NY, OR up to 200% FPL)
  - 61-Jurisdiction Medicare Savings Programs (QMB 100% FPL, SLMB 120% FPL, QI 135%+ FPL, state asset waivers)
  - 61-Jurisdiction Medicare Part D Low-Income Subsidy (Extra Help 150% FPL + 42 U.S.C. sec. 1396u-5(e) territory gate)
"""

from __future__ import annotations

from datetime import date, datetime

from policy_system.persistence.repository import ParameterRecord, PolicyRepositoryProtocol
from policy_system.rules.evaluator import resolve_scaled_fpl_monthly_cents
from policy_system.rules.rule_ir import (
    AndExpr,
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


def _resolve_with_us_fallback(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    specs: list[tuple[str, str]],
    as_of_recorded: datetime | None = None,
) -> dict[tuple[str, str], ParameterRecord]:
    res = dict(repo.resolve_parameters(jurisdiction, as_of_date, specs, as_of_recorded))
    missing = [sp for sp in specs if sp not in res]
    if missing and jurisdiction != "us":
        us_res = repo.resolve_parameters("us", as_of_date, missing, as_of_recorded)
        for sp, rec in us_res.items():
            if sp not in res:
                res[sp] = rec
    return res


def _resolve_fpl_any_jurisdiction(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    as_of_recorded: datetime | None = None,
) -> tuple[int, str]:
    fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, jurisdiction, as_of_date, max(1, hh_size), as_of_recorded
    )
    if (fpl_err or fpl_100 is None or fpl_cite is None) and jurisdiction != "us":
        fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
            repo, "us", as_of_date, max(1, hh_size), as_of_recorded
        )
    if fpl_err or fpl_100 is None or fpl_cite is None:
        raise ValueError(fpl_err or f"Missing FPL authority for {jurisdiction}")
    return fpl_100, fpl_cite


def _age_curve_dimension(age: int) -> str:
    if age <= 14:
        return "age:0_14"
    if age >= 64:
        return "age:64_plus"
    return f"age:{age}"


def resolve_aca_age_curve_factor_millis(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    age: int,
    as_of_recorded: datetime | None = None,
) -> tuple[int, str]:
    """
    Resolves the CMS 45 CFR sec. 147.102 per-age rating multiplier in thousandths (e.g. 765 = 0.765,
    1000 = 1.000 at age 21, 3000 = 3.000 at age 64+, or state-specific curves in NY, VT, DC, MA,
    MN, MS, AL, OR, UT).
    """
    dim = _age_curve_dimension(max(0, age))
    res = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [("aca_age_curve_factor_millis", dim)],
        as_of_recorded,
    )
    rec = res.get(("aca_age_curve_factor_millis", dim))
    if rec is None:
        return 1000, "45 CFR sec. 147.102(d)"
    return rec.value_int, rec.citation


def compute_age_rated_slcsp_annual_cents(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    adult_ages: tuple[int, ...],
    child_ages: tuple[int, ...],
    age21_base_monthly_cents: int,
    as_of_recorded: datetime | None = None,
) -> tuple[int, int, str]:
    """
    Computes (adults_annual_slcsp_cents, children_annual_slcsp_cents, citation) using CMS 45 CFR
    sec. 147.102 federal or state age curves, rating at most the 3 oldest covered individuals
    under age 21 per 45 CFR sec. 147.102(c)(1).
    """
    res_cap = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [("aca_max_rated_children_under_21", "default")],
        as_of_recorded,
    )
    max_u21 = (
        res_cap[("aca_max_rated_children_under_21", "default")].value_int
        if ("aca_max_rated_children_under_21", "default") in res_cap
        else 3
    )

    # Partition adult_ages (>=21 vs 18-20) and child_ages (<21) to enforce the 3-child-<21 cap cleanly
    adults_21_plus = [a for a in adult_ages if a >= 21]
    adults_u21 = sorted([a for a in adult_ages if a < 21], reverse=True)
    kids_u21 = sorted(list(child_ages), reverse=True)

    cite = "45 CFR sec. 147.102"
    adults_mo = 0
    for a in adults_21_plus:
        millis, c = resolve_aca_age_curve_factor_millis(repo, jurisdiction, as_of_date, a, as_of_recorded)
        cite = c
        adults_mo += (age21_base_monthly_cents * millis) // 1000

    u21_slots_left = max(0, max_u21)
    for a in adults_u21:
        if u21_slots_left <= 0:
            break
        u21_slots_left -= 1
        millis, c = resolve_aca_age_curve_factor_millis(repo, jurisdiction, as_of_date, a, as_of_recorded)
        cite = c
        adults_mo += (age21_base_monthly_cents * millis) // 1000

    kids_mo = 0
    for a in kids_u21:
        if a < 21:
            if u21_slots_left <= 0:
                continue
            u21_slots_left -= 1
        millis, c = resolve_aca_age_curve_factor_millis(repo, jurisdiction, as_of_date, a, as_of_recorded)
        cite = c
        kids_mo += (age21_base_monthly_cents * millis) // 1000

    return adults_mo * 12, kids_mo * 12, cite


def resolve_effective_adult_medicaid_ceiling_cents(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    adult_count: int = 1,
    has_dependent_child: bool = False,
    has_pregnant_member: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[int, int, int, str, str]:
    """
    Resolves (ceiling_cents, disregard_cents, category_active_int, citation, fpl_citation)
    across all 61 jurisdictions, honoring:
      - Adult VIII group expansion (138% FPL, DC 215% FPL, WI 100% BadgerCare waiver)
      - All 10 non-expansion states' Section 1931 parent/caretaker thresholds (incl. TX TP 08 table)
      - Pregnant individual MAGI Medicaid (when has_pregnant_member=True)
      - PR, GU, VI, AS, MP territorial Medicaid thresholds.
    """
    eff_size = max(1, hh_size)
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    res = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("medicaid_adult_magi_limit_bps", "default"),
            ("medicaid_parent_caretaker_magi_bps", "default"),
            ("medicaid_pregnant_magi_bps", "default"),
        ],
        as_of_recorded,
    )
    if ("medicaid_adult_magi_limit_bps", "default") not in res:
        raise ValueError(f"Missing medicaid_adult_magi_limit_bps for {jurisdiction}")

    adult_rec = res[("medicaid_adult_magi_limit_bps", "default")]
    best_bps = adult_rec.value_int
    cite = adult_rec.citation

    # Check TX-style explicit dollar TP 08 parent/caretaker schedule first when adult expansion is 0
    if best_bps == 0 and adult_count > 0 and has_dependent_child:
        parent_prefix = "two_parent_hh" if adult_count >= 2 else "one_parent_hh"
        min_hh = 2 if adult_count >= 2 else 1
        lookup_sz = min(8, max(min_hh, eff_size))
        tp_res = repo.resolve_parameters(
            jurisdiction,
            as_of_date,
            [
                ("medicaid_parent_caretaker_limit_cents", f"{parent_prefix}:{lookup_sz}"),
                ("medicaid_magi_disregard_cents", f"hh_size:{min(8, eff_size)}"),
            ],
            as_of_recorded,
        )
        lk = ("medicaid_parent_caretaker_limit_cents", f"{parent_prefix}:{lookup_sz}")
        dk = ("medicaid_magi_disregard_cents", f"hh_size:{min(8, eff_size)}")
        if lk in tp_res and dk in tp_res and not has_pregnant_member:
            return tp_res[lk].value_int, tp_res[dk].value_int, 1, tp_res[lk].citation, fpl_cite

    if adult_count > 0 and has_dependent_child and ("medicaid_parent_caretaker_magi_bps", "default") in res:
        par_rec = res[("medicaid_parent_caretaker_magi_bps", "default")]
        if par_rec.value_int > best_bps:
            best_bps = par_rec.value_int
            cite = par_rec.citation

    if has_pregnant_member and ("medicaid_pregnant_magi_bps", "default") in res:
        preg_rec = res[("medicaid_pregnant_magi_bps", "default")]
        if preg_rec.value_int > best_bps:
            best_bps = preg_rec.value_int
            cite = preg_rec.citation

    ceiling = (fpl_100 * best_bps) // 10_000
    active = 1 if ((adult_count > 0 or has_pregnant_member) and best_bps > 0) else 0
    return ceiling, 0, active, cite, fpl_cite


def build_basic_health_program_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    adult_count: int = 1,
    has_dependent_child: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles ACA Section 1331 Basic Health Program (42 U.S.C. sec. 18051; 42 CFR Part 600)
    operated by DC, MN (MinnesotaCare), NY (BHP/Essential Plan), and OR (OHP Bridge) up to 200% FPL
    for adults whose MAGI exceeds adult Medicaid eligibility.
    """
    eff_size = max(1, hh_size)
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    med_ceil, med_dis, med_cat, _, _ = resolve_effective_adult_medicaid_ceiling_cents(
        repo,
        jurisdiction,
        as_of_date,
        eff_size,
        adult_count=adult_count,
        has_dependent_child=has_dependent_child,
        as_of_recorded=as_of_recorded,
    )
    res = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("bhp_active", "default"),
            ("bhp_magi_limit_bps", "default"),
            ("bhp_adult_monthly_value_cents", "default"),
        ],
        as_of_recorded,
    )
    bhp_act = res[("bhp_active", "default")].value_int if ("bhp_active", "default") in res else 0
    bhp_bps = res[("bhp_magi_limit_bps", "default")].value_int if ("bhp_magi_limit_bps", "default") in res else 0
    val_rec = res.get(("bhp_adult_monthly_value_cents", "default"))
    per_adult_val = val_rec.value_int if val_rec is not None else 48_500
    cite = (
        res[("bhp_active", "default")].citation
        if ("bhp_active", "default") in res
        else "42 U.S.C. sec. 18051 & 42 CFR sec. 600.305"
    )

    bhp_ceil = (fpl_100 * bhp_bps) // 10_000
    med_upper_gross = (med_ceil + med_dis) if med_cat == 1 else -1

    v_wages = VarRef("wages_cents", 0, 3_000_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 3_000_000, "Monthly taxable unearned income", controllable=False)
    v_pretax = VarRef("pretax_deductions_cents", 0, 200_000, "Monthly pre-tax MAGI deductions", controllable=True, l1_weight=1)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no BHP asset test)", controllable=False)

    eff_adults = max(0, adult_count)
    monthly_val = per_adult_val * eff_adults if (bhp_act == 1 and eff_adults > 0) else 0

    param_values: dict[tuple[str, str], int] = {
        ("bhp_active_gate", "resolved"): 1 if (bhp_act == 1 and eff_adults > 0 and bhp_ceil > med_upper_gross) else 0,
        ("bhp_medicaid_floor_cents", "resolved"): med_upper_gross,
        ("bhp_upper_ceiling_cents", "resolved"): bhp_ceil,
        ("bhp_monthly_value_cents", "resolved"): monthly_val,
    }
    p_act = ParamRef("bhp_active_gate", "resolved")
    p_floor = ParamRef("bhp_medicaid_floor_cents", "resolved")
    p_ceil = ParamRef("bhp_upper_ceiling_cents", "resolved")
    p_val = ParamRef("bhp_monthly_value_cents", "resolved")

    magi_expr = MaxZero(LinearComb(((1, v_wages), (1, v_unearned), (-1, v_pretax))))
    elig_cond = AndExpr(
        (
            CompareOp(">=", p_act, ConstInt(1)),
            CompareOp(">", StepRef("bhp_magi_income"), p_floor),
            CompareOp("<=", StepRef("bhp_magi_income"), p_ceil),
        )
    )
    ben_mo: IntExpr = IteInt(elig_cond, p_val, ConstInt(0))

    steps = (
        WorksheetStepSpec("bhp_magi_income", "Countable Monthly MAGI", cite, magi_expr),
        WorksheetStepSpec("bhp_medicaid_floor", "Adult Medicaid Exit Floor", cite, p_floor),
        WorksheetStepSpec("bhp_ceiling", "Basic Health Program 200% FPL Ceiling", cite, p_ceil),
        WorksheetStepSpec("bhp_monthly_value", "Monthly Basic Health Program Coverage Value", cite, ben_mo),
    )
    guards = (
        NamedRuleGuard("BHP_OPERATOR_GATE", cite, CompareOp(">=", p_act, ConstInt(1)), "Jurisdiction must operate an active Section 1331 Basic Health Program for adults."),
        NamedRuleGuard("BHP_ABOVE_MEDICAID_GATE", "42 CFR sec. 600.305(a)(3)", CompareOp(">", StepRef("bhp_magi_income"), p_floor), "Applicant must not qualify for full-benefit adult Medicaid."),
        NamedRuleGuard("BHP_INCOME_CEILING_GATE", cite, CompareOp("<=", StepRef("bhp_magi_income"), p_ceil), "Countable monthly MAGI must not exceed the 200% FPL Basic Health Program limit."),
    )
    spec = ProgramRuleSpec(
        program="Basic Health Program",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_pretax, v_res),
        parameters=(p_act, p_floor, p_ceil, p_val),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("bhp_monthly_value"),
        annual_benefit_expr=scale_expr(12, StepRef("bhp_monthly_value")),
        citations=(cite, fpl_cite, "42 CFR sec. 600.305"),
    )
    return spec, param_values


def build_aca_aptc_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    adult_count: int = 1,
    child_count: int = 0,
    has_dependent_child: bool = False,
    has_pregnant_member: bool = False,
    adult_ages: tuple[int, ...] | None = None,
    child_ages: tuple[int, ...] | None = None,
    rating_area_age21_slcsp_monthly_cents: int | None = None,
    has_employer_mec_offer: bool = False,
    lowest_employer_self_only_monthly_premium_cents: int | None = None,
    has_postpartum_or_medicaid_mec_bar: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles IRC sec. 36B ACA Marketplace Premium Tax Credit (APTC) across all 61 jurisdictions:
      - Enforces 42 U.S.C. sec. 18043 territorial exclusion (PR, GU, VI, AS, MP have no ACA Exchange/APTC).
      - Enforces 100% to 400% FPL applicable-taxpayer window (capturing both the 0-100% FPL non-expansion
        coverage gap and the post-2025 400% FPL statutory subsidy cliff under IRS Rev. Proc. 2026-26).
      - Enforces 26 U.S.C. sec. 36B(c)(2)(B) Medicaid/BHP minimum-essential-coverage coordination
        and 26 U.S.C. sec. 36B(c)(2)(C) employer-sponsored MEC affordability test (9.02%/9.96%/10.22%).
      - Scales SLCSP premiums using CMS 45 CFR sec. 147.102 federal & state age rating curves (capped at
        3 children under age 21) and rating-area/ZIP age-21 base rates when member ages or ZIP SLCSP are given.
    """
    eff_size = max(1, hh_size)
    fpl_100_mo, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, eff_size, as_of_recorded)
    fpl_100_yr = fpl_100_mo * 12

    med_ceil_mo, med_dis_mo, med_cat, _, _ = resolve_effective_adult_medicaid_ceiling_cents(
        repo,
        jurisdiction,
        as_of_date,
        eff_size,
        adult_count=adult_count,
        has_dependent_child=has_dependent_child,
        has_pregnant_member=has_pregnant_member,
        as_of_recorded=as_of_recorded,
    )
    res = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("aca_marketplace_active", "default"),
            ("aca_fpl_min_bps", "default"),
            ("aca_fpl_max_bps", "default"),
            ("aca_slcsp_adult_monthly_cents", "default"),
            ("aca_slcsp_child_monthly_cents", "default"),
            ("aca_employer_affordability_bps", "default"),
            ("bhp_active", "default"),
            ("bhp_magi_limit_bps", "default"),
            ("chip_child_magi_limit_bps", "default"),
            ("aca_aptc_applicable_pct_bps", "fpl:under_133"),
            ("aca_aptc_applicable_pct_bps", "fpl:133_to_150_initial"),
            ("aca_aptc_applicable_pct_bps", "fpl:150_to_200_initial"),
            ("aca_aptc_applicable_pct_bps", "fpl:200_to_250_initial"),
            ("aca_aptc_applicable_pct_bps", "fpl:250_to_300_initial"),
            ("aca_aptc_applicable_pct_bps", "fpl:300_to_400"),
        ],
        as_of_recorded,
    )

    mkt_act = res[("aca_marketplace_active", "default")].value_int if ("aca_marketplace_active", "default") in res else 1
    min_bps = res[("aca_fpl_min_bps", "default")].value_int if ("aca_fpl_min_bps", "default") in res else 10_000
    max_bps = res[("aca_fpl_max_bps", "default")].value_int if ("aca_fpl_max_bps", "default") in res else 40_000
    slcsp_ad = res[("aca_slcsp_adult_monthly_cents", "default")].value_int if ("aca_slcsp_adult_monthly_cents", "default") in res else 48_500
    slcsp_ch = res[("aca_slcsp_child_monthly_cents", "default")].value_int if ("aca_slcsp_child_monthly_cents", "default") in res else 29_000
    emp_aff_bps = res[("aca_employer_affordability_bps", "default")].value_int if ("aca_employer_affordability_bps", "default") in res else 996

    bhp_act = res[("bhp_active", "default")].value_int if ("bhp_active", "default") in res else 0
    bhp_bps = res[("bhp_magi_limit_bps", "default")].value_int if ("bhp_magi_limit_bps", "default") in res else 0
    chip_bps = res[("chip_child_magi_limit_bps", "default")].value_int if ("chip_child_magi_limit_bps", "default") in res else 20_000

    r_u133 = res[("aca_aptc_applicable_pct_bps", "fpl:under_133")].value_int if ("aca_aptc_applicable_pct_bps", "fpl:under_133") in res else 210
    r_133 = res[("aca_aptc_applicable_pct_bps", "fpl:133_to_150_initial")].value_int if ("aca_aptc_applicable_pct_bps", "fpl:133_to_150_initial") in res else 314
    r_150 = res[("aca_aptc_applicable_pct_bps", "fpl:150_to_200_initial")].value_int if ("aca_aptc_applicable_pct_bps", "fpl:150_to_200_initial") in res else 419
    r_200 = res[("aca_aptc_applicable_pct_bps", "fpl:200_to_250_initial")].value_int if ("aca_aptc_applicable_pct_bps", "fpl:200_to_250_initial") in res else 660
    r_250 = res[("aca_aptc_applicable_pct_bps", "fpl:250_to_300_initial")].value_int if ("aca_aptc_applicable_pct_bps", "fpl:250_to_300_initial") in res else 844
    r_300 = res[("aca_aptc_applicable_pct_bps", "fpl:300_to_400")].value_int if ("aca_aptc_applicable_pct_bps", "fpl:300_to_400") in res else 996

    cite = (
        res[("aca_marketplace_active", "default")].citation
        if ("aca_marketplace_active", "default") in res
        else "26 U.S.C. sec. 36B & IRS Rev. Proc. 2026-26"
    )
    cites_list: list[str] = [cite, fpl_cite, "26 U.S.C. sec. 36B", "IRS Rev. Proc. 2026-26"]

    # Lower Marketplace entry threshold for adults: max(100% FPL, adult Medicaid/BHP exit + 1 cent)
    fpl_100_floor_yr = (fpl_100_yr * min_bps) // 10_000
    med_exit_yr = ((med_ceil_mo + med_dis_mo) * 12 + 1) if med_cat == 1 else 0
    bhp_exit_yr = (((fpl_100_mo * bhp_bps) // 10_000) * 12 + 1) if bhp_act == 1 else 0
    lower_entry_yr = max(fpl_100_floor_yr, med_exit_yr, bhp_exit_yr)
    upper_cliff_yr = (fpl_100_yr * max_bps) // 10_000
    chip_exit_yr = ((fpl_100_mo * chip_bps) // 10_000) * 12

    t133 = (fpl_100_yr * 133) // 100
    t150 = (fpl_100_yr * 150) // 100
    t200 = fpl_100_yr * 2
    t250 = (fpl_100_yr * 250) // 100
    t300 = fpl_100_yr * 3

    v_agi = VarRef("annual_magi_cents", 0, 40_000_000, "Annual household MAGI in cents", controllable=True, l1_weight=2)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (no ACA APTC asset test)", controllable=False)

    if adult_ages is not None or child_ages is not None or rating_area_age21_slcsp_monthly_cents is not None:
        eff_ad_ages = adult_ages if adult_ages is not None else tuple(40 for _ in range(max(0, adult_count)))
        eff_ch_ages = child_ages if child_ages is not None else tuple(10 for _ in range(max(0, child_count)))
        if rating_area_age21_slcsp_monthly_cents is not None:
            age21_base = max(0, rating_area_age21_slcsp_monthly_cents)
        else:
            ref40_millis, _ = resolve_aca_age_curve_factor_millis(repo, jurisdiction, as_of_date, 40, as_of_recorded)
            age21_base = (slcsp_ad * 1000) // max(1, ref40_millis)
        adults_slcsp_yr, kids_slcsp_yr, age_cite = compute_age_rated_slcsp_annual_cents(
            repo,
            jurisdiction,
            as_of_date,
            adult_ages=eff_ad_ages,
            child_ages=eff_ch_ages,
            age21_base_monthly_cents=age21_base,
            as_of_recorded=as_of_recorded,
        )
        if age_cite not in cites_list:
            cites_list.append(age_cite)
    else:
        adults_slcsp_yr = max(0, adult_count) * slcsp_ad * 12
        kids_slcsp_yr = max(0, child_count) * slcsp_ch * 12

    emp_offer_active = 1 if (has_employer_mec_offer and lowest_employer_self_only_monthly_premium_cents is not None) else 0
    emp_self_yr = max(0, (lowest_employer_self_only_monthly_premium_cents or 0) * 12)
    if emp_offer_active == 1 and "26 U.S.C. sec. 36B(c)(2)(C)" not in cites_list:
        cites_list.append("26 U.S.C. sec. 36B(c)(2)(C)")

    mkt_gate_val = (
        1
        if (
            mkt_act == 1
            and not has_postpartum_or_medicaid_mec_bar
            and (adult_count > 0 or child_count > 0 or bool(adult_ages) or bool(child_ages))
        )
        else 0
    )

    param_values: dict[tuple[str, str], int] = {
        ("aca_marketplace_gate", "resolved"): mkt_gate_val,
        ("aca_lower_entry_annual_cents", "resolved"): lower_entry_yr,
        ("aca_upper_cliff_annual_cents", "resolved"): upper_cliff_yr,
        ("aca_adults_slcsp_annual_cents", "resolved"): adults_slcsp_yr,
        ("aca_children_slcsp_annual_cents", "resolved"): kids_slcsp_yr,
        ("aca_chip_ceiling_annual_cents", "resolved"): chip_exit_yr,
        ("aca_employer_mec_offer_flag", "resolved"): emp_offer_active,
        ("aca_employer_self_only_annual_cents", "resolved"): emp_self_yr,
    }
    p_mkt = ParamRef("aca_marketplace_gate", "resolved")
    p_low = ParamRef("aca_lower_entry_annual_cents", "resolved")
    p_high = ParamRef("aca_upper_cliff_annual_cents", "resolved")
    p_ad_slcsp = ParamRef("aca_adults_slcsp_annual_cents", "resolved")
    p_ch_slcsp = ParamRef("aca_children_slcsp_annual_cents", "resolved")
    p_chip_yr = ParamRef("aca_chip_ceiling_annual_cents", "resolved")
    p_emp_flag = ParamRef("aca_employer_mec_offer_flag", "resolved")
    p_emp_prem = ParamRef("aca_employer_self_only_annual_cents", "resolved")

    # Benchmark SLCSP adds children only when household MAGI exceeds the state's Title XXI CHIP ceiling
    eff_slcsp: IntExpr = IteInt(
        CompareOp(">", v_agi, p_chip_yr),
        add_expr(p_ad_slcsp, p_ch_slcsp),
        p_ad_slcsp,
    )

    # Piecewise-linear QF_LIA required annual contribution across Rev. Proc. 2026-26 FPL bands
    c_u133 = FloorDivConst(scale_expr(r_u133, v_agi), 10_000)
    c_133 = FloorDivConst(scale_expr(r_133, v_agi), 10_000)
    c_150 = FloorDivConst(scale_expr(r_150, v_agi), 10_000)
    c_200 = FloorDivConst(scale_expr(r_200, v_agi), 10_000)
    c_250 = FloorDivConst(scale_expr(r_250, v_agi), 10_000)
    c_300 = FloorDivConst(scale_expr(r_300, v_agi), 10_000)

    req_contrib: IntExpr = IteInt(
        CompareOp("<", v_agi, ConstInt(t133)),
        c_u133,
        IteInt(
            CompareOp("<", v_agi, ConstInt(t150)),
            c_133,
            IteInt(
                CompareOp("<", v_agi, ConstInt(t200)),
                c_150,
                IteInt(
                    CompareOp("<", v_agi, ConstInt(t250)),
                    c_200,
                    IteInt(
                        CompareOp("<", v_agi, ConstInt(t300)),
                        c_250,
                        c_300,
                    ),
                ),
            ),
        ),
    )

    emp_aff_cap = FloorDivConst(scale_expr(emp_aff_bps, v_agi), 10_000)
    emp_unaffordable_or_absent = OrExpr(
        (
            CompareOp("==", p_emp_flag, ConstInt(0)),
            CompareOp(">", p_emp_prem, StepRef("aca_employer_affordability_cap_annual")),
        )
    )

    raw_aptc = MaxZero(sub_expr(StepRef("aca_benchmark_slcsp_annual"), StepRef("aca_required_contribution_annual")))
    in_window = AndExpr(
        (
            CompareOp(">=", p_mkt, ConstInt(1)),
            CompareOp(">=", v_agi, p_low),
            CompareOp("<=", v_agi, p_high),
            emp_unaffordable_or_absent,
        )
    )
    final_aptc: IntExpr = IteInt(in_window, raw_aptc, ConstInt(0))
    mo_aptc = FloorDivConst(StepRef("aca_annual_aptc"), 12)

    steps = (
        WorksheetStepSpec("aca_benchmark_slcsp_annual", "Annual Age-Rated Benchmark SLCSP Premium", cite, eff_slcsp),
        WorksheetStepSpec("aca_required_contribution_annual", "Annual Required Household Premium Contribution", "IRS Rev. Proc. 2026-26", req_contrib),
        WorksheetStepSpec("aca_employer_affordability_cap_annual", f"Employer MEC Affordability Ceiling ({emp_aff_bps / 100:.2f}% MAGI)", "26 U.S.C. sec. 36B(c)(2)(C)", emp_aff_cap),
        WorksheetStepSpec("aca_annual_aptc", "Annual ACA Section 36B Premium Tax Credit", cite, final_aptc),
        WorksheetStepSpec("aca_monthly_aptc", "Monthly Advance Premium Tax Credit (APTC)", cite, mo_aptc),
    )
    guards = (
        NamedRuleGuard("ACA_MARKETPLACE_JURISDICTION_GATE", "42 U.S.C. sec. 18043", CompareOp(">=", p_mkt, ConstInt(1)), "Jurisdiction must operate an ACA Exchange (50 states and DC) without active Medicaid MEC bar."),
        NamedRuleGuard("ACA_MINIMUM_FPL_AND_NON_MEDICAID_GATE", "26 U.S.C. sec. 36B(c)(1)(A) & (c)(2)(B)", CompareOp(">=", v_agi, p_low), "Household MAGI must be at least 100% FPL and above Medicaid/BHP coverage."),
        NamedRuleGuard("ACA_400_FPL_SUBSIDY_CLIFF_GATE", "26 U.S.C. sec. 36B(c)(1)(A)", CompareOp("<=", v_agi, p_high), "Household MAGI must not exceed 400% FPL under the statutory Section 36B schedule."),
        NamedRuleGuard("ACA_EMPLOYER_MEC_AFFORDABILITY_GATE", "26 U.S.C. sec. 36B(c)(2)(C)", emp_unaffordable_or_absent, "Applicant must lack an affordable employer-sponsored self-only MEC offer."),
        NamedRuleGuard("ACA_POSITIVE_APTC_GATE", cite, CompareOp(">", StepRef("aca_annual_aptc"), ConstInt(0)), "Benchmark SLCSP premium must exceed required household contribution."),
    )
    spec = ProgramRuleSpec(
        program="ACA Marketplace and Premium Tax Credit",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_agi, v_res),
        parameters=(p_mkt, p_low, p_high, p_ad_slcsp, p_ch_slcsp, p_chip_yr, p_emp_flag, p_emp_prem),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("aca_monthly_aptc"),
        annual_benefit_expr=StepRef("aca_annual_aptc"),
        citations=tuple(cites_list),
    )
    return spec, param_values


def build_medicare_savings_program_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    is_couple: bool = False,
    has_medicare_beneficiary: bool = True,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. sec. 1396d(p) Medicare Savings Programs (QMB 100% FPL, SLMB 120% FPL, QI 135%+ FPL)
    across all 61 jurisdictions, honoring state Section 1902(r)(2) asset-test waivers (AL, AZ, CT, DC, DE,
    LA, MA, ME, MS, NM, NY, OR, VT, WA), California's $130k/$195k resource cap, and expanded state QI limits.
    """
    unit_size = 2 if is_couple else 1
    unit_dim = "couple" if is_couple else "individual"
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, unit_size, as_of_recorded)
    res = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("msp_qmb_fpl_bps", "default"),
            ("msp_part_b_monthly_premium_cents", "default"),
            ("msp_qmb_cost_sharing_monthly_cents", "default"),
            ("msp_qi_upper_fpl_bps", "default"),
            ("msp_asset_limit_waived", "default"),
            ("msp_resource_limit_cents", unit_dim),
            ("ssi_general_income_exclusion_cents", "default"),
            ("ssi_earned_income_exclusion_cents", "default"),
        ],
        as_of_recorded,
    )
    qmb_bps = res[("msp_qmb_fpl_bps", "default")].value_int if ("msp_qmb_fpl_bps", "default") in res else 10_000
    part_b = res[("msp_part_b_monthly_premium_cents", "default")].value_int if ("msp_part_b_monthly_premium_cents", "default") in res else 20_650
    qmb_cs = res[("msp_qmb_cost_sharing_monthly_cents", "default")].value_int if ("msp_qmb_cost_sharing_monthly_cents", "default") in res else 14_350
    qi_bps = res[("msp_qi_upper_fpl_bps", "default")].value_int if ("msp_qi_upper_fpl_bps", "default") in res else 13_500
    waived = res[("msp_asset_limit_waived", "default")].value_int if ("msp_asset_limit_waived", "default") in res else 0
    rlim = res[("msp_resource_limit_cents", unit_dim)].value_int if ("msp_resource_limit_cents", unit_dim) in res else (1_547_000 if is_couple else 1_032_000)
    gen_ex = res[("ssi_general_income_exclusion_cents", "default")].value_int if ("ssi_general_income_exclusion_cents", "default") in res else 2_000
    earn_ex = res[("ssi_earned_income_exclusion_cents", "default")].value_int if ("ssi_earned_income_exclusion_cents", "default") in res else 6_500

    cite = (
        res[("msp_qi_upper_fpl_bps", "default")].citation
        if ("msp_qi_upper_fpl_bps", "default") in res
        else "42 U.S.C. sec. 1396d(p)"
    )

    qmb_ceil = (fpl_100 * qmb_bps) // 10_000
    qi_ceil = (fpl_100 * qi_bps) // 10_000

    v_wages = VarRef("wages_cents", 0, 2_000_000, "Monthly gross earned income", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_000_000, "Monthly unearned income (Social Security/pension)", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 25_000_000, "Countable liquid resources", controllable=True, l1_weight=1)

    param_values: dict[tuple[str, str], int] = {
        ("msp_active_gate", "resolved"): 1 if (has_medicare_beneficiary and qi_bps > 0) else 0,
        ("msp_qmb_ceiling_cents", "resolved"): qmb_ceil,
        ("msp_qi_ceiling_cents", "resolved"): qi_ceil,
        ("msp_asset_waived", "resolved"): waived,
        ("msp_resource_limit_cents", "resolved"): rlim,
        ("msp_part_b_cents", "resolved"): part_b,
        ("msp_qmb_full_cents", "resolved"): part_b + qmb_cs,
    }
    p_act = ParamRef("msp_active_gate", "resolved")
    p_qmb = ParamRef("msp_qmb_ceiling_cents", "resolved")
    p_qi = ParamRef("msp_qi_ceiling_cents", "resolved")
    p_waiv = ParamRef("msp_asset_waived", "resolved")
    p_rlim = ParamRef("msp_resource_limit_cents", "resolved")
    p_pb = ParamRef("msp_part_b_cents", "resolved")
    p_qfull = ParamRef("msp_qmb_full_cents", "resolved")

    cnt_unearned = MaxZero(sub_expr(v_unearned, ConstInt(gen_ex)))
    unused_gen = MaxZero(sub_expr(ConstInt(gen_ex), v_unearned))
    rem_earned = MaxZero(LinearComb(((1, v_wages), (-1, StepRef("msp_unused_gen"))), offset=-earn_ex))
    cnt_earned = FloorDivConst(StepRef("msp_earned_after_65"), 2)
    cnt_total = add_expr(StepRef("msp_countable_unearned"), StepRef("msp_countable_earned"))

    res_ok = OrExpr((CompareOp(">=", p_waiv, ConstInt(1)), CompareOp("<=", v_res, p_rlim)))
    elig_cond = AndExpr(
        (
            CompareOp(">=", p_act, ConstInt(1)),
            CompareOp("<=", StepRef("msp_countable_income"), p_qi),
            res_ok,
        )
    )
    tier_val: IntExpr = IteInt(CompareOp("<=", StepRef("msp_countable_income"), p_qmb), p_qfull, p_pb)
    mo_ben: IntExpr = IteInt(elig_cond, tier_val, ConstInt(0))

    steps = (
        WorksheetStepSpec("msp_countable_unearned", "Countable Unearned Income After $20 Exclusion", cite, cnt_unearned),
        WorksheetStepSpec("msp_unused_gen", "Unused $20 General Exclusion", cite, unused_gen),
        WorksheetStepSpec("msp_earned_after_65", "Earned Income After $65 + Unused General Exclusion", cite, rem_earned),
        WorksheetStepSpec("msp_countable_earned", "Countable Earned Income After 50% Disregard", cite, cnt_earned),
        WorksheetStepSpec("msp_countable_income", "Total Countable Monthly MSP Income", cite, cnt_total),
        WorksheetStepSpec("msp_monthly_benefit", "Monthly Medicare Savings Program Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("MSP_MEDICARE_PART_A_ELIGIBLE_GATE", "42 U.S.C. sec. 1396d(p)(1)(A)", CompareOp(">=", p_act, ConstInt(1)), "Household must include a Medicare beneficiary in an MSP-participating jurisdiction."),
        NamedRuleGuard("MSP_INCOME_LIMIT_GATE", cite, CompareOp("<=", StepRef("msp_countable_income"), p_qi), "Countable monthly income must not exceed the state QMB/SLMB/QI ceiling."),
        NamedRuleGuard("MSP_RESOURCE_LIMIT_OR_WAIVER_GATE", cite, res_ok, "Countable resources must not exceed the MSP resource limit unless waived by the state under sec. 1902(r)(2)."),
    )
    spec = ProgramRuleSpec(
        program="Medicare Savings Programs",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_res),
        parameters=(p_act, p_qmb, p_qi, p_waiv, p_rlim, p_pb, p_qfull),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("msp_monthly_benefit"),
        annual_benefit_expr=scale_expr(12, StepRef("msp_monthly_benefit")),
        citations=(cite, fpl_cite, "42 U.S.C. sec. 1396d(p)"),
    )
    return spec, param_values


def build_part_d_lis_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    is_couple: bool = False,
    has_medicare_beneficiary: bool = True,
    deemed_via_medicaid_ssi_or_msp: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 42 U.S.C. sec. 1395w-114 Medicare Part D Low-Income Subsidy (Extra Help) up to 150% FPL,
    honoring automatic dual/SSI/MSP deeming and 42 U.S.C. sec. 1396u-5(e) territorial exclusion.
    """
    unit_size = 2 if is_couple else 1
    unit_dim = "couple" if is_couple else "individual"
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, unit_size, as_of_recorded)
    res = _resolve_with_us_fallback(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("lis_fpl_limit_bps", "default"),
            ("lis_resource_limit_cents", unit_dim),
            ("lis_annual_subsidy_value_cents", "default"),
            ("lis_territorial_eligible", "default"),
            ("ssi_general_income_exclusion_cents", "default"),
            ("ssi_earned_income_exclusion_cents", "default"),
        ],
        as_of_recorded,
    )
    terr_ok = res[("lis_territorial_eligible", "default")].value_int if ("lis_territorial_eligible", "default") in res else 1
    lis_bps = res[("lis_fpl_limit_bps", "default")].value_int if ("lis_fpl_limit_bps", "default") in res else 15_000
    rlim = res[("lis_resource_limit_cents", unit_dim)].value_int if ("lis_resource_limit_cents", unit_dim) in res else (3_734_000 if is_couple else 1_871_000)
    yr_val = res[("lis_annual_subsidy_value_cents", "default")].value_int if ("lis_annual_subsidy_value_cents", "default") in res else 490_000
    gen_ex = res[("ssi_general_income_exclusion_cents", "default")].value_int if ("ssi_general_income_exclusion_cents", "default") in res else 2_000
    earn_ex = res[("ssi_earned_income_exclusion_cents", "default")].value_int if ("ssi_earned_income_exclusion_cents", "default") in res else 6_500

    cite = (
        res[("lis_territorial_eligible", "default")].citation
        if ("lis_territorial_eligible", "default") in res
        else "42 U.S.C. sec. 1395w-114"
    )
    lis_ceil = (fpl_100 * lis_bps) // 10_000

    v_wages = VarRef("wages_cents", 0, 2_000_000, "Monthly gross earned income", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_000_000, "Monthly unearned income", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 25_000_000, "Countable resources after home/vehicle exclusion", controllable=True, l1_weight=1)

    param_values: dict[tuple[str, str], int] = {
        ("lis_active_gate", "resolved"): 1 if (has_medicare_beneficiary and terr_ok == 1) else 0,
        ("lis_deemed_gate", "resolved"): 1 if deemed_via_medicaid_ssi_or_msp else 0,
        ("lis_income_ceiling_cents", "resolved"): lis_ceil,
        ("lis_resource_limit_cents", "resolved"): rlim,
        ("lis_annual_value_cents", "resolved"): yr_val,
    }
    p_act = ParamRef("lis_active_gate", "resolved")
    p_deem = ParamRef("lis_deemed_gate", "resolved")
    p_ceil = ParamRef("lis_income_ceiling_cents", "resolved")
    p_rlim = ParamRef("lis_resource_limit_cents", "resolved")
    p_val = ParamRef("lis_annual_value_cents", "resolved")

    cnt_unearned = MaxZero(sub_expr(v_unearned, ConstInt(gen_ex)))
    unused_gen = MaxZero(sub_expr(ConstInt(gen_ex), v_unearned))
    rem_earned = MaxZero(LinearComb(((1, v_wages), (-1, StepRef("lis_unused_gen"))), offset=-earn_ex))
    cnt_earned = FloorDivConst(StepRef("lis_earned_after_65"), 2)
    cnt_total = add_expr(StepRef("lis_countable_unearned"), StepRef("lis_countable_earned"))

    fin_ok = OrExpr(
        (
            CompareOp(">=", p_deem, ConstInt(1)),
            AndExpr((CompareOp("<=", StepRef("lis_countable_income"), p_ceil), CompareOp("<=", v_res, p_rlim))),
        )
    )
    elig_cond = AndExpr((CompareOp(">=", p_act, ConstInt(1)), fin_ok))
    yr_ben: IntExpr = IteInt(elig_cond, p_val, ConstInt(0))
    mo_ben = FloorDivConst(StepRef("lis_annual_benefit"), 12)

    steps = (
        WorksheetStepSpec("lis_countable_unearned", "Countable Unearned Income", cite, cnt_unearned),
        WorksheetStepSpec("lis_unused_gen", "Unused $20 General Exclusion", cite, unused_gen),
        WorksheetStepSpec("lis_earned_after_65", "Earned Income After $65 Exclusion", cite, rem_earned),
        WorksheetStepSpec("lis_countable_earned", "Countable Earned Income After 50% Disregard", cite, cnt_earned),
        WorksheetStepSpec("lis_countable_income", "Countable Monthly LIS Income", cite, cnt_total),
        WorksheetStepSpec("lis_annual_benefit", "Annual Part D Extra Help Subsidy Value", cite, yr_ben),
        WorksheetStepSpec("lis_monthly_benefit", "Monthly Part D Extra Help Subsidy Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("LIS_TERRITORIAL_AND_MEDICARE_GATE", cite, CompareOp(">=", p_act, ConstInt(1)), "Beneficiary must have Medicare in the 50 states or DC (excluded in territories under 42 U.S.C. sec. 1396u-5(e))."),
        NamedRuleGuard("LIS_150_FPL_AND_RESOURCE_OR_DEEMED_GATE", "42 U.S.C. sec. 1395w-114(a)(3)", fin_ok, "Beneficiary must be deemed via Medicaid/SSI/MSP or meet the 150% FPL income and LIS resource limits."),
    )
    spec = ProgramRuleSpec(
        program="Part D Low-Income Subsidy",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_res),
        parameters=(p_act, p_deem, p_ceil, p_rlim, p_val),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("lis_monthly_benefit"),
        annual_benefit_expr=StepRef("lis_annual_benefit"),
        citations=(cite, fpl_cite, "42 U.S.C. sec. 1395w-114"),
    )
    return spec, param_values
