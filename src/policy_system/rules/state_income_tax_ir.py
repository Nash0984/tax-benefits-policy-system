"""
Declarative QF_LIA Rule IR Compiler for State Individual Income Tax Schedules Across All 61 Jurisdictions:
  - Zero-wage-PIT states & territories (AK, FL, NV, NH, SD, TN, TX, WA, WY, GU, VI, AS, MP -> $0 tax)
  - Flat-tax states (AZ 2.5%, CO 4.4%, GA 5.19%, IA 3.8%, ID 5.3%, IL 4.95%, IN 2.95%, KY 3.5%,
    LA 3.0%, MI 4.25%, MS 4.0% >$10k, NC 3.99%, OH 2.75% >$26,050, PA 3.07%, UT 4.5% + 6% taxpayer credit)
  - Graduated multi-bracket states, DC, and Puerto Rico (AL, AR, CA, CT, DC, DE, HI, KS, MA, MD, ME,
    MN, MO, MT, ND, NE, NJ, NM, NY, OK, OR, PR, RI, SC Act 110, VA, VT, WI, WV)
  - Exact integer-cent pre-credit tax liability for capping nonrefundable State EITC (DE, MO, OH, SC, UT)
    and nonrefundable State Child Tax Credits (AZ, GA, ID, OK, UT).
"""

from __future__ import annotations

from datetime import date, datetime

from policy_system.persistence.repository import PolicyRepositoryProtocol, ResolvedParameters
from policy_system.rules.household_units import FilingStatus
from policy_system.rules.ir_ast import (
    AndExpr,
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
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


def _filing_dim(filing_status: FilingStatus) -> str:
    if filing_status == "married_filing_jointly":
        return "mfj"
    if filing_status == "head_of_household":
        return "hoh"
    return "single"


def build_state_pit_steps_and_expr(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    filing_status: FilingStatus = "single",
    num_dependents: int = 0,
    v_agi: VarRef,
    step_prefix: str = "state_pit",
    state_tax_liability_override_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[list[WorksheetStepSpec], StepRef, int, str]:
    """
    Emits pure QF_LIA worksheet steps computing regular state individual income tax liability before
    working-family credits (state EITC / state CTC) and returns:
      (steps, StepRef(f"{step_prefix}_net_tax_before_credits"), active_flag, citation).
    """
    net_step_id = f"{step_prefix}_net_tax_before_credits"
    if state_tax_liability_override_cents is not None:
        ov_cite = "Explicit State Return Tax Liability Override"
        steps = [
            WorksheetStepSpec(
                net_step_id,
                "State Individual Income Tax Liability Before Working-Family Credits (Override)",
                ov_cite,
                ConstInt(max(0, state_tax_liability_override_cents)),
            )
        ]
        return steps, StepRef(net_step_id), 1, ov_cite

    chain = repo.jurisdiction_chain(jurisdiction)
    state_jur = next((c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}), jurisdiction)
    fdim = _filing_dim(filing_status)

    base_keys: list[tuple[str, str]] = [
        ("state_pit_active_flag", "default"),
        ("state_pit_bracket_count", "default"),
        ("state_pit_std_deduction_cents", fdim),
        ("state_pit_personal_exemption_cents", "default"),
        ("state_pit_dependent_exemption_cents", "default"),
        ("state_pit_exemption_credit_cents", "default"),
    ]
    if state_jur == "ut":
        base_keys.extend(
            [
                ("ut_taxpayer_credit_rate_bps", "default"),
                ("ut_taxpayer_credit_phaseout_bps", "default"),
                ("ut_taxpayer_credit_phaseout_start_cents", fdim),
            ]
        )

    res = ResolvedParameters(
        repo.resolve_parameters(state_jur, as_of_date, base_keys, as_of_recorded),
        jurisdiction=state_jur,
        as_of=as_of_date,
    )
    act_rec = res.get(("state_pit_active_flag", "default"))
    act_flag = act_rec.value_int if act_rec is not None else 0
    brk_cnt = (
        res[("state_pit_bracket_count", "default")].value_int
        if ("state_pit_bracket_count", "default") in res
        else 0
    )
    cite = act_rec.citation if act_rec is not None else "State Individual Income Tax Schedule (2026)"

    if act_flag == 0 or brk_cnt <= 0:
        steps = [
            WorksheetStepSpec(
                f"{step_prefix}_taxable_income",
                f"{state_jur.upper()} State Taxable Income",
                cite,
                ConstInt(0),
            ),
            WorksheetStepSpec(
                net_step_id,
                f"{state_jur.upper()} State Income Tax Liability Before Credits",
                cite,
                ConstInt(0),
            ),
        ]
        return steps, StepRef(net_step_id), 0, cite

    brk_keys: list[tuple[str, str]] = []
    for b_idx in range(1, brk_cnt + 1):
        brk_keys.append(("state_pit_bracket_rate_bps", f"b{b_idx}"))
        brk_keys.append(("state_pit_bracket_upper_cents", f"{fdim}:b{b_idx}"))
    res.update(repo.resolve_parameters(state_jur, as_of_date, brk_keys, as_of_recorded))

    std_ded = (
        res[("state_pit_std_deduction_cents", fdim)].value_int
        if ("state_pit_std_deduction_cents", fdim) in res
        else 0
    )
    pex = (
        res[("state_pit_personal_exemption_cents", "default")].value_int
        if ("state_pit_personal_exemption_cents", "default") in res
        else 0
    )
    dex = (
        res[("state_pit_dependent_exemption_cents", "default")].value_int
        if ("state_pit_dependent_exemption_cents", "default") in res
        else 0
    )
    ex_cred = (
        res[("state_pit_exemption_credit_cents", "default")].value_int
        if ("state_pit_exemption_credit_cents", "default") in res
        else 0
    )

    num_filers = 2 if filing_status == "married_filing_jointly" else 1
    deps = max(0, num_dependents)
    total_deduction_cents = std_ded + num_filers * pex + deps * dex

    taxable_id = f"{step_prefix}_taxable_income"
    gross_id = f"{step_prefix}_gross_tax"
    taxable_expr: IntExpr = MaxZero(sub_expr(v_agi, ConstInt(total_deduction_cents)))

    steps = [
        WorksheetStepSpec(
            taxable_id,
            f"{state_jur.upper()} State Taxable Income After Deductions & Exemptions",
            cite,
            taxable_expr,
        )
    ]

    slice_terms: list[IntExpr] = []
    lower_c = 0
    for b_idx in range(1, brk_cnt + 1):
        rate_rec = res.get(("state_pit_bracket_rate_bps", f"b{b_idx}"))
        upper_rec = res.get(("state_pit_bracket_upper_cents", f"{fdim}:b{b_idx}"))
        rate_bps = rate_rec.value_int if rate_rec is not None else 0
        upper_c = upper_rec.value_int if upper_rec is not None else None

        if rate_bps > 0:
            above_low = MaxZero(sub_expr(StepRef(taxable_id), ConstInt(lower_c)))
            if upper_c is not None:
                width_c = max(0, upper_c - lower_c)
                slice_expr: IntExpr = MinExpr(ConstInt(width_c), above_low)
            else:
                slice_expr = above_low
            slice_terms.append(FloorDivConst(scale_expr(rate_bps, slice_expr), 10_000))

        if upper_c is not None:
            lower_c = upper_c

    if not slice_terms:
        gross_expr: IntExpr = ConstInt(0)
    elif len(slice_terms) == 1:
        gross_expr = slice_terms[0]
    else:
        gross_expr = add_expr(*slice_terms)

    steps.append(
        WorksheetStepSpec(
            gross_id,
            f"{state_jur.upper()} Gross Bracket Tax Before Personal Credits",
            cite,
            gross_expr,
        )
    )

    # Personal / exemption tax credits & Utah sec. 59-10-1018 6% Taxpayer Tax Credit
    if state_jur == "ut":
        fed_res = repo.resolve_parameters(
            "us",
            as_of_date,
            [("std_deduction_cents", filing_status)],
            as_of_recorded,
        )
        default_fed_std = (
            3_220_000
            if filing_status == "married_filing_jointly"
            else (2_415_000 if filing_status == "head_of_household" else 1_610_000)
        )
        fed_std = (
            fed_res[("std_deduction_cents", filing_status)].value_int
            if ("std_deduction_cents", filing_status) in fed_res
            else default_fed_std
        )
        ut_rate_bps = (
            res[("ut_taxpayer_credit_rate_bps", "default")].value_int
            if ("ut_taxpayer_credit_rate_bps", "default") in res
            else 600
        )
        ut_po_bps = (
            res[("ut_taxpayer_credit_phaseout_bps", "default")].value_int
            if ("ut_taxpayer_credit_phaseout_bps", "default") in res
            else 130
        )
        ut_po_start = (
            res[("ut_taxpayer_credit_phaseout_start_cents", fdim)].value_int
            if ("ut_taxpayer_credit_phaseout_start_cents", fdim) in res
            else (3_411_600 if fdim == "mfj" else (2_558_700 if fdim == "hoh" else 1_705_800))
        )
        base_ut_cred = (fed_std * ut_rate_bps) // 10_000
        ut_po_expr = FloorDivConst(scale_expr(ut_po_bps, MaxZero(sub_expr(v_agi, ConstInt(ut_po_start)))), 10_000)
        ut_cred_id = f"{step_prefix}_ut_taxpayer_credit"
        steps.append(
            WorksheetStepSpec(
                ut_cred_id,
                "Utah Sec. 59-10-1018 Taxpayer Tax Credit (6% Fed Std Deduction Less 1.3% Phase-Out)",
                "Utah Code Ann. sec. 59-10-1018",
                MaxZero(sub_expr(ConstInt(base_ut_cred), ut_po_expr)),
            )
        )
        net_expr: IntExpr = MaxZero(sub_expr(StepRef(gross_id), StepRef(ut_cred_id)))
    elif ex_cred > 0:
        tot_ex_cred = (num_filers + deps) * ex_cred
        cred_id = f"{step_prefix}_personal_exemption_credit"
        steps.append(
            WorksheetStepSpec(
                cred_id,
                f"{state_jur.upper()} Personal & Dependent Exemption Tax Credit",
                cite,
                ConstInt(tot_ex_cred),
            )
        )
        net_expr = MaxZero(sub_expr(StepRef(gross_id), StepRef(cred_id)))
    else:
        net_expr = StepRef(gross_id)

    steps.append(
        WorksheetStepSpec(
            net_step_id,
            f"{state_jur.upper()} Net State Income Tax Liability Before Working-Family Credits",
            cite,
            net_expr,
        )
    )
    return steps, StepRef(net_step_id), 1, cite


def build_state_income_tax_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    *,
    num_dependents: int = 0,
    state_tax_liability_override_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles a standalone 61-jurisdiction State Individual Income Tax QF_LIA ProgramRuleSpec
    evaluating regular pre-credit state income tax liability across all brackets, deductions,
    exemptions, and statutory personal tax credits.
    """
    v_agi = VarRef(
        "annual_agi_cents",
        0,
        50_000_000,
        "Annual Adjusted Gross Income in cents",
        controllable=True,
        l1_weight=2,
    )
    pit_steps, net_ref, act_flag, cite = build_state_pit_steps_and_expr(
        repo,
        jurisdiction,
        as_of_date,
        filing_status=filing_status,
        num_dependents=num_dependents,
        v_agi=v_agi,
        step_prefix="state_pit",
        state_tax_liability_override_cents=state_tax_liability_override_cents,
        as_of_recorded=as_of_recorded,
    )
    param_values: dict[tuple[str, str], int] = {
        ("state_pit_active_gate", "resolved"): act_flag,
    }
    p_act = ParamRef("state_pit_active_gate", "resolved")

    final_yr: IntExpr = IteInt(CompareOp(">=", p_act, ConstInt(1)), net_ref, ConstInt(0))
    mo_eq = FloorDivConst(StepRef("state_pit_annual_liability"), 12)
    all_steps = (
        *pit_steps,
        WorksheetStepSpec("state_pit_annual_liability", "Annual State Individual Income Tax Liability", cite, final_yr),
        WorksheetStepSpec("state_pit_monthly_equivalent", "Monthly Equivalent State Income Tax", cite, mo_eq),
    )
    guards = (
        NamedRuleGuard(
            "STATE_PIT_ACTIVE_JURISDICTION_GATE",
            cite,
            CompareOp(">=", p_act, ConstInt(1)),
            "Jurisdiction must levy a state individual wage income tax.",
        ),
        NamedRuleGuard(
            "STATE_PIT_POSITIVE_LIABILITY_GATE",
            cite,
            AndExpr((CompareOp(">=", p_act, ConstInt(1)), CompareOp(">", StepRef("state_pit_annual_liability"), ConstInt(0)))),
            "Taxable income after standard deductions, exemptions, and personal credits produces positive state tax.",
        ),
    )
    spec = ProgramRuleSpec(
        program="State Individual Income Tax",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_agi,),
        parameters=(p_act,),
        steps=all_steps,
        guards=guards,
        monthly_benefit_expr=StepRef("state_pit_monthly_equivalent"),
        annual_benefit_expr=StepRef("state_pit_annual_liability"),
        citations=(cite,),
    )
    return spec, param_values
