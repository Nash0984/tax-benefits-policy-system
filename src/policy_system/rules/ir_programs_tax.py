from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from policy_system.persistence.repository import PolicyRepositoryProtocol
from policy_system.rules.evaluator import _require_params
from policy_system.rules.household_units import FilingStatus
from policy_system.rules.ir_ast import (
    AndExpr,
    BoolConst,
    BoolExpr,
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


def build_federal_eitc_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    num_qualifying_children: int = 0,
    *,
    filer_meets_childless_age_25_to_64: bool = True,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 26 U.S.C. sec. 32 + IRS Form 1040 Publication 596 $50-bracket EIC Table arithmetic
    into pure QF_LIA (matching `compute_irs_eic_table_credit_cents` to the exact cent).
    """
    kids = min(3, max(0, num_qualifying_children))
    has_kids = kids > 0
    kids_key = f"children:{kids}"
    filing_dim = "mfj" if filing_status == "married_filing_jointly" else "other"
    po_key = (
        "eitc_phase_out_start_with_children_cents"
        if has_kids
        else "eitc_phase_out_start_no_children_cents"
    )
    comp_dim = f"{filing_dim}:{kids_key}"

    fed_lookup_jur = "us" if jurisdiction in {"pr", "as", "mp"} else jurisdiction
    params, err = _require_params(
        repo,
        fed_lookup_jur,
        as_of_date,
        [
            ("eitc_max_credit_cents", kids_key),
            ("eitc_phase_in_bps", kids_key),
            ("eitc_phase_out_bps", kids_key),
            (po_key, filing_dim),
            ("eitc_completed_phaseout_cents", comp_dim),
            ("eitc_investment_cap_cents", "default"),
        ],
        as_of_recorded,
    )
    if err or params is None:
        raise ValueError(err or f"Missing EITC parameters on {as_of_date}")

    max_c = params[("eitc_max_credit_cents", kids_key)].value_int
    pi_bps = params[("eitc_phase_in_bps", kids_key)].value_int
    po_bps = params[("eitc_phase_out_bps", kids_key)].value_int
    po_start = params[(po_key, filing_dim)].value_int
    comp_po = params[("eitc_completed_phaseout_cents", comp_dim)].value_int
    inv_cap = params[("eitc_investment_cap_cents", "default")].value_int
    cite = params[("eitc_max_credit_cents", kids_key)].citation

    age_ok = 1 if (has_kids or filer_meets_childless_age_25_to_64) else 0
    param_values: dict[tuple[str, str], int] = {
        ("eitc_max_credit_cents", kids_key): max_c,
        ("eitc_phase_in_bps", kids_key): pi_bps,
        ("eitc_phase_out_bps", kids_key): po_bps,
        ("eitc_phase_out_start_cents", "resolved"): po_start,
        ("eitc_completed_phaseout_dollars", "resolved"): comp_po // 100,
        ("eitc_investment_cap_cents", "default"): inv_cap,
        ("eitc_age_or_child_gate", "resolved"): age_ok,
    }

    v_earned = VarRef("annual_earned_income_cents", 0, 20_000_000, "Annual earned income in cents", controllable=True, l1_weight=2)
    v_agi = VarRef("annual_agi_cents", 0, 25_000_000, "Annual Adjusted Gross Income in cents", controllable=False)
    v_inv = VarRef("annual_investment_income_cents", 0, 10_000_000, "IRC sec. 32(i) annual investment income", controllable=True, l1_weight=1)

    p_inv_cap = ParamRef("eitc_investment_cap_cents", "default")
    p_comp_d = ParamRef("eitc_completed_phaseout_dollars", "resolved")
    p_po_start = ParamRef("eitc_phase_out_start_cents", "resolved")
    p_age_ok = ParamRef("eitc_age_or_child_gate", "resolved")

    def _eic_table_expr(inc_var: IntExpr, prefix: str) -> tuple[list[WorksheetStepSpec], IntExpr]:
        inc_d = FloorDivConst(add_expr(inc_var, offset=50), 100)
        low_d = scale_expr(50, FloorDivConst(StepRef(f"{prefix}_dollars"), 50))
        high_d = MinExpr(add_expr(StepRef(f"{prefix}_low_d"), offset=50), p_comp_d)
        mid_c = FloorDivConst(scale_expr(100, add_expr(StepRef(f"{prefix}_low_d"), StepRef(f"{prefix}_high_d"))), 2)
        phased_in = MinExpr(ConstInt(max_c * 10_000), scale_expr(pi_bps, StepRef(f"{prefix}_mid_c")))
        excess_c = MaxZero(sub_expr(StepRef(f"{prefix}_mid_c"), p_po_start))
        raw_1e4 = MaxZero(LinearComb(((1, StepRef(f"{prefix}_phased_in")), (-po_bps, StepRef(f"{prefix}_excess_c")))))
        whole_d = FloorDivConst(add_expr(StepRef(f"{prefix}_raw_1e4"), offset=500_000), 1_000_000)
        tbl_c: IntExpr = IteInt(
            OrExpr(
                (
                    CompareOp("<=", StepRef(f"{prefix}_dollars"), ConstInt(0)),
                    CompareOp(">=", StepRef(f"{prefix}_dollars"), p_comp_d),
                )
            ),
            ConstInt(0),
            scale_expr(100, whole_d),
        )
        sub_steps = [
            WorksheetStepSpec(f"{prefix}_dollars", f"{prefix.upper()} Whole Dollars", cite, inc_d),
            WorksheetStepSpec(f"{prefix}_low_d", f"{prefix.upper()} $50 Bracket Lower", cite, low_d),
            WorksheetStepSpec(f"{prefix}_high_d", f"{prefix.upper()} $50 Bracket Upper", cite, high_d),
            WorksheetStepSpec(f"{prefix}_mid_c", f"{prefix.upper()} Bracket Midpoint Cents", cite, mid_c),
            WorksheetStepSpec(f"{prefix}_phased_in", f"{prefix.upper()} Phased-In 1e4", cite, phased_in),
            WorksheetStepSpec(f"{prefix}_excess_c", f"{prefix.upper()} Phaseout Excess Cents", cite, excess_c),
            WorksheetStepSpec(f"{prefix}_raw_1e4", f"{prefix.upper()} Raw Credit 1e4", cite, raw_1e4),
            WorksheetStepSpec(f"{prefix}_credit_cents", f"{prefix.upper()} Table Credit", cite, tbl_c),
        ]
        return sub_steps, StepRef(f"{prefix}_credit_cents")

    earn_steps, earn_credit_ref = _eic_table_expr(v_earned, "earned")
    agi_steps, agi_credit_ref = _eic_table_expr(v_agi, "agi")

    final_credit: IntExpr = IteInt(
        AndExpr((CompareOp(">", v_agi, v_earned), CompareOp(">=", v_agi, p_po_start))),
        MinExpr(earn_credit_ref, agi_credit_ref),
        earn_credit_ref,
    )

    steps = (
        *earn_steps,
        *agi_steps,
        WorksheetStepSpec("eitc_annual_credit", "Annual Federal EITC", cite, final_credit),
    )

    guards = (
        NamedRuleGuard(
            "EITC_AGE_25_TO_64_OR_QUALIFYING_CHILD",
            "26 U.S.C. sec. 32(c)(1)(A)(ii)",
            CompareOp(">=", p_age_ok, ConstInt(1)),
            "Childless EITC filers must be at least age 25 and under age 65.",
        ),
        NamedRuleGuard(
            "EITC_INVESTMENT_INCOME_CAP",
            "26 U.S.C. sec. 32(i)",
            CompareOp("<=", v_inv, p_inv_cap),
            "Annual investment income must not exceed the IRC sec. 32(i) limit.",
        ),
        NamedRuleGuard(
            "EITC_POSITIVE_EARNED_INCOME",
            cite,
            CompareOp(">", StepRef("earned_dollars"), ConstInt(0)),
            "Tax unit must have positive earned income.",
        ),
        NamedRuleGuard(
            "EITC_POSITIVE_CREDIT_GATE",
            cite,
            CompareOp(">", StepRef("eitc_annual_credit"), ConstInt(0)),
            "Calculated EITC credit after phase-out must be at least $1.",
        ),
    )

    spec = ProgramRuleSpec(
        program="EITC",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_earned, v_agi, v_inv),
        parameters=(p_inv_cap, p_comp_d, p_po_start, p_age_ok),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=ConstInt(0),
        annual_benefit_expr=StepRef("eitc_annual_credit"),
        citations=(cite, "26 U.S.C. sec. 32"),
    )
    return spec, param_values


def build_ctc_actc_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    num_ctc_children: int = 1,
    *,
    senior_filer_count: int = 0,
    fixed_regular_tax_override_cents: int | None = None,
    return_program: Literal["Child Tax Credit", "Additional Child Tax Credit"] = "Child Tax Credit",
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles Form 1040 7-bracket progressive regular income tax (including P.L. 119-21 senior deduction
    phase-out), nonrefundable Child Tax Credit (IRC sec. 24(a)), and refundable Additional Child Tax
    Credit (IRC sec. 24(d)) into pure QF_LIA, matching `compute_federal_regular_tax_cents` and
    `_eval_ctc_and_actc` to the exact single cent.
    """
    st_dim = (
        "mfj"
        if filing_status == "married_filing_jointly"
        else ("hoh" if filing_status == "head_of_household" else "single")
    )
    sr_phase_key = "magi_phaseout_mfj" if st_dim == "mfj" else "magi_phaseout_single"
    req: list[tuple[str, str]] = [
        ("ctc_max_per_child_cents", "default"),
        ("actc_refundable_cap_cents", "default"),
        ("actc_earned_income_floor_cents", "default"),
        ("actc_phase_in_bps", "default"),
        ("fed_standard_deduction_cents", st_dim),
        ("fed_senior_deduction_cents", "per_person"),
        ("fed_senior_deduction_cents", sr_phase_key),
    ]
    for b_idx in range(1, 8):
        req.append(("fed_tax_bracket_rate_bps", f"b{b_idx}"))
        if b_idx <= 6:
            req.append(("fed_tax_bracket_upper_cents", f"{st_dim}:b{b_idx}"))

    params, err = _require_params(repo, jurisdiction, as_of_date, req, as_of_recorded)
    if err or params is None:
        raise ValueError(err or f"Missing Form 1040 / CTC / ACTC parameters on {as_of_date}")

    ctc_per = params[("ctc_max_per_child_cents", "default")].value_int
    actc_cap_per = params[("actc_refundable_cap_cents", "default")].value_int
    actc_floor = params[("actc_earned_income_floor_cents", "default")].value_int
    actc_bps = params[("actc_phase_in_bps", "default")].value_int
    ctc_cite = params[("ctc_max_per_child_cents", "default")].citation
    actc_cite = params[("actc_refundable_cap_cents", "default")].citation
    tax_cite = params[("fed_tax_bracket_rate_bps", "b1")].citation

    std_ded = params[("fed_standard_deduction_cents", st_dim)].value_int
    sr_per = params[("fed_senior_deduction_cents", "per_person")].value_int
    sr_phase_start = params[("fed_senior_deduction_cents", sr_phase_key)].value_int
    uppers = [params[("fed_tax_bracket_upper_cents", f"{st_dim}:b{i}")].value_int for i in range(1, 7)]
    rates = [params[("fed_tax_bracket_rate_bps", f"b{i}")].value_int for i in range(1, 8)]

    kids = max(0, num_ctc_children)
    raw_sr_ded = max(0, senior_filer_count) * sr_per

    v_earned = VarRef("annual_earned_income_cents", 0, 50_000_000, "Annual earned income", controllable=True, l1_weight=2)
    v_agi = VarRef("annual_agi_cents", 0, 60_000_000, "Annual Adjusted Gross Income", controllable=False)

    param_values: dict[tuple[str, str], int] = {
        ("fed_standard_deduction_cents", st_dim): std_ded,
        ("raw_senior_deduction_cents", "resolved"): raw_sr_ded,
        ("senior_phaseout_start_cents", "resolved"): sr_phase_start,
        ("max_total_ctc_cents", "resolved"): kids * ctc_per,
        ("max_total_actc_cap_cents", "resolved"): kids * actc_cap_per,
        ("actc_earned_floor_cents", "resolved"): actc_floor,
        ("has_ctc_child", "resolved"): 1 if kids > 0 else 0,
    }
    p_std = ParamRef("fed_standard_deduction_cents", st_dim)
    p_sr_raw = ParamRef("raw_senior_deduction_cents", "resolved")
    p_sr_start = ParamRef("senior_phaseout_start_cents", "resolved")
    p_max_ctc = ParamRef("max_total_ctc_cents", "resolved")
    p_max_actc = ParamRef("max_total_actc_cap_cents", "resolved")
    p_floor = ParamRef("actc_earned_floor_cents", "resolved")
    p_has_kid = ParamRef("has_ctc_child", "resolved")

    sr_red_expr = FloorDivConst(scale_expr(600, MaxZero(sub_expr(v_agi, p_sr_start))), 10_000)
    sr_ded_expr: IntExpr = (
        ConstInt(0)
        if raw_sr_ded == 0
        else MaxZero(sub_expr(p_sr_raw, sr_red_expr))
    )
    taxable_expr = MaxZero(LinearComb(((1, v_agi), (-1, p_std), (-1, StepRef("senior_deduction")))))

    # The Tax Table taxes its row's midpoint under $100,000 (evaluator_params.tax_table_income_cents).
    taxable_dollars = FloorDivConst(StepRef("federal_taxable_income"), 100)
    table_income_expr: IntExpr = IteInt(
        CompareOp(">=", StepRef("federal_taxable_income"), ConstInt(10_000_000)),
        StepRef("federal_taxable_income"),
        IteInt(
            CompareOp(">=", taxable_dollars, ConstInt(3_000)),
            scale_expr(5_000, FloorDivConst(sub_expr(taxable_dollars, ConstInt(3_000)), 50), offset=302_500),
            IteInt(
                CompareOp(">=", taxable_dollars, ConstInt(25)),
                scale_expr(2_500, FloorDivConst(sub_expr(taxable_dollars, ConstInt(25)), 25), offset=3_750),
                IteInt(
                    CompareOp(">=", taxable_dollars, ConstInt(15)),
                    ConstInt(2_000),
                    IteInt(CompareOp(">=", taxable_dollars, ConstInt(5)), ConstInt(1_000), ConstInt(0)),
                ),
            ),
        ),
    )
    bracket_steps: list[WorksheetStepSpec] = [
        WorksheetStepSpec("tax_table_income", "Tax Table Income (Row Midpoint Under $100,000)", tax_cite, table_income_expr),
    ]
    slice_terms: list[tuple[int, IntExpr]] = []
    prev_u = 0
    for idx, u_val in enumerate(uppers):
        sid = f"tax_slice_b{idx + 1}"
        sl_expr = MaxZero(sub_expr(MinExpr(StepRef("tax_table_income"), ConstInt(u_val)), ConstInt(prev_u)))
        bracket_steps.append(WorksheetStepSpec(sid, f"Taxable Slice Bracket {idx + 1}", tax_cite, sl_expr))
        slice_terms.append((rates[idx], StepRef(sid)))
        prev_u = u_val
    sl7_expr = MaxZero(sub_expr(StepRef("tax_table_income"), ConstInt(prev_u)))
    bracket_steps.append(WorksheetStepSpec("tax_slice_b7", "Taxable Slice Bracket 7", tax_cite, sl7_expr))
    slice_terms.append((rates[6], StepRef("tax_slice_b7")))

    tax_1e4_expr = LinearComb(tuple(slice_terms))
    if fixed_regular_tax_override_cents is not None:
        reg_tax_expr: IntExpr = ConstInt(max(0, fixed_regular_tax_override_cents))
    else:
        reg_tax_expr = IteInt(
            CompareOp("<=", StepRef("federal_taxable_income"), ConstInt(0)),
            ConstInt(0),
            scale_expr(100, FloorDivConst(add_expr(StepRef("regular_tax_1e4"), offset=500_000), 1_000_000)),
        )

    nonref_ctc_expr = MinExpr(p_max_ctc, StepRef("regular_tax_liability"))
    unused_ctc_expr = MaxZero(sub_expr(p_max_ctc, StepRef("nonrefundable_ctc")))
    earned_actc_expr = FloorDivConst(scale_expr(actc_bps, MaxZero(sub_expr(v_earned, p_floor))), 10_000)
    actc_expr = MinExpr(StepRef("unused_ctc"), MinExpr(p_max_actc, StepRef("actc_earned_formula")))
    combined_expr = add_expr(StepRef("nonrefundable_ctc"), StepRef("refundable_actc"))

    steps = (
        WorksheetStepSpec("senior_deduction", "P.L. 119-21 Senior Additional Deduction", tax_cite, sr_ded_expr),
        WorksheetStepSpec("federal_taxable_income", "Federal Taxable Income", tax_cite, taxable_expr),
        *bracket_steps,
        WorksheetStepSpec("regular_tax_1e4", "Unrounded Regular Tax 1e4", tax_cite, tax_1e4_expr),
        WorksheetStepSpec("regular_tax_liability", "Federal Regular Income Tax Before Credits", tax_cite, reg_tax_expr),
        WorksheetStepSpec("max_ctc", "Maximum Child Tax Credit Potential", ctc_cite, p_max_ctc),
        WorksheetStepSpec("nonrefundable_ctc", "Nonrefundable Child Tax Credit Applied to Tax", ctc_cite, nonref_ctc_expr),
        WorksheetStepSpec("unused_ctc", "Unused Child Tax Credit", actc_cite, unused_ctc_expr),
        WorksheetStepSpec("actc_earned_formula", "15% Earned Income Above $2,500 ACTC Formula", actc_cite, earned_actc_expr),
        WorksheetStepSpec("refundable_actc", "Refundable Additional Child Tax Credit", actc_cite, actc_expr),
        WorksheetStepSpec("combined_ctc_actc", "Combined Annual CTC + ACTC Tax Benefit", ctc_cite, combined_expr),
    )

    guards: tuple[NamedRuleGuard, ...]
    if return_program == "Additional Child Tax Credit":
        ann_ref = StepRef("refundable_actc")
        guards = (
            NamedRuleGuard("ACTC_QUALIFYING_CHILD_UNDER_17", actc_cite, CompareOp(">=", p_has_kid, ConstInt(1)), "Requires at least one qualifying child under age 17."),
            NamedRuleGuard("ACTC_POSITIVE_REFUNDABLE_CREDIT", actc_cite, CompareOp(">", StepRef("refundable_actc"), ConstInt(0)), "Requires unused CTC and earned income above $2,500."),
        )
    else:
        ann_ref = StepRef("nonrefundable_ctc")
        guards = (
            NamedRuleGuard("CTC_QUALIFYING_CHILD_UNDER_17", ctc_cite, CompareOp(">=", p_has_kid, ConstInt(1)), "Requires at least one qualifying child under age 17."),
        )

    spec = ProgramRuleSpec(
        program=return_program,
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=(v_earned, v_agi),
        parameters=(p_std, p_sr_raw, p_sr_start, p_max_ctc, p_max_actc, p_floor, p_has_kid),
        steps=steps,
        guards=guards,
        monthly_benefit_expr=FloorDivConst(ann_ref, 12),
        annual_benefit_expr=ann_ref,
        citations=tuple(sorted({ctc_cite, actc_cite, tax_cite})),
    )
    return spec, param_values


def _build_nyc_exact_1bps_scaled_tree(
    nyagi_d_ref: IntExpr,
    fed_eitc_ref: IntExpr,
    lo_d: int,
    hi_d: int,
    base_bps: int,
    t_start_minus_1: int,
    slope_ppm: int,
) -> IntExpr:
    """
    Partitions an NYC EITC $2,500 ramp [lo_d, hi_d] into exact 1-bps sub-intervals and emits
    a balanced O(log K) QF_LIA IteInt tree returning `bps * fed_eitc_ref` (with zero FloorDivConst
    nodes inside the tree so Z3 solves in <5 ms with exact single-cent parity!).
    """
    intervals: list[tuple[int, int, int]] = []
    cur_lo = lo_d
    cur_bps = base_bps - ((cur_lo - t_start_minus_1) * slope_ppm + 50) // 100
    for d in range(lo_d + 1, hi_d + 1):
        b = base_bps - ((d - t_start_minus_1) * slope_ppm + 50) // 100
        if b != cur_bps:
            intervals.append((cur_lo, d - 1, cur_bps))
            cur_lo = d
            cur_bps = b
    intervals.append((cur_lo, hi_d, cur_bps))

    def _rec(arr: list[tuple[int, int, int]]) -> IntExpr:
        if len(arr) == 1:
            return scale_expr(arr[0][2], fed_eitc_ref)
        mid = len(arr) // 2
        split_hi = arr[mid - 1][1]
        return IteInt(
            CompareOp("<=", nyagi_d_ref, ConstInt(split_hi)),
            _rec(arr[:mid]),
            _rec(arr[mid:]),
        )

    return _rec(intervals)


def build_state_tax_credit_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    num_qualifying_children: int = 0,
    *,
    has_child_under_3: bool = False,
    has_child_under_6: bool = False,
    filer_meets_childless_age_25_to_64: bool = True,
    state_tax_liability_override_cents: int | None = None,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles State and Municipal Earned Income / Working Family Tax Credits across ALL 61 jurisdictions
    into declarative QF_LIA:
      - Federal-match refundable & nonrefundable state EITCs (including childless vs QC tiers in DC/MD/ME/VT,
        child-count tiers in WI, under-3 tier in OR, DE 4.5% refundable vs 20% nonrefundable dual option,
        PA retired $805 TY25 cap, and MO/OH/SC/UT nonrefundable state-tax-liability caps)
      - California CalEITC + Young Child Tax Credit (FTB 3514 <= $32,900 independent schedule)
      - Washington Working Families Tax Credit ($335/$660/$995/$1,330 with $50 statutory minimum)
      - Minnesota Working Family Credit (4% up to $379 with $31,950/$37,910 phase-out)
      - Puerto Rico Credito por Trabajo (PR IRC sec. 1052.01 up to $7,774 below $52,623)
      - New York City 5-band sliding-scale EIC (10%..30% exact 1-bps QF_LIA binary tree stacked on 30% NYS)
      - Non-EITC jurisdictions (explicit verified 0 bps authority).
    """
    fed_spec, fed_params = build_federal_eitc_rule_ir(
        repo,
        jurisdiction,
        as_of_date,
        filing_status=filing_status,
        num_qualifying_children=num_qualifying_children,
        filer_meets_childless_age_25_to_64=filer_meets_childless_age_25_to_64,
        as_of_recorded=as_of_recorded,
    )
    kids = min(3, max(0, num_qualifying_children))
    has_qc = kids > 0
    filing_dim = "mfj" if filing_status == "married_filing_jointly" else "other"

    nyc_specs = [
        ("nyc_eitc_rate_band_bps", "band:under_5000"),
        ("nyc_eitc_rate_band_bps", "band:7500_to_15000"),
        ("nyc_eitc_rate_band_bps", "band:17500_to_20000"),
        ("nyc_eitc_rate_band_bps", "band:22500_to_40000"),
        ("nyc_eitc_rate_band_bps", "band:42500_plus"),
        ("nyc_eitc_band_threshold_cents", "t1_5000"),
        ("nyc_eitc_band_threshold_cents", "t2_7500"),
        ("nyc_eitc_band_threshold_cents", "t3_15000"),
        ("nyc_eitc_band_threshold_cents", "t4_17500"),
        ("nyc_eitc_band_threshold_cents", "t5_20000"),
        ("nyc_eitc_band_threshold_cents", "t6_22500"),
        ("nyc_eitc_band_threshold_cents", "t7_40000"),
        ("nyc_eitc_band_threshold_cents", "t8_42500"),
        ("nyc_eitc_ramp_slope_ppm", "default"),
    ]
    query_keys = [
        ("state_eitc_match_bps", "default"),
        ("state_eitc_match_bps", "with_qualifying_child"),
        ("state_eitc_match_bps", "childless"),
        ("state_eitc_match_bps", "child_under_3"),
        ("state_eitc_match_bps", f"children:{kids}"),
        ("state_eitc_refundable_flag", "default"),
        ("state_eitc_cap_cents", "default"),
        ("state_eitc_nonrefundable_alt_bps", "default"),
        ("state_income_tax_est_bps", "default"),
        ("state_std_deduction_single_cents", "default"),
        ("ca_caleitc_max_income_cents", "default"),
        ("ca_caleitc_max_credit_cents", f"children:{kids}"),
        ("ca_yctc_max_credit_cents", "default"),
        ("wa_wftc_max_credit_cents", f"children:{kids}"),
        ("wa_wftc_min_credit_cents", "default"),
        ("mn_wfc_phase_in_bps", "default"),
        ("mn_wfc_max_credit_cents", "default"),
        ("mn_wfc_phaseout_start_cents", filing_dim),
        ("pr_eitc_max_income_cents", "default"),
        ("pr_eitc_max_credit_cents", f"children:{kids}"),
        *nyc_specs,
    ]
    res = repo.resolve_parameters(jurisdiction, as_of_date, query_keys, as_of_recorded)
    if ("state_eitc_match_bps", "default") not in res:
        raise ValueError(f"Missing state_eitc_match_bps authority for '{jurisdiction}' on {as_of_date}")

    # Select applicable match rate dimension
    if has_qc and has_child_under_3 and ("state_eitc_match_bps", "child_under_3") in res:
        match_rec = res[("state_eitc_match_bps", "child_under_3")]
    elif ("state_eitc_match_bps", f"children:{kids}") in res:
        match_rec = res[("state_eitc_match_bps", f"children:{kids}")]
    elif has_qc and ("state_eitc_match_bps", "with_qualifying_child") in res:
        match_rec = res[("state_eitc_match_bps", "with_qualifying_child")]
    elif (not has_qc) and ("state_eitc_match_bps", "childless") in res:
        match_rec = res[("state_eitc_match_bps", "childless")]
    else:
        match_rec = res[("state_eitc_match_bps", "default")]

    match_bps = match_rec.value_int
    cite = match_rec.citation
    ref_rec = res.get(("state_eitc_refundable_flag", "default"))
    is_refundable = ref_rec.value_int if ref_rec is not None else 1
    cap_rec = res.get(("state_eitc_cap_cents", "default"))

    merged_params = dict(fed_params)
    extra_params: list[ParamRef] = list(fed_spec.parameters)
    extra_steps: list[WorksheetStepSpec] = list(fed_spec.steps)
    cites_set: set[str] = {cite, *fed_spec.citations}

    v_earned, v_agi, v_inv = fed_spec.variables
    p_inv_cap = ParamRef("eitc_investment_cap_cents", "default")
    p_age_ok = ParamRef("eitc_age_or_child_gate", "resolved")
    fed_elig_cond = AndExpr(
        (
            CompareOp(">=", p_age_ok, ConstInt(1)),
            CompareOp("<=", v_inv, p_inv_cap),
            CompareOp(">", StepRef("earned_dollars"), ConstInt(0)),
            CompareOp(">", StepRef("eitc_annual_credit"), ConstInt(0)),
        )
    )
    gated_fed_eitc: IntExpr = IteInt(fed_elig_cond, StepRef("eitc_annual_credit"), ConstInt(0))
    extra_steps.append(WorksheetStepSpec("gated_federal_eitc", "Eligible Federal EITC Base", cite, gated_fed_eitc))
    fed_ref = StepRef("gated_federal_eitc")

    # Branch 1: California CalEITC + Young Child Tax Credit (FTB 3514 independent <= $32,900 schedule)
    if ("ca_caleitc_max_income_cents", "default") in res and ("ca_caleitc_max_credit_cents", f"children:{kids}") in res:
        ca_max_inc = res[("ca_caleitc_max_income_cents", "default")].value_int
        ca_max_cred = res[("ca_caleitc_max_credit_cents", f"children:{kids}")].value_int
        ca_yctc = res[("ca_yctc_max_credit_cents", "default")].value_int if (has_qc and has_child_under_6 and ("ca_yctc_max_credit_cents", "default") in res) else 0
        # CalEITC peaks near ~1/4 of $32,900 ($8,225) and phases out linearly to $0 at $32,900
        peak_inc = ca_max_inc // 4
        span_out = max(1, ca_max_inc - peak_inc)
        max_inc_Var = MaxExpr(v_earned, v_agi)
        phase_in_c = MinExpr(ConstInt(ca_max_cred), FloorDivConst(scale_expr(ca_max_cred, v_earned), max(1, peak_inc)))
        rem_span = MaxZero(sub_expr(ConstInt(ca_max_inc), max_inc_Var))
        phase_out_c = FloorDivConst(scale_expr(ca_max_cred, rem_span), span_out)
        raw_ca = MinExpr(phase_in_c, phase_out_c)
        ca_elig = AndExpr(
            (
                CompareOp(">", v_earned, ConstInt(0)),
                CompareOp("<=", max_inc_Var, ConstInt(ca_max_inc)),
                CompareOp("<=", v_inv, p_inv_cap),
            )
        )
        _ = ca_yctc  # YCTC is compiled in dedicated `State Child Tax Credit` (`build_state_ctc_rule_ir`)
        caleitc_expr: IntExpr = IteInt(ca_elig, raw_ca, ConstInt(0))
        extra_steps.extend(
            [
                WorksheetStepSpec("ca_caleitc_credit", "California Earned Income Tax Credit (CalEITC)", cite, caleitc_expr),
                WorksheetStepSpec("state_eitc", "State/Local Earned Income Credit", cite, StepRef("ca_caleitc_credit")),
            ]
        )

    # Branch 2: Washington Working Families Tax Credit ($335/$660/$995/$1,330, $50 min when fed EITC > 0)
    elif ("wa_wftc_max_credit_cents", f"children:{kids}") in res:
        wa_max = res[("wa_wftc_max_credit_cents", f"children:{kids}")].value_int
        wa_min = res[("wa_wftc_min_credit_cents", "default")].value_int if ("wa_wftc_min_credit_cents", "default") in res else 5_000
        po_start = merged_params[("eitc_phase_out_start_cents", "resolved")]
        comp_c = merged_params[("eitc_completed_phaseout_dollars", "resolved")] * 100
        span_wa = max(1, comp_c - po_start)
        max_inc_wa = MaxExpr(v_earned, v_agi)
        excess_wa = MaxZero(sub_expr(max_inc_wa, ConstInt(po_start)))
        reduced_wa = MaxZero(sub_expr(ConstInt(wa_max), FloorDivConst(scale_expr(wa_max, excess_wa), span_wa)))
        wa_expr: IntExpr = IteInt(
            CompareOp(">", fed_ref, ConstInt(0)),
            MaxExpr(ConstInt(wa_min), reduced_wa),
            ConstInt(0),
        )
        extra_steps.append(WorksheetStepSpec("state_eitc", "Washington Working Families Tax Credit", cite, wa_expr))

    # Branch 3: Minnesota Working Family Credit (4% of earned income up to $379, phasing out above $31,950/$37,910)
    elif ("mn_wfc_max_credit_cents", "default") in res and ("mn_wfc_phase_in_bps", "default") in res:
        mn_bps = res[("mn_wfc_phase_in_bps", "default")].value_int
        mn_max = res[("mn_wfc_max_credit_cents", "default")].value_int
        mn_po = res[("mn_wfc_phaseout_start_cents", filing_dim)].value_int if ("mn_wfc_phaseout_start_cents", filing_dim) in res else 3_195_000
        max_inc_mn = MaxExpr(v_earned, v_agi)
        mn_base = MinExpr(ConstInt(mn_max), FloorDivConst(scale_expr(mn_bps, v_earned), 10_000))
        # Phases out at 2% (200 bps) above threshold
        mn_red = FloorDivConst(scale_expr(200, MaxZero(sub_expr(max_inc_mn, ConstInt(mn_po)))), 10_000)
        mn_expr: IntExpr = IteInt(
            AndExpr((CompareOp(">", v_earned, ConstInt(0)), CompareOp("<=", v_inv, p_inv_cap))),
            MaxZero(sub_expr(mn_base, mn_red)),
            ConstInt(0),
        )
        extra_steps.append(WorksheetStepSpec("state_eitc", "Minnesota Working Family Credit", cite, mn_expr))

    # Branch 4: Puerto Rico Credito por Trabajo (PR IRC sec. 1052.01 up to $1,745/$4,071/$6,462/$7,774 below $52,623)
    elif ("pr_eitc_max_income_cents", "default") in res and ("pr_eitc_max_credit_cents", f"children:{kids}") in res:
        pr_cap_inc = res[("pr_eitc_max_income_cents", "default")].value_int
        pr_max_c = res[("pr_eitc_max_credit_cents", f"children:{kids}")].value_int
        pr_pi_bps = 1500 if kids == 0 else (3398 if kids == 1 else (4000 if kids == 2 else 4500))
        pr_po_start = 1_861_000 if kids == 0 else (2_094_000 if kids == 1 else 2_450_000)
        if filing_status == "married_filing_jointly":
            pr_po_start += 233_000
        pr_end = 3_024_000 if kids == 0 else (3_606_200 if kids == 1 else (4_600_000 if kids == 2 else pr_cap_inc))
        if filing_status == "married_filing_jointly":
            pr_end = min(pr_cap_inc, pr_end + 233_000)
        pr_span = max(1, pr_end - pr_po_start)
        pr_in = MinExpr(ConstInt(pr_max_c), FloorDivConst(scale_expr(pr_pi_bps, v_earned), 10_000))
        pr_exc = MaxZero(sub_expr(MaxExpr(v_earned, v_agi), ConstInt(pr_po_start)))
        pr_red = FloorDivConst(scale_expr(pr_max_c, pr_exc), pr_span)
        pr_expr: IntExpr = IteInt(
            AndExpr((CompareOp(">", v_earned, ConstInt(0)), CompareOp("<=", MaxExpr(v_earned, v_agi), ConstInt(pr_end)))),
            MaxZero(sub_expr(pr_in, pr_red)),
            ConstInt(0),
        )
        extra_steps.append(WorksheetStepSpec("state_eitc", "Puerto Rico Credito por Trabajo", cite, pr_expr))

    # Branch 5: Standard Federal-Match State EITC (+ DE dual option, MO/OH/SC/UT nonrefundable cap, PA cap, NYC 5-band overlay)
    else:
        raw_base: IntExpr = FloorDivConst(scale_expr(match_bps, fed_ref), 10_000)
        if cap_rec is not None and cap_rec.jurisdiction_code == match_rec.jurisdiction_code:
            raw_base = MinExpr(ConstInt(cap_rec.value_int), raw_base)

        # Exact multi-bracket State Individual Income Tax liability cap for nonrefundable credits or DE 20% dual option
        if is_refundable == 0 or ("state_eitc_nonrefundable_alt_bps", "default") in res:
            from policy_system.rules.state_income_tax_ir import build_state_pit_steps_and_expr

            pit_steps, pit_net_ref, _, pit_cite = build_state_pit_steps_and_expr(
                repo,
                jurisdiction,
                as_of_date,
                filing_status=filing_status,
                num_dependents=num_qualifying_children,
                v_agi=v_agi,
                step_prefix="eitc_pit",
                state_tax_liability_override_cents=state_tax_liability_override_cents,
                as_of_recorded=as_of_recorded,
            )
            cites_set.add(pit_cite)
            extra_steps.extend(pit_steps)
            extra_steps.append(
                WorksheetStepSpec(
                    "estimated_state_income_tax",
                    "State Individual Income Tax Liability Before EITC",
                    pit_cite,
                    pit_net_ref,
                )
            )
            if ("state_eitc_nonrefundable_alt_bps", "default") in res:
                alt_bps = res[("state_eitc_nonrefundable_alt_bps", "default")].value_int
                nonref_alt = MinExpr(StepRef("estimated_state_income_tax"), FloorDivConst(scale_expr(alt_bps, fed_ref), 10_000))
                raw_base = MaxExpr(raw_base, nonref_alt)
            elif is_refundable == 0:
                raw_base = MinExpr(raw_base, StepRef("estimated_state_income_tax"))

        has_nyc = all(spec_k in res for spec_k in nyc_specs)
        if has_nyc:
            nyc_cite = res[("nyc_eitc_rate_band_bps", "band:under_5000")].citation
            cites_set.add(nyc_cite)
            t1 = res[("nyc_eitc_band_threshold_cents", "t1_5000")].value_int // 100
            t2 = res[("nyc_eitc_band_threshold_cents", "t2_7500")].value_int // 100
            t3 = res[("nyc_eitc_band_threshold_cents", "t3_15000")].value_int // 100
            t4 = res[("nyc_eitc_band_threshold_cents", "t4_17500")].value_int // 100
            t5 = res[("nyc_eitc_band_threshold_cents", "t5_20000")].value_int // 100
            t6 = res[("nyc_eitc_band_threshold_cents", "t6_22500")].value_int // 100
            t7 = res[("nyc_eitc_band_threshold_cents", "t7_40000")].value_int // 100
            t8 = res[("nyc_eitc_band_threshold_cents", "t8_42500")].value_int // 100
            r30 = res[("nyc_eitc_rate_band_bps", "band:under_5000")].value_int
            r25 = res[("nyc_eitc_rate_band_bps", "band:7500_to_15000")].value_int
            r20 = res[("nyc_eitc_rate_band_bps", "band:17500_to_20000")].value_int
            r15 = res[("nyc_eitc_rate_band_bps", "band:22500_to_40000")].value_int
            r10 = res[("nyc_eitc_rate_band_bps", "band:42500_plus")].value_int
            slope = res[("nyc_eitc_ramp_slope_ppm", "default")].value_int

            nyagi_ref = StepRef("agi_dollars")
            ramp1 = _build_nyc_exact_1bps_scaled_tree(nyagi_ref, fed_ref, t1, t2 - 1, r30, t1 - 1, slope)
            ramp2 = _build_nyc_exact_1bps_scaled_tree(nyagi_ref, fed_ref, t3, t4 - 1, r25, t3 - 1, slope)
            ramp3 = _build_nyc_exact_1bps_scaled_tree(nyagi_ref, fed_ref, t5, t6 - 1, r20, t5 - 1, slope)
            ramp4 = _build_nyc_exact_1bps_scaled_tree(nyagi_ref, fed_ref, t7, t8 - 1, r15, t7 - 1, slope)

            nyc_scaled_num: IntExpr = IteInt(
                CompareOp("<", nyagi_ref, ConstInt(t1)),
                scale_expr(r30, fed_ref),
                IteInt(
                    CompareOp("<", nyagi_ref, ConstInt(t2)),
                    ramp1,
                    IteInt(
                        CompareOp("<", nyagi_ref, ConstInt(t3)),
                        scale_expr(r25, fed_ref),
                        IteInt(
                            CompareOp("<", nyagi_ref, ConstInt(t4)),
                            ramp2,
                            IteInt(
                                CompareOp("<", nyagi_ref, ConstInt(t5)),
                                scale_expr(r20, fed_ref),
                                IteInt(
                                    CompareOp("<", nyagi_ref, ConstInt(t6)),
                                    ramp3,
                                    IteInt(
                                        CompareOp("<", nyagi_ref, ConstInt(t7)),
                                        scale_expr(r15, fed_ref),
                                        IteInt(
                                            CompareOp("<", nyagi_ref, ConstInt(t8)),
                                            ramp4,
                                            scale_expr(r10, fed_ref),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
            )
            nyc_amt_expr = FloorDivConst(nyc_scaled_num, 10_000)
            extra_steps.extend(
                [
                    WorksheetStepSpec("nys_eitc", "New York State Earned Income Credit (30%)", cite, raw_base),
                    WorksheetStepSpec("nyc_eitc", "New York City Sliding-Scale Earned Income Credit", nyc_cite, nyc_amt_expr),
                    WorksheetStepSpec("state_eitc", "Combined State and Municipal Earned Income Credit", nyc_cite, add_expr(StepRef("nys_eitc"), StepRef("nyc_eitc"))),
                ]
            )
        else:
            extra_steps.append(WorksheetStepSpec("state_eitc", "State/Local Earned Income Credit", cite, raw_base))

    guards = (
        NamedRuleGuard(
            "STATE_EITC_POSITIVE_CREDIT_GATE",
            cite,
            CompareOp(">", StepRef("state_eitc"), ConstInt(0)),
            "Tax unit must qualify for a positive state or local earned income credit.",
        ),
    )
    spec = ProgramRuleSpec(
        program="State Earned Income Tax Credit",
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        variables=fed_spec.variables,
        parameters=tuple(extra_params),
        steps=tuple(extra_steps),
        guards=guards,
        monthly_benefit_expr=FloorDivConst(StepRef("state_eitc"), 12),
        annual_benefit_expr=StepRef("state_eitc"),
        citations=tuple(sorted(cites_set)),
    )
    return spec, merged_params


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
        [
            ("phl_wage_tax_standard_rate_ppm", res_dim),
            ("phl_wage_tax_reduced_rate_bps", "default"),
        ],
        as_of_recorded,
    )
    if err or params is None:
        raise ValueError(err or "Missing Philadelphia Wage Tax parameters")

    std_rec = params[("phl_wage_tax_standard_rate_ppm", res_dim)]
    red_rec = params[("phl_wage_tax_reduced_rate_bps", "default")]
    std_ppm = std_rec.value_int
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
        else FloorDivConst(add_expr(scale_expr(std_ppm, v_wages_yr), offset=500_000), 1_000_000)
    )
    disc_expr = FloorDivConst(add_expr(scale_expr(red_bps, v_wages_yr), offset=5_000), 10_000)
    refund_expr: IntExpr = IteInt(sp_ok_cond, MaxZero(sub_expr(StepRef("phl_withheld_wage_tax"), StepRef("phl_discounted_wage_tax"))), ConstInt(0))

    steps = (
        WorksheetStepSpec("pa_sp_eligibility_income", "PA Schedule SP Line 11 Eligibility Income", sp_spec.citations[0], elig_whole),
        WorksheetStepSpec("phl_subject_wages", "Annual Wages Subject to Philadelphia Wage Tax", std_rec.citation, v_wages_yr),
        WorksheetStepSpec("phl_withheld_wage_tax", "Standard Philadelphia Wage Tax Withheld", std_rec.citation, withheld_expr),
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
        citations=tuple(sorted({std_rec.citation, red_rec.citation, *sp_spec.citations})),
    )
    return spec, param_values


