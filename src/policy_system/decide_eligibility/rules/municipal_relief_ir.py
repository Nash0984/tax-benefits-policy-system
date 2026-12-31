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

from policy_system.decide_eligibility.rules.healthcare_ir import (
    _resolve_fpl_any_jurisdiction,
)
from policy_system.decide_eligibility.rules.household_units import FilingStatus
from policy_system.decide_eligibility.rules.ir_ast import (
    AndExpr,
    CompareOp,
    ConstInt,
    FloorDivConst,
    IntExpr,
    IteInt,
    MaxExpr,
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
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    resolve_scaled_smi_annual_cents,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol

# ============================================================================
# Local Municipal & County QF_LIA Compilers (CHI, COOK, NYC, PHL)
# ============================================================================


def build_chicago_ubr_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles City of Chicago Utility Billing Relief (MCC secs. 11-12-545 & 11-12-565) 50% water/sewer discount."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_chi = 1 if "chi" in chain else 0
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, max(1, hh_size), as_of_recorded)
    res = repo.resolve_parameters(
        "chi",
        as_of_date,
        [
            ("chi_ubr_fpl_limit_bps", "default"),
            ("chi_ubr_discount_bps", "default"),
            ("chi_ubr_ref_monthly_bill_cents", "default"),
        ],
        as_of_recorded,
    )
    fpl_bps = res[("chi_ubr_fpl_limit_bps", "default")].value_int if ("chi_ubr_fpl_limit_bps", "default") in res else 20_000
    disc_bps = res[("chi_ubr_discount_bps", "default")].value_int if ("chi_ubr_discount_bps", "default") in res else 5_000
    ref_bill = res[("chi_ubr_ref_monthly_bill_cents", "default")].value_int if ("chi_ubr_ref_monthly_bill_cents", "default") in res else 9_000
    cite = "MCC secs. 11-12-545 & 11-12-565"
    ceil_c = (fpl_100 * fpl_bps) // 10_000

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly unearned income", controllable=False)
    v_bill = VarRef("monthly_water_sewer_bill_cents", 0, 200_000, "Monthly Chicago water/sewer bill", controllable=False)

    param_values = {
        ("chi_residency_gate", "resolved"): in_chi,
        ("chi_ubr_ceiling_cents", "resolved"): ceil_c,
        ("chi_ubr_ref_bill_cents", "resolved"): ref_bill,
    }
    p_chi = ParamRef("chi_residency_gate", "resolved")
    p_ceil = ParamRef("chi_ubr_ceiling_cents", "resolved")
    p_rbill = ParamRef("chi_ubr_ref_bill_cents", "resolved")

    gross = add_expr(v_wages, v_unearned)
    eff_bill: IntExpr = IteInt(CompareOp(">", v_bill, ConstInt(0)), v_bill, p_rbill)
    disc_c = FloorDivConst(scale_expr(disc_bps, StepRef("chi_effective_water_bill")), 10_000)
    elig_cond = AndExpr((CompareOp(">=", p_chi, ConstInt(1)), CompareOp("<=", StepRef("chi_gross_income"), p_ceil)))
    mo_ben: IntExpr = IteInt(elig_cond, disc_c, ConstInt(0))

    steps = (
        WorksheetStepSpec("chi_gross_income", "Monthly Gross Household Income", cite, gross),
        WorksheetStepSpec("chi_effective_water_bill", "Monthly Chicago Water and Sewer Charge", cite, eff_bill),
        WorksheetStepSpec("chi_ubr_monthly_savings", "Monthly 50% UBR Water/Sewer Discount", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("CHI_UBR_RESIDENCY_GATE", cite, CompareOp(">=", p_chi, ConstInt(1)), "Applicant must reside in the City of Chicago."),
        NamedRuleGuard("CHI_UBR_200_FPL_INCOME_GATE", cite, CompareOp("<=", StepRef("chi_gross_income"), p_ceil), "Monthly gross income must meet the 200% FPL LIHEAP/UBR standard."),
    )
    return (
        ProgramRuleSpec(
            program="Chicago Utility Billing Relief",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_wages, v_unearned, v_bill),
            parameters=(p_chi, p_ceil, p_rbill),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=StepRef("chi_ubr_monthly_savings"),
            annual_benefit_expr=scale_expr(12, StepRef("chi_ubr_monthly_savings")),
            citations=(cite, fpl_cite),
        ),
        param_values,
    )


def build_chicago_emergency_rental_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_documented_housing_emergency: bool = True,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles City of Chicago DFSS Emergency Rental Assistance (MCC sec. 2-200-010, <= 80% AMI)."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_chi = 1 if ("chi" in chain and has_documented_housing_emergency) else 0
    smi_yr, smi_cite, _ = resolve_scaled_smi_annual_cents(repo, "il", as_of_date, max(1, hh_size), as_of_recorded)
    res = repo.resolve_parameters(
        "chi",
        as_of_date,
        [("chi_rap_income_smi_bps", "default"), ("chi_rap_max_grant_cents", "default")],
        as_of_recorded,
    )
    smi_bps = res[("chi_rap_income_smi_bps", "default")].value_int if ("chi_rap_income_smi_bps", "default") in res else 8_000
    max_g = res[("chi_rap_max_grant_cents", "default")].value_int if ("chi_rap_max_grant_cents", "default") in res else 500_000
    cite = "MCC sec. 2-200-010 & Chicago DFSS RAP"
    ceil_mo = (((smi_yr or 13_234_300) * smi_bps) // 10_000) // 12

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly unearned income", controllable=False)

    param_values = {
        ("chi_rap_gate", "resolved"): in_chi,
        ("chi_rap_ceiling_monthly_cents", "resolved"): ceil_mo,
        ("chi_rap_grant_cents", "resolved"): max_g,
    }
    p_gate = ParamRef("chi_rap_gate", "resolved")
    p_ceil = ParamRef("chi_rap_ceiling_monthly_cents", "resolved")
    p_grt = ParamRef("chi_rap_grant_cents", "resolved")

    gross = add_expr(v_wages, v_unearned)
    elig = AndExpr((CompareOp(">=", p_gate, ConstInt(1)), CompareOp("<=", StepRef("chi_rap_monthly_income"), p_ceil)))
    yr_ben: IntExpr = IteInt(elig, p_grt, ConstInt(0))

    steps = (
        WorksheetStepSpec("chi_rap_monthly_income", "Monthly Gross Household Income", cite, gross),
        WorksheetStepSpec("chi_rap_annual_grant", "Chicago DFSS Emergency Rental Assistance Cap", cite, yr_ben),
    )
    guards = (
        NamedRuleGuard("CHI_RAP_RESIDENCY_AND_CRISIS_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Household must reside in Chicago with a documented housing emergency."),
        NamedRuleGuard("CHI_RAP_80_AMI_INCOME_GATE", cite, CompareOp("<=", StepRef("chi_rap_monthly_income"), p_ceil), "Household income must not exceed 80% of Area Median Income."),
    )
    return (
        ProgramRuleSpec(
            program="Chicago Emergency Rental Assistance",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_wages, v_unearned),
            parameters=(p_gate, p_ceil, p_grt),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=ConstInt(0),
            annual_benefit_expr=StepRef("chi_rap_annual_grant"),
            citations=(cite, smi_cite or "45 CFR sec. 96.85"),
        ),
        param_values,
    )


def build_cook_county_ptax_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    is_owner_occupant: bool = True,
    has_senior_65_plus: bool = False,
    has_disabled_member: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles 35 ILCS 200/15-168, 15-170, 15-172, 15-175 Cook County Property Tax Exemptions
    (Homeowner $10,000 EAV, Senior $8,000 EAV, Persons with Disabilities $2,000 EAV, and the
    $65,000 annual household income Senior Citizens Assessment Freeze cliff).
    """
    chain = repo.jurisdiction_chain(jurisdiction)
    in_cook = 1 if ("cook" in chain and is_owner_occupant) else 0
    res = repo.resolve_parameters(
        "cook",
        as_of_date,
        [
            ("cook_homeowner_eav_cents", "default"),
            ("cook_senior_eav_cents", "default"),
            ("cook_disability_eav_cents", "default"),
            ("cook_composite_tax_rate_bps", "default"),
            ("cook_senior_freeze_income_limit_cents", "default"),
            ("cook_senior_freeze_annual_value_cents", "default"),
        ],
        as_of_recorded,
    )
    ho_eav = res[("cook_homeowner_eav_cents", "default")].value_int if ("cook_homeowner_eav_cents", "default") in res else 1_000_000
    sr_eav = res[("cook_senior_eav_cents", "default")].value_int if ("cook_senior_eav_cents", "default") in res else 800_000
    dis_eav = res[("cook_disability_eav_cents", "default")].value_int if ("cook_disability_eav_cents", "default") in res else 200_000
    rate_bps = res[("cook_composite_tax_rate_bps", "default")].value_int if ("cook_composite_tax_rate_bps", "default") in res else 690
    frz_lim = res[("cook_senior_freeze_income_limit_cents", "default")].value_int if ("cook_senior_freeze_income_limit_cents", "default") in res else 6_500_000
    frz_val = res[("cook_senior_freeze_annual_value_cents", "default")].value_int if ("cook_senior_freeze_annual_value_cents", "default") in res else 145_000
    cite = "35 ILCS 200/15-168, 15-170, 15-172 & 15-175"

    base_eav = ho_eav + (sr_eav if has_senior_65_plus else 0) + (dis_eav if has_disabled_member else 0)
    base_tax_sav = (base_eav * rate_bps) // 10_000

    v_inc = VarRef("annual_household_income_cents", 0, 30_000_000, "Total annual household income", controllable=True, l1_weight=2)

    param_values = {
        ("cook_owner_gate", "resolved"): in_cook,
        ("cook_senior_65_gate", "resolved"): 1 if (in_cook == 1 and has_senior_65_plus) else 0,
        ("cook_base_exemption_savings_cents", "resolved"): base_tax_sav if in_cook == 1 else 0,
        ("cook_freeze_limit_cents", "resolved"): frz_lim,
        ("cook_freeze_value_cents", "resolved"): frz_val,
    }
    p_own = ParamRef("cook_owner_gate", "resolved")
    p_sr = ParamRef("cook_senior_65_gate", "resolved")
    p_base = ParamRef("cook_base_exemption_savings_cents", "resolved")
    p_flim = ParamRef("cook_freeze_limit_cents", "resolved")
    p_fval = ParamRef("cook_freeze_value_cents", "resolved")

    freeze_ok = AndExpr((CompareOp(">=", p_sr, ConstInt(1)), CompareOp("<=", v_inc, p_flim)))
    freeze_sav: IntExpr = IteInt(freeze_ok, p_fval, ConstInt(0))
    tot_sav: IntExpr = IteInt(CompareOp(">=", p_own, ConstInt(1)), add_expr(p_base, StepRef("cook_senior_freeze_savings")), ConstInt(0))

    steps = (
        WorksheetStepSpec("cook_base_exemptions", "Homeowner + Senior + Disability Base Exemption Savings", cite, p_base),
        WorksheetStepSpec("cook_senior_freeze_savings", "Senior Citizens Assessment Freeze Savings (<= $65,000 Income)", "35 ILCS 200/15-172(c)(7)", freeze_sav),
        WorksheetStepSpec("cook_total_ptax_savings", "Total Annual Cook County Property Tax Savings", cite, tot_sav),
    )
    guards = (
        NamedRuleGuard("COOK_OWNER_OCCUPANT_GATE", "35 ILCS 200/15-175", CompareOp(">=", p_own, ConstInt(1)), "Applicant must own and occupy a principal residence in Cook County."),
        NamedRuleGuard("COOK_POSITIVE_EXEMPTION_GATE", cite, CompareOp(">", StepRef("cook_total_ptax_savings"), ConstInt(0)), "Property must qualify for at least one Cook County homestead exemption."),
    )
    return (
        ProgramRuleSpec(
            program="Cook County Property Tax Relief",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_inc,),
            parameters=(p_own, p_sr, p_base, p_flim, p_fval),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=ConstInt(0),
            annual_benefit_expr=StepRef("cook_total_ptax_savings"),
            citations=(cite, "35 ILCS 200/15-172(c)(7)"),
        ),
        param_values,
    )


def build_nyc_fair_fares_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    adults_18_to_64_count: int = 1,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles Fair Fares NYC 50% subway/bus discount (150% FPL per FY2026 NYC Mayor's Management Report)."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_nyc = 1 if ("nyc" in chain and adults_18_to_64_count > 0) else 0
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, max(1, hh_size), as_of_recorded)
    res = repo.resolve_parameters(
        "nyc",
        as_of_date,
        [("nyc_fair_fares_fpl_bps", "default"), ("nyc_fair_fares_monthly_per_adult_cents", "default")],
        as_of_recorded,
    )
    ff_bps = res[("nyc_fair_fares_fpl_bps", "default")].value_int if ("nyc_fair_fares_fpl_bps", "default") in res else 15_000
    per_ad = res[("nyc_fair_fares_monthly_per_adult_cents", "default")].value_int if ("nyc_fair_fares_monthly_per_adult_cents", "default") in res else 6_600
    cite = "NYC HRA Fair Fares & FY2026 NYC MMR"
    ceil_mo = (fpl_100 * ff_bps) // 10_000

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly unearned income", controllable=False)

    param_values = {
        ("nyc_ff_gate", "resolved"): in_nyc,
        ("nyc_ff_ceiling_cents", "resolved"): ceil_mo,
        ("nyc_ff_monthly_value_cents", "resolved"): max(0, adults_18_to_64_count) * per_ad,
    }
    p_gate = ParamRef("nyc_ff_gate", "resolved")
    p_ceil = ParamRef("nyc_ff_ceiling_cents", "resolved")
    p_val = ParamRef("nyc_ff_monthly_value_cents", "resolved")

    gross = add_expr(v_wages, v_unearned)
    elig = AndExpr((CompareOp(">=", p_gate, ConstInt(1)), CompareOp("<=", StepRef("nyc_ff_gross_income"), p_ceil)))
    mo_ben: IntExpr = IteInt(elig, p_val, ConstInt(0))

    steps = (
        WorksheetStepSpec("nyc_ff_gross_income", "Monthly Gross Household Income", cite, gross),
        WorksheetStepSpec("nyc_ff_150_fpl_ceiling", "Fair Fares NYC 150% FPL Ceiling", cite, p_ceil),
        WorksheetStepSpec("nyc_ff_monthly_benefit", "Monthly Fair Fares 50% Transit Discount Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("NYC_FAIR_FARES_RESIDENCY_AND_AGE_18_64_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Household must reside in NYC with at least one adult ages 18-64."),
        NamedRuleGuard("NYC_FAIR_FARES_150_FPL_GATE", cite, CompareOp("<=", StepRef("nyc_ff_gross_income"), p_ceil), "Monthly gross income must not exceed 150% FPL."),
    )
    return (
        ProgramRuleSpec(
            program="NYC Fair Fares",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_wages, v_unearned),
            parameters=(p_gate, p_ceil, p_val),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=StepRef("nyc_ff_monthly_benefit"),
            annual_benefit_expr=scale_expr(12, StepRef("nyc_ff_monthly_benefit")),
            citations=(cite, fpl_cite),
        ),
        param_values,
    )


def build_nyc_school_tax_credit_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    filing_status: FilingStatus = "single",
    *,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles N.Y. Tax Law sec. 1310(e) Form NYC-210 School Tax Credit ($63 single / $125 MFJ up to $250,000)."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_nyc = 1 if "nyc" in chain else 0
    f_dim = "mfj" if filing_status == "married_filing_jointly" else "single"
    res = repo.resolve_parameters(
        "nyc",
        as_of_date,
        [("nyc_stc_fixed_cents", f_dim), ("nyc_stc_income_limit_cents", "default")],
        as_of_recorded,
    )
    cred_c = res[("nyc_stc_fixed_cents", f_dim)].value_int if ("nyc_stc_fixed_cents", f_dim) in res else (12_500 if f_dim == "mfj" else 6_300)
    lim_c = res[("nyc_stc_income_limit_cents", "default")].value_int if ("nyc_stc_income_limit_cents", "default") in res else 25_000_000
    cite = "N.Y. Tax Law sec. 1310(e) & Form NYC-210"

    v_agi = VarRef("annual_agi_cents", 0, 40_000_000, "Annual total household income", controllable=True, l1_weight=2)
    param_values = {
        ("nyc_stc_gate", "resolved"): in_nyc,
        ("nyc_stc_limit_cents", "resolved"): lim_c,
        ("nyc_stc_credit_cents", "resolved"): cred_c,
    }
    p_gate = ParamRef("nyc_stc_gate", "resolved")
    p_lim = ParamRef("nyc_stc_limit_cents", "resolved")
    p_cred = ParamRef("nyc_stc_credit_cents", "resolved")

    elig = AndExpr((CompareOp(">=", p_gate, ConstInt(1)), CompareOp("<=", v_agi, p_lim)))
    yr_ben: IntExpr = IteInt(elig, p_cred, ConstInt(0))

    steps = (WorksheetStepSpec("nyc_stc_annual_credit", "Annual NYC School Tax Credit (Form NYC-210)", cite, yr_ben),)
    guards = (
        NamedRuleGuard("NYC_STC_RESIDENCY_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Filer must be a New York City resident."),
        NamedRuleGuard("NYC_STC_250K_INCOME_GATE", cite, CompareOp("<=", v_agi, p_lim), "Annual income must not exceed $250,000."),
    )
    return (
        ProgramRuleSpec(
            program="NYC School Tax Credit",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_agi,),
            parameters=(p_gate, p_lim, p_cred),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=ConstInt(0),
            annual_benefit_expr=StepRef("nyc_stc_annual_credit"),
            citations=(cite,),
        ),
        param_values,
    )


def build_nyc_rent_freeze_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    *,
    has_senior_62_or_disabled_adult: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles N.Y. RPTL secs. 467-b & 467-c NYC SCRIE/DRIE Rent Freeze ($50,000 hard cliff + >1/3 rent burden)."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_nyc = 1 if ("nyc" in chain and has_senior_62_or_disabled_adult) else 0
    res = repo.resolve_parameters(
        "nyc",
        as_of_date,
        [
            ("nyc_rent_freeze_income_limit_cents", "default"),
            ("nyc_rent_freeze_min_burden_bps", "default"),
            ("nyc_rent_freeze_annual_value_cents", "default"),
        ],
        as_of_recorded,
    )
    ilim = res[("nyc_rent_freeze_income_limit_cents", "default")].value_int if ("nyc_rent_freeze_income_limit_cents", "default") in res else 5_000_000
    val_c = res[("nyc_rent_freeze_annual_value_cents", "default")].value_int if ("nyc_rent_freeze_annual_value_cents", "default") in res else 180_000
    cite = "N.Y. RPTL secs. 467-b & 467-c (NYC SCRIE/DRIE)"

    v_inc = VarRef("annual_household_income_cents", 0, 20_000_000, "Annual household income", controllable=True, l1_weight=2)
    v_rent_mo = VarRef("rent_cents", 0, 1_500_000, "Monthly regulated apartment rent", controllable=False)

    param_values = {
        ("nyc_rf_gate", "resolved"): in_nyc,
        ("nyc_rf_income_limit_cents", "resolved"): ilim,
        ("nyc_rf_annual_value_cents", "resolved"): val_c,
    }
    p_gate = ParamRef("nyc_rf_gate", "resolved")
    p_ilim = ParamRef("nyc_rf_income_limit_cents", "resolved")
    p_val = ParamRef("nyc_rf_annual_value_cents", "resolved")

    # Rent > 1/3 of annual income <=> 3 * (12 * rent_mo) > annual_income <=> 36 * rent_mo > v_inc
    annual_rent_x3 = scale_expr(36, v_rent_mo)
    elig = AndExpr(
        (
            CompareOp(">=", p_gate, ConstInt(1)),
            CompareOp("<=", v_inc, p_ilim),
            CompareOp(">", StepRef("nyc_rf_3x_annual_rent"), v_inc),
        )
    )
    yr_ben: IntExpr = IteInt(elig, p_val, ConstInt(0))
    mo_ben = FloorDivConst(StepRef("nyc_rf_annual_benefit"), 12)

    steps = (
        WorksheetStepSpec("nyc_rf_3x_annual_rent", "3x Annual Regulated Rent (1/3 Burden Test)", cite, annual_rent_x3),
        WorksheetStepSpec("nyc_rf_annual_benefit", "Annual NYC SCRIE/DRIE Rent Freeze Abatement Value", cite, yr_ben),
        WorksheetStepSpec("nyc_rf_monthly_benefit", "Monthly NYC SCRIE/DRIE Rent Freeze Value", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("NYC_SCRIE_DRIE_CATEGORY_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Applicant must be a NYC renter age 62+ (SCRIE) or 18+ with qualifying disability (DRIE)."),
        NamedRuleGuard("NYC_SCRIE_DRIE_50K_INCOME_CLIFF_GATE", cite, CompareOp("<=", v_inc, p_ilim), "Annual household income must not exceed $50,000."),
        NamedRuleGuard("NYC_SCRIE_DRIE_ONE_THIRD_RENT_BURDEN_GATE", cite, CompareOp(">", StepRef("nyc_rf_3x_annual_rent"), v_inc), "Annual rent must exceed one-third of annual household income."),
    )
    return (
        ProgramRuleSpec(
            program="NYC Rent Freeze (SCRIE/DRIE)",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_inc, v_rent_mo),
            parameters=(p_gate, p_ilim, p_val),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=StepRef("nyc_rf_monthly_benefit"),
            annual_benefit_expr=StepRef("nyc_rf_annual_benefit"),
            citations=(cite,),
        ),
        param_values,
    )


def build_phl_tap_water_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_special_hardship: bool = False,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """
    Compiles Phila. Code sec. 19-1605 Philadelphia Water Department Tiered Assistance Program (TAP)
    into pure QF_LIA: caps monthly water bills at max($12, 2.0% HHI) for 0-50% FPL, max($12, 2.5% HHI)
    for 51-100% FPL, max($12, 3.0% HHI) for 101-150% FPL, and max($12, 4.0% HHI) up to 250% FPL with hardship.
    """
    chain = repo.jurisdiction_chain(jurisdiction)
    in_phl = 1 if "phl" in chain else 0
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, max(1, hh_size), as_of_recorded)
    res = repo.resolve_parameters(
        "phl",
        as_of_date,
        [
            ("phl_tap_min_bill_monthly_cents", "default"),
            ("phl_tap_rate_bps", "fpl_0_50"),
            ("phl_tap_rate_bps", "fpl_51_100"),
            ("phl_tap_rate_bps", "fpl_101_150"),
            ("phl_tap_rate_bps", "fpl_151_250_hardship"),
            ("phl_tap_standard_fpl_bps", "default"),
            ("phl_tap_hardship_fpl_bps", "default"),
            ("phl_tap_ref_monthly_water_cents", "default"),
        ],
        as_of_recorded,
    )
    min_bill = res[("phl_tap_min_bill_monthly_cents", "default")].value_int if ("phl_tap_min_bill_monthly_cents", "default") in res else 1_200
    r20 = res[("phl_tap_rate_bps", "fpl_0_50")].value_int if ("phl_tap_rate_bps", "fpl_0_50") in res else 200
    r25 = res[("phl_tap_rate_bps", "fpl_51_100")].value_int if ("phl_tap_rate_bps", "fpl_51_100") in res else 250
    r30 = res[("phl_tap_rate_bps", "fpl_101_150")].value_int if ("phl_tap_rate_bps", "fpl_101_150") in res else 300
    r40 = res[("phl_tap_rate_bps", "fpl_151_250_hardship")].value_int if ("phl_tap_rate_bps", "fpl_151_250_hardship") in res else 400
    std_bps = res[("phl_tap_standard_fpl_bps", "default")].value_int if ("phl_tap_standard_fpl_bps", "default") in res else 15_000
    hd_bps = res[("phl_tap_hardship_fpl_bps", "default")].value_int if ("phl_tap_hardship_fpl_bps", "default") in res else 25_000
    ref_w = res[("phl_tap_ref_monthly_water_cents", "default")].value_int if ("phl_tap_ref_monthly_water_cents", "default") in res else 8_400
    cite = "Phila. Code sec. 19-1605 (PWD Tiered Assistance Program)"

    fpl_50 = fpl_100 // 2
    fpl_150 = (fpl_100 * std_bps) // 10_000
    fpl_250 = (fpl_100 * hd_bps) // 10_000
    upper_lim = fpl_250 if has_special_hardship else fpl_150

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly unearned income", controllable=False)
    v_wbill = VarRef("monthly_water_bill_cents", 0, 200_000, "Monthly Philadelphia Water Department bill", controllable=False)

    param_values = {
        ("phl_tap_gate", "resolved"): in_phl,
        ("phl_tap_upper_ceiling_cents", "resolved"): upper_lim,
        ("phl_tap_min_bill_cents", "resolved"): min_bill,
        ("phl_tap_ref_water_bill_cents", "resolved"): ref_w,
    }
    p_gate = ParamRef("phl_tap_gate", "resolved")
    p_ceil = ParamRef("phl_tap_upper_ceiling_cents", "resolved")
    p_minb = ParamRef("phl_tap_min_bill_cents", "resolved")
    p_refw = ParamRef("phl_tap_ref_water_bill_cents", "resolved")

    gross = add_expr(v_wages, v_unearned)
    eff_wbill: IntExpr = IteInt(CompareOp(">", v_wbill, ConstInt(0)), v_wbill, p_refw)
    b20 = FloorDivConst(scale_expr(r20, StepRef("phl_tap_gross_income")), 10_000)
    b25 = FloorDivConst(scale_expr(r25, StepRef("phl_tap_gross_income")), 10_000)
    b30 = FloorDivConst(scale_expr(r30, StepRef("phl_tap_gross_income")), 10_000)
    b40 = FloorDivConst(scale_expr(r40, StepRef("phl_tap_gross_income")), 10_000)
    tiered_pct: IntExpr = IteInt(
        CompareOp("<=", StepRef("phl_tap_gross_income"), ConstInt(fpl_50)),
        b20,
        IteInt(
            CompareOp("<=", StepRef("phl_tap_gross_income"), ConstInt(fpl_100)),
            b25,
            IteInt(CompareOp("<=", StepRef("phl_tap_gross_income"), ConstInt(fpl_150)), b30, b40),
        ),
    )
    tap_bill = MaxExpr(p_minb, tiered_pct)
    raw_disc = MaxZero(sub_expr(StepRef("phl_tap_regular_water_bill"), StepRef("phl_tap_capped_bill")))
    elig = AndExpr(
        (
            CompareOp(">=", p_gate, ConstInt(1)),
            CompareOp("<=", StepRef("phl_tap_gross_income"), p_ceil),
            CompareOp(">", StepRef("phl_tap_raw_discount"), ConstInt(0)),
        )
    )
    mo_ben: IntExpr = IteInt(elig, StepRef("phl_tap_raw_discount"), ConstInt(0))

    steps = (
        WorksheetStepSpec("phl_tap_gross_income", "Monthly Gross Household Income", cite, gross),
        WorksheetStepSpec("phl_tap_regular_water_bill", "Regular Monthly PWD Water/Sewer Bill", cite, eff_wbill),
        WorksheetStepSpec("phl_tap_capped_bill", "TAP Income-Capped Monthly Water Bill (2.0%-4.0% HHI, $12 Floor)", cite, tap_bill),
        WorksheetStepSpec("phl_tap_raw_discount", "Raw Monthly TAP Bill Reduction", cite, raw_disc),
        WorksheetStepSpec("phl_tap_monthly_savings", "Monthly Philadelphia TAP Water Savings", cite, mo_ben),
    )
    guards = (
        NamedRuleGuard("PHL_TAP_RESIDENCY_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Customer must be a Philadelphia residential water customer."),
        NamedRuleGuard("PHL_TAP_FPL_INCOME_GATE", cite, CompareOp("<=", StepRef("phl_tap_gross_income"), p_ceil), "Monthly gross income must not exceed 150% FPL (or 250% FPL with Special Hardship)."),
        NamedRuleGuard("PHL_TAP_POSITIVE_DISCOUNT_GATE", cite, CompareOp(">", StepRef("phl_tap_monthly_savings"), ConstInt(0)), "TAP income-based cap must be lower than the regular monthly water bill."),
    )
    return (
        ProgramRuleSpec(
            program="Philadelphia Tiered Assistance Program (TAP)",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_wages, v_unearned, v_wbill),
            parameters=(p_gate, p_ceil, p_minb, p_refw),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=StepRef("phl_tap_monthly_savings"),
            annual_benefit_expr=scale_expr(12, StepRef("phl_tap_monthly_savings")),
            citations=(cite, fpl_cite),
        ),
        param_values,
    )


def build_phl_bsrp_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    is_owner_occupant_with_repair_need: bool = True,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles Phila. Code sec. 9-1703 Philadelphia Basic Systems Repair Program (BSRP, <= 100% AMI)."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_phl = 1 if ("phl" in chain and is_owner_occupant_with_repair_need) else 0
    smi_yr, smi_cite, _ = resolve_scaled_smi_annual_cents(repo, "pa", as_of_date, max(1, hh_size), as_of_recorded)
    res = repo.resolve_parameters(
        "phl",
        as_of_date,
        [("phl_bsrp_ami_limit_bps", "default"), ("phl_bsrp_max_grant_cents", "default")],
        as_of_recorded,
    )
    ami_bps = res[("phl_bsrp_ami_limit_bps", "default")].value_int if ("phl_bsrp_ami_limit_bps", "default") in res else 10_000
    max_g = res[("phl_bsrp_max_grant_cents", "default")].value_int if ("phl_bsrp_max_grant_cents", "default") in res else 2_000_000
    cite = "Phila. Code sec. 9-1703 (PHDC Basic Systems Repair Program)"
    ceil_yr = ((smi_yr or 12_968_200) * ami_bps) // 10_000

    v_inc = VarRef("annual_household_income_cents", 0, 30_000_000, "Annual gross household income", controllable=True, l1_weight=2)
    param_values = {
        ("phl_bsrp_gate", "resolved"): in_phl,
        ("phl_bsrp_ceiling_cents", "resolved"): ceil_yr,
        ("phl_bsrp_grant_cents", "resolved"): max_g,
    }
    p_gate = ParamRef("phl_bsrp_gate", "resolved")
    p_ceil = ParamRef("phl_bsrp_ceiling_cents", "resolved")
    p_grt = ParamRef("phl_bsrp_grant_cents", "resolved")

    elig = AndExpr((CompareOp(">=", p_gate, ConstInt(1)), CompareOp("<=", v_inc, p_ceil)))
    yr_ben: IntExpr = IteInt(elig, p_grt, ConstInt(0))
    steps = (WorksheetStepSpec("phl_bsrp_grant_cap", "PHDC Basic Systems Repair Program Grant Ceiling", cite, yr_ben),)
    guards = (
        NamedRuleGuard("PHL_BSRP_OWNER_OCCUPANT_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Applicant must own and occupy a single-family Philadelphia home needing basic systems repair."),
        NamedRuleGuard("PHL_BSRP_100_AMI_INCOME_GATE", cite, CompareOp("<=", v_inc, p_ceil), "Annual gross household income must not exceed 100% AMI."),
    )
    return (
        ProgramRuleSpec(
            program="Philadelphia Basic Systems Repair Program",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_inc,),
            parameters=(p_gate, p_ceil, p_grt),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=ConstInt(0),
            annual_benefit_expr=StepRef("phl_bsrp_grant_cap"),
            citations=(cite, smi_cite or "45 CFR sec. 96.85"),
        ),
        param_values,
    )


def build_phl_uesf_rule_ir(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
    *,
    has_utility_shutoff_notice: bool = True,
    as_of_recorded: datetime | None = None,
) -> tuple[ProgramRuleSpec, dict[tuple[str, str], int]]:
    """Compiles Philadelphia Utility Emergency Services Fund (UESF, <= 175% FPL shutoff crisis grant)."""
    chain = repo.jurisdiction_chain(jurisdiction)
    in_phl = 1 if ("phl" in chain and has_utility_shutoff_notice) else 0
    fpl_100, fpl_cite = _resolve_fpl_any_jurisdiction(repo, jurisdiction, as_of_date, max(1, hh_size), as_of_recorded)
    res = repo.resolve_parameters(
        "phl",
        as_of_date,
        [("phl_uesf_fpl_limit_bps", "default"), ("phl_uesf_max_grant_cents", "default")],
        as_of_recorded,
    )
    fpl_bps = res[("phl_uesf_fpl_limit_bps", "default")].value_int if ("phl_uesf_fpl_limit_bps", "default") in res else 17_500
    max_g = res[("phl_uesf_max_grant_cents", "default")].value_int if ("phl_uesf_max_grant_cents", "default") in res else 150_000
    cite = "UESF Operating Agreement & 52 Pa. Code Ch. 56"
    ceil_mo = (fpl_100 * fpl_bps) // 10_000

    v_wages = VarRef("wages_cents", 0, 2_500_000, "Monthly gross wages", controllable=True, l1_weight=2)
    v_unearned = VarRef("unearned_cents", 0, 2_500_000, "Monthly unearned income", controllable=False)

    param_values = {
        ("phl_uesf_gate", "resolved"): in_phl,
        ("phl_uesf_ceiling_cents", "resolved"): ceil_mo,
        ("phl_uesf_grant_cents", "resolved"): max_g,
    }
    p_gate = ParamRef("phl_uesf_gate", "resolved")
    p_ceil = ParamRef("phl_uesf_ceiling_cents", "resolved")
    p_grt = ParamRef("phl_uesf_grant_cents", "resolved")

    gross = add_expr(v_wages, v_unearned)
    elig = AndExpr((CompareOp(">=", p_gate, ConstInt(1)), CompareOp("<=", StepRef("phl_uesf_gross_income"), p_ceil)))
    yr_ben: IntExpr = IteInt(elig, p_grt, ConstInt(0))
    steps = (
        WorksheetStepSpec("phl_uesf_gross_income", "Monthly Gross Household Income", cite, gross),
        WorksheetStepSpec("phl_uesf_annual_grant", "Philadelphia UESF Matched Utility Crisis Grant", cite, yr_ben),
    )
    guards = (
        NamedRuleGuard("PHL_UESF_RESIDENCY_AND_SHUTOFF_GATE", cite, CompareOp(">=", p_gate, ConstInt(1)), "Household must reside in Philadelphia with an active utility termination notice or shutoff."),
        NamedRuleGuard("PHL_UESF_175_FPL_INCOME_GATE", cite, CompareOp("<=", StepRef("phl_uesf_gross_income"), p_ceil), "Monthly gross income must not exceed 175% FPL."),
    )
    return (
        ProgramRuleSpec(
            program="Philadelphia Utility Emergency Services Fund",
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            variables=(v_wages, v_unearned),
            parameters=(p_gate, p_ceil, p_grt),
            steps=steps,
            guards=guards,
            monthly_benefit_expr=ConstInt(0),
            annual_benefit_expr=StepRef("phl_uesf_annual_grant"),
            citations=(cite, fpl_cite),
        ),
        param_values,
    )
