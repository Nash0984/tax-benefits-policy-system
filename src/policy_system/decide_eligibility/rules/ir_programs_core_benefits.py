from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from policy_system.decide_eligibility.rules.evaluator import (
    _require_params,
    resolve_scaled_fpl_monthly_cents,
    resolve_snap_bbce_raised_gross_limit,
    resolve_snap_gross_limit_param,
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
from policy_system.decide_eligibility.rules.ir_ssi_income import ssi_countable_income_exprs
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def _resolve_snap_allotment_and_min_for_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    snap_allotment_region: Literal["urban", "rural_1", "rural_2"] | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[int, int, int, str]:
    """Resolves max_allotment_cents (with AK region + Section 3(u)(2) 18+ cap), min_1_2, and state_min."""
    eff_size = max(1, hh_size)
    reg_prefix = f"{snap_allotment_region}:" if snap_allotment_region else ""

    if eff_size <= 8:
        dim = f"{reg_prefix}hh_size:{eff_size}"
        res = repo.resolve_parameters(
            jurisdiction,
            as_of_date,
            [
                ("max_allotment_cents", dim),
                ("max_allotment_cents", f"hh_size:{eff_size}"),
            ],
            as_of_recorded,
        )
        rec = res.get(("max_allotment_cents", dim)) or res.get(
            ("max_allotment_cents", f"hh_size:{eff_size}")
        )
        if rec is None:
            raise KeyError(f"Missing max_allotment_cents for {jurisdiction} size {eff_size}")
        max_allot = rec.value_int
        cite = rec.citation
    else:
        res = repo.resolve_parameters(
            jurisdiction,
            as_of_date,
            [
                ("max_allotment_cents", f"{reg_prefix}hh_size:8"),
                ("max_allotment_cents", "hh_size:8"),
                ("max_allotment_cents", f"{reg_prefix}each_additional"),
                ("max_allotment_cents", "each_additional"),
                ("max_allotment_18_plus_cap_cents", snap_allotment_region or "default"),
                ("max_allotment_18_plus_cap_cents", "default"),
            ],
            as_of_recorded,
        )
        b8 = res.get(("max_allotment_cents", f"{reg_prefix}hh_size:8")) or res[
            ("max_allotment_cents", "hh_size:8")
        ]
        add_r = res.get(("max_allotment_cents", f"{reg_prefix}each_additional")) or res[
            ("max_allotment_cents", "each_additional")
        ]
        max_allot = b8.value_int + (eff_size - 8) * add_r.value_int
        if eff_size >= 18:
            cap_r = res.get(
                ("max_allotment_18_plus_cap_cents", snap_allotment_region or "default")
            ) or res.get(("max_allotment_18_plus_cap_cents", "default"))
            if cap_r is not None:
                max_allot = min(max_allot, cap_r.value_int)
        cite = b8.citation

    min_res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [
            ("min_allotment_1_2_cents", snap_allotment_region or "default"),
            ("min_allotment_1_2_cents", "default"),
            ("state_min_allotment_cents", "default"),
        ],
        as_of_recorded,
    )
    min_rec = min_res.get(("min_allotment_1_2_cents", snap_allotment_region or "default")) or min_res[
        ("min_allotment_1_2_cents", "default")
    ]
    state_min_rec = min_res.get(("state_min_allotment_cents", "default"))
    state_min = state_min_rec.value_int if state_min_rec is not None else 0
    return max_allot, min_rec.value_int, state_min, cite


def build_snap_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_elderly_or_disabled: bool = False,
    has_ipv_or_sanction: bool = False,
    is_homeless_with_shelter_costs: bool = False,
    snap_allotment_region: Literal["urban", "rural_1", "rural_2"] | None = None,
    max_sua_upper_bound_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles the complete 7 CFR Part 273 + State BBCE/SUA SNAP calculation for any of the 53
    SNAP jurisdictions into a single declarative QF_LIA ProgramRuleSpec.
    """
    eff_size = max(1, hh_size)
    std_dim = f"hh_size:{min(6, eff_size)}"

    fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, jurisdiction, as_of_date, eff_size, as_of_recorded
    )
    if fpl_err or fpl_100 is None or fpl_cite is None:
        raise ValueError(fpl_err or f"No verified SNAP FPL authority for {jurisdiction}")

    max_allot, min_1_2, state_min, allot_cite = _resolve_snap_allotment_and_min_for_ir(
        repo,
        jurisdiction,
        as_of_date,
        eff_size,
        snap_allotment_region=snap_allotment_region,
        as_of_recorded=as_of_recorded,
    )

    req_specs = [
        ("earned_income_deduction_bps", "default"),
        ("benefit_reduction_rate_bps", "default"),
        ("standard_deduction_cents", std_dim),
        ("excess_shelter_cap_cents", "default"),
        ("snap_medical_deduction_floor_cents", "default"),
        ("snap_homeless_shelter_cap_cents", "default"),
    ]
    base_params, err = _require_params(repo, jurisdiction, as_of_date, req_specs, as_of_recorded)
    if err or base_params is None:
        raise ValueError(err or f"Missing SNAP parameters for {jurisdiction}")

    opt_res = repo.resolve_parameters(
        jurisdiction,
        as_of_date,
        [
            ("bbce_active", "default"),
            ("bbce_asset_limit_eliminated", "default"),
            ("bbce_asset_limit_cents", "default"),
            ("snap_asset_limit_cents", "elderly_or_disabled" if has_elderly_or_disabled else "general"),
            ("snap_gross_limit_bps", "tier:aged_disabled_or_dep_care"),
            ("snap_gross_limit_bps", "tier:earned_income"),
            ("snap_gross_limit_bps", "tier:general"),
            ("snap_gross_limit_bps", "default"),
            ("hcsua_cents", f"hh_size:{min(6, eff_size)}"),
            ("hcsua_cents", "default"),
            ("sua_electricity_cents", f"hh_size:{min(10, eff_size)}"),
            ("sua_electricity_cents", "default"),
            ("tua_cents", "default"),
        ],
        as_of_recorded,
    )

    default_gross_rec, g_err = resolve_snap_gross_limit_param(
        repo,
        jurisdiction,
        as_of_date,
        has_elderly_or_disabled=has_elderly_or_disabled,
        has_dependent_care=False,
        has_earned_income=False,
        has_ipv_or_sanction=has_ipv_or_sanction,
        as_of_recorded=as_of_recorded,
    )
    earned_gross_rec, _ = resolve_snap_gross_limit_param(
        repo,
        jurisdiction,
        as_of_date,
        has_elderly_or_disabled=has_elderly_or_disabled,
        has_dependent_care=False,
        has_earned_income=True,
        has_ipv_or_sanction=has_ipv_or_sanction,
        as_of_recorded=as_of_recorded,
    )
    depcare_gross_rec, _ = resolve_snap_gross_limit_param(
        repo,
        jurisdiction,
        as_of_date,
        has_elderly_or_disabled=has_elderly_or_disabled,
        has_dependent_care=True,
        has_earned_income=True,
        has_ipv_or_sanction=has_ipv_or_sanction,
        as_of_recorded=as_of_recorded,
    )
    if g_err or default_gross_rec is None:
        raise ValueError(g_err or f"Missing snap_gross_limit_bps for {jurisdiction}")

    gross_cite = default_gross_rec.citation
    g_base_bps = default_gross_rec.value_int
    g_earn_bps = earned_gross_rec.value_int if earned_gross_rec else g_base_bps
    g_dep_bps = depcare_gross_rec.value_int if depcare_gross_rec else g_earn_bps

    asset_elim = (
        opt_res[("bbce_asset_limit_eliminated", "default")].value_int
        if ("bbce_asset_limit_eliminated", "default") in opt_res and not has_ipv_or_sanction
        else 0
    )
    # Broad-based categorical eligibility (7 CFR 273.2(j)(2)): 1 where the jurisdiction runs it
    # and no member is disqualified. A household within the gross limit then meets no net
    # income or resource limit.
    bbce_on = (
        opt_res[("bbce_active", "default")].value_int
        if ("bbce_active", "default") in opt_res and not has_ipv_or_sanction
        else 0
    )
    fed_asset_key = (
        "snap_asset_limit_cents",
        "elderly_or_disabled" if has_elderly_or_disabled else "general",
    )
    fed_asset_lim = opt_res[fed_asset_key].value_int if fed_asset_key in opt_res else 300_000
    bbce_cond_asset = (
        opt_res[("bbce_asset_limit_cents", "default")].value_int
        if ("bbce_asset_limit_cents", "default") in opt_res and not has_ipv_or_sanction
        else 0
    )
    eff_asset_limit = max(fed_asset_lim, bbce_cond_asset)

    # Determine tight statutory upper bound for SUA when left as an open-world unknown
    if max_sua_upper_bound_cents is not None:
        sua_ub = max_sua_upper_bound_cents
    else:
        cand_suas = [
            opt_res[k].value_int
            for k in (
                ("hcsua_cents", f"hh_size:{min(6, eff_size)}"),
                ("hcsua_cents", "default"),
                ("sua_electricity_cents", f"hh_size:{min(10, eff_size)}"),
                ("sua_electricity_cents", "default"),
                ("tua_cents", "default"),
            )
            if k in opt_res
        ]
        sua_ub = max(cand_suas) if cand_suas else 120_000

    param_values: dict[tuple[str, str], int] = {
        ("fpl_100_monthly_cents", "resolved"): fpl_100,
        ("gross_bps_base", "resolved"): g_base_bps,
        ("gross_bps_earned", "resolved"): g_earn_bps,
        ("gross_bps_dep_care", "resolved"): g_dep_bps,
        ("earned_income_deduction_bps", "default"): base_params[
            ("earned_income_deduction_bps", "default")
        ].value_int,
        ("benefit_reduction_rate_bps", "default"): base_params[
            ("benefit_reduction_rate_bps", "default")
        ].value_int,
        ("standard_deduction_cents", std_dim): base_params[
            ("standard_deduction_cents", std_dim)
        ].value_int,
        ("excess_shelter_cap_cents", "default"): base_params[
            ("excess_shelter_cap_cents", "default")
        ].value_int,
        ("snap_medical_deduction_floor_cents", "default"): base_params[
            ("snap_medical_deduction_floor_cents", "default")
        ].value_int,
        ("snap_homeless_shelter_cap_cents", "default"): base_params[
            ("snap_homeless_shelter_cap_cents", "default")
        ].value_int,
        ("max_allotment_cents", "resolved"): max_allot,
        ("min_allotment_1_2_cents", "resolved"): min_1_2,
        ("state_min_allotment_cents", "resolved"): state_min,
        ("bbce_asset_limit_eliminated", "default"): asset_elim,
        ("effective_asset_limit_cents", "resolved"): eff_asset_limit,
        ("bbce_active", "resolved"): bbce_on,
    }

    # Declare bounded input variables
    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly countable gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly countable unearned income", controllable=False)
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly verified rent or mortgage", controllable=True, l1_weight=3)
    v_sua = VarRef("sua_cents", 0, sua_ub, "Applicable SNAP Standard Utility Allowance", controllable=False)
    v_med = VarRef("medical_cents", 0, 1_000_000, "Verified elderly/disabled monthly medical costs", controllable=True, l1_weight=3)
    v_dep = VarRef("dependent_care_cents", 0, 800_000, "Verified monthly out-of-pocket dependent care", controllable=True, l1_weight=3)
    v_cs = VarRef("child_support_cents", 0, 800_000, "Verified legally obligated child support paid", controllable=True, l1_weight=3)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Countable liquid and non-exempt resources", controllable=True, l1_weight=1)
    v_inet = VarRef("internet_fee_stripped_cents", 0, 50_000, "P.L. 119-21 sec. 10104 excluded internet fee", controllable=False)

    p_fpl = ParamRef("fpl_100_monthly_cents", "resolved")
    p_gb_base = ParamRef("gross_bps_base", "resolved")
    p_gb_earn = ParamRef("gross_bps_earned", "resolved")
    p_gb_dep = ParamRef("gross_bps_dep_care", "resolved")
    p_eid_bps = ParamRef("earned_income_deduction_bps", "default")
    p_brr_bps = ParamRef("benefit_reduction_rate_bps", "default")
    p_std_ded = ParamRef("standard_deduction_cents", std_dim)
    p_sh_cap = ParamRef("excess_shelter_cap_cents", "default")
    p_med_fl = ParamRef("snap_medical_deduction_floor_cents", "default")
    p_hl_cap = ParamRef("snap_homeless_shelter_cap_cents", "default")
    p_max_al = ParamRef("max_allotment_cents", "resolved")
    p_min_12 = ParamRef("min_allotment_1_2_cents", "resolved")
    p_st_min = ParamRef("state_min_allotment_cents", "resolved")
    p_ass_elim = ParamRef("bbce_asset_limit_eliminated", "default")
    p_ass_lim = ParamRef("effective_asset_limit_cents", "resolved")
    p_bbce = ParamRef("bbce_active", "resolved")

    eff_gb_expr: IntExpr = IteInt(
        CompareOp(">", v_dep, ConstInt(0)),
        p_gb_dep,
        IteInt(CompareOp(">", v_wages, ConstInt(0)), p_gb_earn, p_gb_base),
    )
    def tiered_gross_limit(floor_bps: int) -> IntExpr:
        # Each tier's limit, at least floor_bps; constants keep the expression linear.
        return IteInt(
            CompareOp(">", v_dep, ConstInt(0)),
            ConstInt((fpl_100 * max(g_dep_bps, floor_bps)) // 10_000),
            IteInt(
                CompareOp(">", v_wages, ConstInt(0)),
                ConstInt((fpl_100 * max(g_earn_bps, floor_bps)) // 10_000),
                ConstInt((fpl_100 * max(g_base_bps, floor_bps)) // 10_000),
            ),
        )

    # A higher BBCE gross limit that holds only with resources at or under the BBCE asset limit
    # (Texas and Nebraska for every household, Arkansas for an elderly or disabled one).
    raised_gross = resolve_snap_bbce_raised_gross_limit(
        repo,
        jurisdiction,
        as_of_date,
        has_elderly_or_disabled=has_elderly_or_disabled,
        has_ipv_or_sanction=has_ipv_or_sanction,
        as_of_recorded=as_of_recorded,
    )
    gross_lim_expr: IntExpr = (
        IteInt(
            CompareOp("<=", v_res, ConstInt(raised_gross[1].value_int)),
            tiered_gross_limit(raised_gross[0].value_int),
            tiered_gross_limit(0),
        )
        if raised_gross is not None
        else tiered_gross_limit(0)
    )
    _ = eff_gb_expr

    eid_val = param_values[("earned_income_deduction_bps", "default")]
    brr_val = param_values[("benefit_reduction_rate_bps", "default")]

    earned_ded_expr = FloorDivConst(scale_expr(eid_val, v_wages), 10_000)
    excess_med_expr: IntExpr = (
        MaxZero(sub_expr(v_med, p_med_fl)) if has_elderly_or_disabled else ConstInt(0)
    )
    adjusted_expr = MaxZero(
        LinearComb(
            (
                (1, v_wages),
                (-1, StepRef("earned_income_deduction")),
                (1, v_unearned),
                (-1, p_std_ded),
                (-1, StepRef("excess_medical_deduction")),
                (-1, v_dep),
                (-1, v_cs),
            )
        )
    )
    clean_rent_expr = MaxZero(sub_expr(v_rent, v_inet))
    total_shelter_expr = add_expr(StepRef("countable_rent"), v_sua)
    half_adj_expr = FloorDivConst(StepRef("adjusted_income"), 2)
    raw_excess_sh = MaxZero(sub_expr(StepRef("total_shelter"), half_adj_expr))
    capped_excess_sh: IntExpr = (
        raw_excess_sh if has_elderly_or_disabled else MinExpr(raw_excess_sh, p_sh_cap)
    )
    if is_homeless_with_shelter_costs:
        homeless_ded = MinExpr(StepRef("total_shelter"), p_hl_cap)
        excess_shelter_expr: IntExpr = IteInt(
            CompareOp(">", StepRef("total_shelter"), ConstInt(0)),
            MaxExpr(homeless_ded, capped_excess_sh),
            ConstInt(0),
        )
    else:
        excess_shelter_expr = capped_excess_sh

    net_income_expr = MaxZero(sub_expr(StepRef("adjusted_income"), StepRef("excess_shelter_deduction")))

    # Expected 30% household contribution rounded UP to whole dollars (in cents ending in 00)
    contrib_dollars = CeilDivConst(scale_expr(brr_val, StepRef("net_income")), 1_000_000)
    expected_contrib_expr: IntExpr = IteInt(
        CompareOp("<=", StepRef("net_income"), ConstInt(0)),
        ConstInt(0),
        scale_expr(100, contrib_dollars),
    )
    raw_allot_expr = MaxZero(sub_expr(p_max_al, StepRef("expected_contribution")))
    fed_allot_expr: IntExpr = (
        MaxExpr(raw_allot_expr, p_min_12) if eff_size <= 2 else raw_allot_expr
    )
    # State supplemental minimum benefit (e.g. NJ $95 under N.J.S.A. sec. 44:10-115) applies whenever
    # the household qualifies for a positive federal allotment (or 1-2 person minimum allotment).
    final_allot_expr: IntExpr = IteInt(
        CompareOp(">", fed_allot_expr, ConstInt(0)),
        MaxExpr(fed_allot_expr, p_st_min),
        ConstInt(0),
    )

    steps = (
        WorksheetStepSpec("gross_income", "Countable Monthly Gross Income", gross_cite, add_expr(v_wages, v_unearned)),
        WorksheetStepSpec("gross_limit", "Gross Monthly Income Ceiling", gross_cite, gross_lim_expr),
        WorksheetStepSpec("earned_income_deduction", "Earned Income Deduction (20%)", allot_cite, earned_ded_expr),
        WorksheetStepSpec("excess_medical_deduction", "Elderly/Disabled Excess Medical Deduction", "7 CFR sec. 273.9(d)(3)", excess_med_expr),
        WorksheetStepSpec("adjusted_income", "Adjusted Monthly Income", allot_cite, adjusted_expr),
        WorksheetStepSpec("countable_rent", "Countable Rent/Mortgage After Exclusions", allot_cite, clean_rent_expr),
        WorksheetStepSpec("total_shelter", "Total Countable Shelter & Utility Costs", allot_cite, total_shelter_expr),
        WorksheetStepSpec("excess_shelter_deduction", "Excess Shelter Deduction", allot_cite, excess_shelter_expr),
        WorksheetStepSpec("net_income", "Countable Monthly Net Income", allot_cite, net_income_expr),
        WorksheetStepSpec("net_limit", "Net Monthly Income Limit (100% FPL)", fpl_cite, p_fpl),
        WorksheetStepSpec("expected_contribution", "30% Household Contribution (Rounded Up)", allot_cite, expected_contrib_expr),
        WorksheetStepSpec("max_allotment", "Maximum Monthly Allotment", allot_cite, p_max_al),
        WorksheetStepSpec("monthly_allotment", "Monthly SNAP Allotment", allot_cite, final_allot_expr),
    )

    guards_list: list[NamedRuleGuard] = []
    # Within the broad-based categorical eligibility gross limit, the household is categorically
    # eligible, 7 CFR 273.2(j)(2); above it, an elderly or disabled household is judged under
    # the regular rules.
    categorical = AndExpr(
        (
            CompareOp("==", p_bbce, ConstInt(1)),
            CompareOp("<=", StepRef("gross_income"), StepRef("gross_limit")),
        )
    )
    # Asset guard: waived for a categorically eligible household where the jurisdiction has no
    # BBCE asset limit.
    guards_list.append(
        NamedRuleGuard(
            rule_id="SNAP_RESOURCE_LIMIT",
            citation="7 U.S.C. sec. 2014(g) & 7 CFR sec. 273.8",
            condition=OrExpr(
                (
                    AndExpr((CompareOp("==", p_ass_elim, ConstInt(1)), categorical)),
                    CompareOp("<=", v_res, p_ass_lim),
                )
            ),
            description=(
                "Countable resources must not exceed the SNAP or BBCE asset limit, unless the "
                "household is categorically eligible where there is no BBCE asset limit."
            ),
        )
    )
    if not has_elderly_or_disabled:
        guards_list.append(
            NamedRuleGuard(
                rule_id="SNAP_GROSS_INCOME_LIMIT",
                citation=gross_cite,
                condition=CompareOp("<=", StepRef("gross_income"), StepRef("gross_limit")),
                description="Non-elderly/disabled household gross income must not exceed gross limit.",
            )
        )
    guards_list.append(
        NamedRuleGuard(
            rule_id="SNAP_NET_INCOME_LIMIT",
            citation=f"{fpl_cite}; 7 CFR sec. 273.2(j)(2)(iii)(B)",
            condition=OrExpr(
                (categorical, CompareOp("<=", StepRef("net_income"), StepRef("net_limit")))
            ),
            description=(
                "Countable net monthly income must not exceed 100% FPL, unless the household is "
                "categorically eligible, for which no net income limit applies."
            ),
        )
    )
    guards_list.append(
        NamedRuleGuard(
            rule_id="SNAP_POSITIVE_ALLOTMENT_GATE",
            citation="7 CFR sec. 273.10(e)(2)(ii)",
            condition=CompareOp(">", StepRef("monthly_allotment"), ConstInt(0)),
            description="Calculated monthly SNAP allotment must be at least $1 (or 1-2p minimum).",
        )
    )

    spec = ProgramRuleSpec(
        program="SNAP",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_rent, v_sua, v_med, v_dep, v_cs, v_res, v_inet),
        parameters=(
            p_fpl,
            p_gb_base,
            p_gb_earn,
            p_gb_dep,
            p_eid_bps,
            p_brr_bps,
            p_std_ded,
            p_sh_cap,
            p_med_fl,
            p_hl_cap,
            p_max_al,
            p_min_12,
            p_st_min,
            p_ass_elim,
            p_ass_lim,
            p_bbce,
        ),
        steps=steps,
        guards=tuple(guards_list),
        monthly_benefit_expr=StepRef("monthly_allotment"),
        annual_benefit_expr=scale_expr(12, StepRef("monthly_allotment")),
        citations=(gross_cite, fpl_cite, allot_cite),
    )
    return spec, param_values


def build_medicaid_magi_rule_ir(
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
    Compiles 42 CFR secs. 435.119, 435.603, and 435.952 Adult / Parent-Caretaker MAGI Medicaid
    into a declarative QF_LIA ProgramRuleSpec (including irrelevant-expense & resource pruning).
    """
    from policy_system.decide_eligibility.rules.healthcare_ir import (
        resolve_effective_adult_medicaid_ceiling_cents,
    )

    eff_size = max(1, hh_size)
    ceiling, disregard, active_cat, cite, fpl_cite = resolve_effective_adult_medicaid_ceiling_cents(
        repo,
        jurisdiction,
        as_of_date,
        eff_size,
        adult_count=adult_count,
        has_dependent_child=has_dependent_child,
        as_of_recorded=as_of_recorded,
    )

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly taxable unearned income", controllable=False)
    v_pretax = VarRef("pretax_deductions_cents", 0, 150_000, "Monthly pre-tax 401(k)/HSA/cafeteria MAGI deductions", controllable=True, l1_weight=1)
    # Include shelter and asset variables in the domain to prove 42 CFR sec. 435.603(g) no-asset/no-shelter-test pruning!
    v_rent = VarRef("rent_cents", 0, 1_500_000, "Monthly rent (non-MAGI fact)", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 10_000_000, "Liquid assets (barred by 42 CFR sec. 435.603(g))", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("adult_magi_ceiling_cents", "resolved"): ceiling,
        ("magi_disregard_cents", "resolved"): disregard,
        ("has_eligible_adult_category", "resolved"): active_cat,
    }

    p_ceil = ParamRef("adult_magi_ceiling_cents", "resolved")
    p_dis = ParamRef("magi_disregard_cents", "resolved")
    p_cat = ParamRef("has_eligible_adult_category", "resolved")

    gross_magi = MaxZero(LinearComb(((1, v_wages), (1, v_unearned), (-1, v_pretax))))
    countable_magi = MaxZero(sub_expr(StepRef("magi_income"), p_dis))

    steps = (
        WorksheetStepSpec("magi_income", "Monthly MAGI Before Disregard", cite, gross_magi),
        WorksheetStepSpec("magi_disregard", "5% FPL Standard MAGI Disregard", cite, p_dis),
        WorksheetStepSpec("countable_magi_income", "Countable Monthly MAGI", cite, countable_magi),
        WorksheetStepSpec("adult_magi_limit", "Adult MAGI Medicaid Ceiling", cite, p_ceil),
    )

    guards = (
        NamedRuleGuard(
            rule_id="MEDICAID_ADULT_CATEGORY_GATE",
            citation=cite,
            condition=CompareOp(">=", p_cat, ConstInt(1)),
            description="Jurisdiction must cover the adult MAGI category (ACA expansion or TP 08 parent).",
        ),
        NamedRuleGuard(
            rule_id="MEDICAID_MAGI_INCOME_LIMIT",
            citation=cite,
            condition=CompareOp("<=", StepRef("countable_magi_income"), StepRef("adult_magi_limit")),
            description="Countable monthly MAGI must not exceed the jurisdiction Medicaid ceiling.",
        ),
    )

    spec = ProgramRuleSpec(
        program="Medicaid",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages, v_unearned, v_pretax, v_rent, v_res),
        parameters=(p_ceil, p_dis, p_cat),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=ConstInt(0),
        annual_benefit_expr=ConstInt(0),
        citations=(cite, fpl_cite, "42 CFR sec. 435.603(g)"),
    )
    return spec, param_values


def build_ssi_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    is_couple: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles Title XVI SSI + State SSP & territorial rules across all 61 jurisdictions into QF_LIA."""
    if jurisdiction != "us":
        from policy_system.decide_eligibility.rules.housing_and_work_ir import (
            build_ssi_with_state_ssp_rule_ir,
        )

        return build_ssi_with_state_ssp_rule_ir(
            repo,
            jurisdiction,
            as_of_date,
            is_couple=is_couple,
            as_of_recorded=as_of_recorded,
        )
    unit_dim = "couple" if is_couple else "individual"
    specs = [
        ("ssi_fbr_monthly_cents", unit_dim),
        ("ssi_resource_limit_cents", unit_dim),
        ("ssi_general_income_exclusion_cents", "default"),
        ("ssi_earned_income_exclusion_cents", "default"),
    ]
    params, err = _require_params(repo, jurisdiction, as_of_date, specs, as_of_recorded)
    if err or params is None:
        raise ValueError(err or f"Missing SSI parameters on {as_of_date}")

    fbr_rec = params[("ssi_fbr_monthly_cents", unit_dim)]
    res_rec = params[("ssi_resource_limit_cents", unit_dim)]
    gen_rec = params[("ssi_general_income_exclusion_cents", "default")]
    earn_rec = params[("ssi_earned_income_exclusion_cents", "default")]

    param_values: dict[tuple[str, str], int] = {
        ("ssi_fbr_monthly_cents", unit_dim): fbr_rec.value_int,
        ("ssi_resource_limit_cents", unit_dim): res_rec.value_int,
        ("ssi_general_income_exclusion_cents", "default"): gen_rec.value_int,
        ("ssi_earned_income_exclusion_cents", "default"): earn_rec.value_int,
    }

    v_cat = VarRef("is_aged_blind_or_disabled", 0, 1, "1 if aged 65+, blind, or disabled under Title XVI", controllable=False)
    v_wages = VarRef("wages_cents", 0, 1_000_000, "Monthly gross earned income", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 1_000_000, "Monthly non-means-tested unearned income", controllable=False)
    v_res = VarRef("countable_resources_cents", 0, 5_000_000, "Countable Title XVI resources", controllable=True, l1_weight=1)

    p_fbr = ParamRef("ssi_fbr_monthly_cents", unit_dim)
    p_rlim = ParamRef("ssi_resource_limit_cents", unit_dim)
    p_gen = ParamRef("ssi_general_income_exclusion_cents", "default")
    p_earn = ParamRef("ssi_earned_income_exclusion_cents", "default")

    countable_unearned, unused_gen, earned_after_excl, countable_earned, total_countable = (
        ssi_countable_income_exprs(v_wages, v_unearned, p_gen, p_earn)
    )
    ssi_benefit = MaxZero(sub_expr(p_fbr, StepRef("ssi_countable_income")))

    steps = (
        WorksheetStepSpec("countable_unearned", "Countable Unearned Income After $20 General Exclusion", gen_rec.citation, countable_unearned),
        WorksheetStepSpec("unused_general_exclusion", "Unused Portion of $20 General Exclusion", gen_rec.citation, unused_gen),
        WorksheetStepSpec("earned_after_65_exclusion", "Earned Income After $65 + Unused General Exclusion", earn_rec.citation, earned_after_excl),
        WorksheetStepSpec("countable_earned", "Countable Earned Income After 50% Disregard", "20 CFR sec. 416.1112(c)(7)", countable_earned),
        WorksheetStepSpec("ssi_countable_income", "Total Countable SSI Monthly Income", fbr_rec.citation, total_countable),
        WorksheetStepSpec("ssi_fbr", "SSI Federal Benefit Rate", fbr_rec.citation, p_fbr),
        WorksheetStepSpec("ssi_monthly_benefit", "Monthly Federal SSI Payment", fbr_rec.citation, ssi_benefit),
    )

    guards = (
        NamedRuleGuard(
            "SSI_CATEGORICAL_AGED_BLIND_DISABLED",
            "42 U.S.C. sec. 1382c(a)",
            CompareOp(">=", v_cat, ConstInt(1)),
            "Applicant must be age 65+, blind, or disabled.",
        ),
        NamedRuleGuard(
            "SSI_RESOURCE_LIMIT",
            res_rec.citation,
            CompareOp("<=", v_res, p_rlim),
            "Countable resources must not exceed $2,000 individual / $3,000 couple.",
        ),
        NamedRuleGuard(
            "SSI_POSITIVE_PAYMENT_GATE",
            fbr_rec.citation,
            CompareOp(">", StepRef("ssi_monthly_benefit"), ConstInt(0)),
            "Countable SSI income must be below the Federal Benefit Rate.",
        ),
    )

    spec = ProgramRuleSpec(
        program="SSI",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_cat, v_wages, v_unearned, v_res),
        parameters=(p_fbr, p_rlim, p_gen, p_earn),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=StepRef("ssi_monthly_benefit"),
        annual_benefit_expr=scale_expr(12, StepRef("ssi_monthly_benefit")),
        citations=(fbr_rec.citation, res_rec.citation, gen_rec.citation, earn_rec.citation),
    )
    return spec, param_values
