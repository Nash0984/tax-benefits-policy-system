from __future__ import annotations

from datetime import date, datetime

from policy_system.decide_eligibility.rules.evaluator import _require_params
from policy_system.decide_eligibility.rules.evaluator_params import (
    resolve_phl_wage_tax_year_rates_ppm,
)
from policy_system.decide_eligibility.rules.household_units import FilingStatus
from policy_system.decide_eligibility.rules.ir_ast import (
    AndExpr,
    BoolConst,
    BoolExpr,
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
    MaxZero,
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
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def build_pa_schedule_sp_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    num_dependents: int = 0,
    *,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles 72 P.S. sec. 7304 PA Schedule SP Tax Forgiveness (10-decile $250 ladder) into pure QF_LIA."""
    chain = repo.jurisdiction_chain(jurisdiction)
    if "pa" not in chain:
        raise ValueError(f"PA Schedule SP applies only in PA/PHL jurisdictions, got '{jurisdiction}'")
    table_dim = "married" if filing_status == "married_filing_jointly" else "unmarried"
    params, err = _require_params(
        repo,
        "pa",
        as_of_date,
        [
            ("pa_pit_rate_bps", "default"),
            ("pa_sp_base_100_cents", table_dim),
            ("pa_sp_dependent_add_cents", "default"),
            ("pa_sp_decile_step_cents", "default"),
        ],
        as_of_recorded,
    )
    if err or params is None:
        raise ValueError(err or "Missing PA Schedule SP parameters")

    pit_bps = params[("pa_pit_rate_bps", "default")].value_int
    base_100 = params[("pa_sp_base_100_cents", table_dim)].value_int
    dep_add = params[("pa_sp_dependent_add_cents", "default")].value_int
    step_250 = params[("pa_sp_decile_step_cents", "default")].value_int
    cite = params[("pa_sp_base_100_cents", table_dim)].citation
    pit_cite = params[("pa_pit_rate_bps", "default")].citation

    deps = max(0, num_dependents)
    lim_100 = base_100 + deps * dep_add
    lim_10 = lim_100 + 9 * step_250

    v_pa_taxable = VarRef("pa_taxable_income_cents", 0, 25_000_000, "PA taxable income in cents", controllable=True, l1_weight=2)
    v_sp_elig = VarRef("sp_eligibility_income_cents", 0, 25_000_000, "PA Schedule SP Line 11 eligibility income", controllable=True, l1_weight=2)

    param_values: dict[tuple[str, str], int] = {
        ("pa_sp_limit_100_cents", "resolved"): lim_100,
        ("pa_sp_limit_10_cents", "resolved"): lim_10,
    }
    p_l100 = ParamRef("pa_sp_limit_100_cents", "resolved")
    p_l10 = ParamRef("pa_sp_limit_10_cents", "resolved")

    elig_whole = scale_expr(100, FloorDivConst(add_expr(v_sp_elig, offset=50), 100))
    pa_gross_pit = scale_expr(
        100,
        FloorDivConst(add_expr(FloorDivConst(scale_expr(pit_bps, v_pa_taxable), 10_000), offset=50), 100),
    )

    # 10-step QF_LIA decile ladder for forgiveness_bps and forgiven_scaled = pa_gross_pit * forgiveness_bps
    bps_ladder: IntExpr = ConstInt(0)
    scaled_pit_ladder: IntExpr = ConstInt(0)
    for k in range(9, -1, -1):
        thresh_k = lim_100 + k * step_250
        rate_k = 10_000 - k * 1_000
        bps_ladder = IteInt(
            CompareOp("<=", StepRef("pa_sp_eligibility_income"), ConstInt(thresh_k)),
            ConstInt(rate_k),
            bps_ladder,
        )
        scaled_pit_ladder = IteInt(
            CompareOp("<=", StepRef("pa_sp_eligibility_income"), ConstInt(thresh_k)),
            scale_expr(rate_k, StepRef("pa_gross_pit")),
            scaled_pit_ladder,
        )

    forgiven_expr = scale_expr(
        100,
        FloorDivConst(add_expr(FloorDivConst(scaled_pit_ladder, 10_000), offset=50), 100),
    )

    steps = (
        WorksheetStepSpec("pa_sp_eligibility_income", "PA Schedule SP Line 11 Eligibility Income", cite, elig_whole),
        WorksheetStepSpec("pa_sp_100_threshold", f"100% Forgiveness Threshold ({table_dim.title()}, {deps} Deps)", cite, p_l100),
        WorksheetStepSpec("pa_sp_10_ceiling", "10% Forgiveness Maximum Ceiling", cite, p_l10),
        WorksheetStepSpec("pa_sp_forgiveness_bps", "Tax Forgiveness Percentage (Basis Points)", cite, bps_ladder),
        WorksheetStepSpec("pa_gross_pit", "Gross Pennsylvania Personal Income Tax (3.07%)", pit_cite, pa_gross_pit),
        WorksheetStepSpec("pa_sp_credit", "PA Schedule SP Tax Forgiveness Credit", cite, forgiven_expr),
    )
    guards = (
        NamedRuleGuard("PA_SP_ELIGIBILITY_CEILING", cite, CompareOp(">=", StepRef("pa_sp_forgiveness_bps"), ConstInt(1_000)), "Schedule SP eligibility income must not exceed the 10% forgiveness ceiling."),
    )
    spec = ProgramRuleSpec(
        program="PA Schedule SP Tax Forgiveness",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_pa_taxable, v_sp_elig),
        parameters=(p_l100, p_l10),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=FloorDivConst(StepRef("pa_sp_credit"), 12),
        annual_benefit_expr=StepRef("pa_sp_credit"),
        citations=tuple(sorted({cite, pit_cite})),
    )
    return spec, param_values


def build_pa_ptrr_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    has_qualifying_age_or_disability: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles PA-1000 Property Tax / Rent Rebate Program (53 P.S. sec. 6926.1301 et seq.) into QF_LIA."""
    chain = repo.jurisdiction_chain(jurisdiction)
    if "pa" not in chain:
        raise ValueError(f"PA-1000 PTRR applies only in PA/PHL jurisdictions, got '{jurisdiction}'")
    params, err = _require_params(
        repo,
        jurisdiction,
        as_of_date,
        [("pa1000_max_base_rebate_cents", "default"), ("pa1000_income_limit_cents", "default")],
        as_of_recorded,
    )
    if err or params is None:
        raise ValueError(err or "Missing PA-1000 parameters")

    max_rebate = params[("pa1000_max_base_rebate_cents", "default")].value_int
    inc_limit = params[("pa1000_income_limit_cents", "default")].value_int
    cite = params[("pa1000_max_base_rebate_cents", "default")].citation

    v_wages_yr = VarRef("annual_wages_cents", 0, 20_000_000, "Annual household wages", controllable=True, l1_weight=2)
    v_unearned_yr = VarRef("annual_unearned_cents", 0, 20_000_000, "Annual unearned/Social Security income (counted at 50%)", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("pa1000_age_or_disability_gate", "resolved"): 1 if has_qualifying_age_or_disability else 0,
        ("pa1000_income_limit_cents", "default"): inc_limit,
        ("pa1000_max_base_rebate_cents", "default"): max_rebate,
    }
    p_gate = ParamRef("pa1000_age_or_disability_gate", "resolved")
    p_lim = ParamRef("pa1000_income_limit_cents", "default")
    p_reb = ParamRef("pa1000_max_base_rebate_cents", "default")

    cnt_expr = add_expr(v_wages_yr, FloorDivConst(v_unearned_yr, 2))
    elig_cond = AndExpr((CompareOp(">=", p_gate, ConstInt(1)), CompareOp("<=", StepRef("pa1000_income"), p_lim)))
    reb_expr: IntExpr = IteInt(elig_cond, p_reb, ConstInt(0))

    steps = (
        WorksheetStepSpec("pa1000_income", "PA-1000 Countable Income (50% Social Security Excluded)", cite, cnt_expr),
        WorksheetStepSpec("pa1000_limit", "PA-1000 Income Ceiling", cite, p_lim),
        WorksheetStepSpec("pa1000_rebate", "PA-1000 Annual Rebate", cite, reb_expr),
    )
    guards = (
        NamedRuleGuard("PA1000_AGE_65_OR_DISABILITY_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Requires claimant age 65+ or adult with disabilities."),
        NamedRuleGuard("PA1000_INCOME_LIMIT", cite, CompareOp("<=", StepRef("pa1000_income"), p_lim), "Countable income must not exceed the PA-1000 ceiling."),
    )
    spec = ProgramRuleSpec(
        program="Pennsylvania Property Tax Rent Rebate Program",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages_yr, v_unearned_yr),
        parameters=(p_gate, p_lim, p_reb),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=FloorDivConst(StepRef("pa1000_rebate"), 12),
        annual_benefit_expr=StepRef("pa1000_rebate"),
        citations=(cite,),
    )
    return spec, param_values


def build_phl_wage_tax_refund_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    num_dependents: int = 0,
    *,
    is_phl_resident: bool = True,
    sp_override: bool | None = None,
    withheld_override_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles Philadelphia Income-Based Wage Tax Refund (Phila. Code sec. 19-1508; 1.50% rate) into QF_LIA."""
    chain = repo.jurisdiction_chain(jurisdiction)
    if "phl" not in chain:
        raise ValueError(f"Philadelphia Wage Tax Refund applies only in 'phl', got '{jurisdiction}'")
    res_dim = "resident" if is_phl_resident else "nonresident"
    params, err = _require_params(
        repo,
        "phl",
        as_of_date,
        [("phl_wage_tax_reduced_rate_bps", "default")],
        as_of_recorded,
    )
    year_rates = resolve_phl_wage_tax_year_rates_ppm(repo, as_of_date, res_dim, as_of_recorded)
    if err or params is None or year_rates is None:
        raise ValueError(err or "Missing Philadelphia Wage Tax parameters")

    # Half the year at the rate in force on January 1 and half at the July 1 rate, as the
    # screener does (evaluator_params.phl_wage_tax_withheld_cents).
    first_half_ppm, second_half_ppm, rate_cites = year_rates
    red_rec = params[("phl_wage_tax_reduced_rate_bps", "default")]
    red_bps = red_rec.value_int

    sp_spec, sp_params = build_pa_schedule_sp_rule_ir(
        repo, "pa", as_of_date, filing_status=filing_status, num_dependents=num_dependents, as_of_recorded=as_of_recorded
    )
    lim_10 = sp_params[("pa_sp_limit_10_cents", "resolved")]

    v_wages_yr = VarRef("annual_phl_wages_cents", 0, 25_000_000, "Annual Philadelphia subject wages", controllable=True, l1_weight=2)
    v_sp_elig = VarRef("sp_eligibility_income_cents", 0, 25_000_000, "PA Schedule SP Line 11 eligibility income", controllable=True, l1_weight=2)

    param_values: dict[tuple[str, str], int] = {
        ("pa_sp_limit_10_cents", "resolved"): lim_10,
    }
    p_l10 = ParamRef("pa_sp_limit_10_cents", "resolved")

    elig_whole = scale_expr(100, FloorDivConst(add_expr(v_sp_elig, offset=50), 100))
    if sp_override is True:
        sp_ok_cond: BoolExpr = BoolConst(True)
    elif sp_override is False:
        sp_ok_cond = BoolConst(False)
    else:
        sp_ok_cond = CompareOp("<=", StepRef("pa_sp_eligibility_income"), p_l10)

    withheld_expr: IntExpr = (
        ConstInt(max(0, withheld_override_cents))
        if withheld_override_cents is not None
        else FloorDivConst(
            add_expr(scale_expr(first_half_ppm + second_half_ppm, v_wages_yr), offset=1_000_000), 2_000_000
        )
    )
    disc_expr = FloorDivConst(add_expr(scale_expr(red_bps, v_wages_yr), offset=5_000), 10_000)
    refund_expr: IntExpr = IteInt(sp_ok_cond, MaxZero(sub_expr(StepRef("phl_withheld_wage_tax"), StepRef("phl_discounted_wage_tax"))), ConstInt(0))

    steps = (
        WorksheetStepSpec("pa_sp_eligibility_income", "PA Schedule SP Line 11 Eligibility Income", sp_spec.citations[0], elig_whole),
        WorksheetStepSpec("phl_subject_wages", "Annual Wages Subject to Philadelphia Wage Tax", rate_cites[-1], v_wages_yr),
        WorksheetStepSpec("phl_withheld_wage_tax", "Standard Philadelphia Wage Tax Withheld", "; ".join(rate_cites), withheld_expr),
        WorksheetStepSpec("phl_discounted_wage_tax", "Discounted 1.50% Income-Based Wage Tax", red_rec.citation, disc_expr),
        WorksheetStepSpec("phl_wage_tax_refund", "Refundable Wage Tax Above 1.50%", red_rec.citation, refund_expr),
    )
    guards = (
        NamedRuleGuard("PHL_WAGE_TAX_SP_GATE", red_rec.citation, sp_ok_cond, "Taxpayer must qualify for PA Schedule SP Tax Forgiveness."),
        NamedRuleGuard("PHL_WAGE_TAX_POSITIVE_REFUND", red_rec.citation, CompareOp(">", StepRef("phl_wage_tax_refund"), ConstInt(0)), "Withheld Philadelphia Wage Tax must exceed the 1.50% discounted liability."),
    )
    spec = ProgramRuleSpec(
        program="Philadelphia Wage Tax Refund",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_wages_yr, v_sp_elig),
        parameters=(p_l10,),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=FloorDivConst(StepRef("phl_wage_tax_refund"), 12),
        annual_benefit_expr=StepRef("phl_wage_tax_refund"),
        citations=tuple(sorted({*rate_cites, red_rec.citation, *sp_spec.citations})),
    )
    return spec, param_values


