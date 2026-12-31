from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.rules.ir_ast import (
    ProgramRuleSpec,
)
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    build_ccdf_copay_rule_ir,
    build_chip_rule_ir,
    build_liheap_rule_ir,
    build_tanf_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_programs_core_benefits import (
    build_medicaid_magi_rule_ir,
    build_snap_rule_ir,
    build_ssi_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_programs_tax import (
    build_ctc_actc_rule_ir,
    build_federal_eitc_rule_ir,
    build_pa_ptrr_rule_ir,
    build_pa_schedule_sp_rule_ir,
    build_phl_wage_tax_refund_rule_ir,
    build_state_tax_credit_rule_ir,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


@dataclass
class CompiledHouseholdIRBundle:
    """
    Pre-compiled QF_LIA ProgramRuleSpecs for a household across all operating programs in any of
    the 61 jurisdictions, allowing O(1)-lookup wage sweeps and 1-cent binary-search cliff proofs
    directly off `rule_ir.py`.
    """

    jurisdiction: str
    chain: list[str]
    as_of_date: date
    primary_id: str
    other_snap_wages_cents: int
    snap_unearned_cents: int
    other_magi_wages_cents: int
    magi_unearned_cents: int
    other_filer_annual_earned_cents: int
    filer_annual_unearned_cents: int
    filer_annual_inv_cents: int
    pa_sp_extra_elig_cents: int
    pa_sp_unearned_cents: int
    all_other_wages_annual_cents: int
    all_unearned_annual_cents: int
    rent_cents: int
    sua_cents: int
    medical_cents: int
    dep_care_cents: int
    child_support_cents: int
    resources_cents: int
    internet_fee_cents: int
    water_bill_cents: int
    retirement_contrib_annual_cents: int
    primary_is_abd: int
    include_tanf_in_snap: bool
    has_amt_oos: bool
    specs: dict[str, tuple[ProgramRuleSpec, dict[tuple[str, str], int]]]
    program_resources_cents: dict[str, int] | None = None
    ui_q1_cents: int = 0
    ui_q2_cents: int = 0
    ui_q3_cents: int = 0
    ui_q4_cents: int = 0
    ui_abp_cents: int = 0


class HouseholdIRWageEvaluation(BaseModel):
    monthly_wages_cents: int
    annual_wages_cents: int
    annual_snap_cents: int
    annual_tanf_cents: int
    annual_ssi_cents: int = 0
    annual_liheap_cents: int
    annual_ccdf_net_subsidy_cents: int
    annual_ccdf_copay_cents: int
    annual_supplemental_nutrition_cents: int = 0
    annual_healthcare_subsidy_cents: int = 0
    annual_housing_telecom_cents: int = 0
    annual_federal_eitc_cents: int
    annual_ctc_cents: int
    annual_actc_cents: int
    annual_state_tax_credits_cents: int
    annual_state_ctc_cents: int = 0
    annual_other_federal_credits_cents: int = 0
    annual_tax_credits_cents: int
    annual_pa_phl_relief_cents: int
    annual_local_municipal_relief_cents: int = 0
    federal_regular_tax_cents: int
    pa_net_pit_cents: int
    annual_state_pit_cents: int = 0
    # The state income tax the yearly total subtracts: Pennsylvania's after Schedule SP forgiveness.
    state_income_tax_cents: int = 0
    annual_net_resources_cents: int
    medicaid_eligible: bool
    chip_eligible: bool
    tanf_eligible: bool
    liheap_eligible: bool
    ccdf_eligible: bool
    aca_aptc_eligible: bool = False
    wic_eligible: bool = False
    school_meals_eligible: bool = False
    summer_ebt_eligible: bool = False
    program_states: dict[str, tuple[str, int, list[str]]]


def compile_household_ir_bundle(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> CompiledHouseholdIRBundle:
    """Compiles all operating QF_LIA ProgramRuleSpecs for `members` and `case` across any of the 61 jurisdictions."""
    from policy_system.decide_eligibility.rules.healthcare_ir import (
        build_aca_aptc_rule_ir,
        build_basic_health_program_rule_ir,
        build_medicare_savings_program_rule_ir,
        build_part_d_lis_rule_ir,
    )
    from policy_system.decide_eligibility.rules.housing_and_work_ir import (
        build_lifeline_rule_ir,
        build_section8_hcv_rule_ir,
    )
    from policy_system.decide_eligibility.rules.nutrition_ir import (
        build_school_meals_rule_ir,
        build_summer_ebt_rule_ir,
        build_territory_nap_rule_ir,
        build_wic_rule_ir,
    )
    from policy_system.decide_eligibility.rules.tax_and_local_ir import (
        build_cdctc_rule_ir,
        build_chicago_ubr_rule_ir,
        build_cook_county_ptax_rule_ir,
        build_nyc_fair_fares_rule_ir,
        build_nyc_rent_freeze_rule_ir,
        build_nyc_school_tax_credit_rule_ir,
        build_phl_tap_water_rule_ir,
        build_savers_match_rule_ir,
        build_state_ctc_rule_ir,
    )

    chain = repo.jurisdiction_chain(case.jurisdiction)
    if not chain:
        raise ValueError(f"Unknown jurisdiction '{case.jurisdiction}'")
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}
    primary = next((m for m in members if m.is_primary_applicant), members[0])
    pid0 = primary.person_id

    snap_ids = list(units.snap_member_ids) or [m.person_id for m in members]
    magi_ids = list(units.magi_member_ids) or [m.person_id for m in members]
    filer_ids = list(units.irs_filer_ids) or [pid0]

    other_snap_w = sum((by_id[i].monthly_wages_cents or 0) for i in snap_ids if i != pid0)
    snap_u = sum((by_id[i].monthly_unearned_income_cents or 0) for i in snap_ids)
    other_magi_w = sum((by_id[i].monthly_wages_cents or 0) for i in magi_ids if i != pid0)
    magi_u = sum((by_id[i].monthly_unearned_income_cents or 0) for i in magi_ids)

    primary_sc = max(0, primary.schedule_c_net_profit_cents or 0) if pid0 in filer_ids else 0
    other_filer_earn = primary_sc + sum(
        (by_id[i].monthly_wages_cents or 0) * 12 + max(0, by_id[i].schedule_c_net_profit_cents or 0)
        for i in filer_ids
        if i != pid0
    )
    filer_u_yr = sum((by_id[i].monthly_unearned_income_cents or 0) * 12 for i in filer_ids)
    filer_inv_yr = sum((by_id[i].annual_investment_income_cents or 0) for i in filer_ids)
    pa_sp_extra = sum(max(0, by_id[i].pa_nontaxable_sp_eligibility_income_cents) for i in filer_ids)
    pa_sp_unearned = sum(
        0
        if by_id[i].unearned_is_ss_or_pension_exempt_from_pa_sp
        else (by_id[i].monthly_unearned_income_cents or 0) * 12
        for i in filer_ids
    )
    all_other_w_yr = sum((m.monthly_wages_cents or 0) * 12 for m in members if m.person_id != pid0)
    all_u_yr = sum((m.monthly_unearned_income_cents or 0) * 12 for m in members)

    rent_c = max(0, (case.monthly_rent_or_mortgage_cents or 0) - max(0, case.unverified_shelter_expense_cents))
    sua_c, _, sua_err = resolve_snap_utility_allowance(
        repo, case.jurisdiction, case.as_of_date, max(1, len(snap_ids)), case,
        has_elderly_or_disabled=any(
            by_id[i].is_elderly_or_disabled
            or by_id[i].is_permanently_totally_disabled
            or ((_a := by_id[i].age) is not None and _a >= 60)
            for i in snap_ids
        ),
    )
    if sua_err is not None:
        sua_c = 0

    from policy_system.decide_eligibility.rules.non_financial_and_assets import (
        compile_program_countable_resources,
        compute_snap_mixed_status_and_sanction_budget,
        evaluate_maternal_and_healthcare_gates,
        evaluate_tanf_unit_and_time_limits,
    )
    from policy_system.decide_eligibility.rules.state_income_tax_ir import (
        build_state_income_tax_rule_ir,
    )

    med_c = max(0, sum(max(0, by_id[i].monthly_medical_expenses_cents) for i in snap_ids) - max(0, case.unverified_medical_expense_cents))
    dep_c = max(0, sum(max(0, by_id[i].monthly_dependent_care_cents) for i in snap_ids) - max(0, case.unverified_dependent_care_cents))
    cs_c = max(0, sum(max(0, by_id[i].monthly_child_support_paid_cents) for i in snap_ids) - max(0, case.unverified_child_support_cents))
    res_c = max(0, case.countable_resources_cents or 0)

    vehs = list(getattr(case, "vehicles", None) or [])
    accts = list(getattr(case, "financial_accounts", None) or [])
    has_ipv_raw = any(by_id[i].has_snap_ipv_or_work_sanction for i in snap_ids)
    is_cpl_raw = len(filer_ids) >= 2
    prog_res_map: dict[str, int] = {}
    sec8_imputed_yr = 0
    if vehs or accts:
        for pr_key in (
            "SNAP",
            "SSI",
            "TANF",
            "Medicare Savings Programs",
            "Part D Low-Income Subsidy",
            "Section 8 Housing Choice Voucher",
            "Child Care Assistance (CCDF)",
            "Territory Nutrition Assistance (NAP/PAN)",
        ):
            led = compile_program_countable_resources(
                repo,
                pr_key,
                case.jurisdiction,
                case.as_of_date,
                members,
                vehicles=vehs,
                financial_accounts=accts,
                explicit_countable_resources_cents=case.countable_resources_cents,
                federal_tax_refund_cents=case.federal_tax_refund_cents,
                months_since_tax_refund_receipt=case.months_since_tax_refund_receipt,
                has_ipv_or_sanction=has_ipv_raw,
                is_couple=is_cpl_raw,
                as_of_recorded=case.as_of_recorded,
            )
            prog_res_map[pr_key] = led.countable_resources_cents
            if pr_key == "Section 8 Housing Choice Voucher":
                sec8_imputed_yr = led.hotma_annual_imputed_asset_income_cents
        res_c = prog_res_map["SNAP"]

    snap_nf = compute_snap_mixed_status_and_sanction_budget(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [by_id[i] for i in snap_ids],
        members,
        verified_rent_cents=rent_c,
        abawd_geographic_waiver_active=bool(getattr(case, "abawd_geographic_waiver_active", False)),
        as_of_recorded=case.as_of_recorded,
    )
    maternal_nf = evaluate_maternal_and_healthcare_gates(
        repo, case.jurisdiction, case.as_of_date, members, as_of_recorded=case.as_of_recorded
    )
    tanf_nf = evaluate_tanf_unit_and_time_limits(
        repo, case.jurisdiction, case.as_of_date, [by_id[i] for i in snap_ids], as_of_recorded=case.as_of_recorded
    )

    specs: dict[str, tuple[ProgramRuleSpec, dict[tuple[str, str], int]]] = {}
    hh_sz = max(1, snap_nf.effective_snap_household_size if snap_nf.effective_snap_household_size > 0 else len(snap_ids))
    magi_sz = max(1, units.primary_magi_effective_size or len(magi_ids))

    # 1. SNAP (53 SNAP jurisdictions + 4 municipal overlays) OR Territory NAP/PAN (PR, AS, MP)
    has_ed = any(
        by_id[i].is_elderly_or_disabled
        or by_id[i].is_permanently_totally_disabled
        or ((_a := by_id[i].age) is not None and _a >= 60)
        for i in snap_ids
    )
    has_ipv = any(by_id[i].has_snap_ipv_or_work_sanction for i in snap_ids)
    if set(chain) & {"pr", "as", "mp"}:
        try:
            specs["Territory Nutrition Assistance (NAP/PAN)"] = build_territory_nap_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                has_elderly_or_disabled=has_ed,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
    else:
        try:
            specs["SNAP"] = build_snap_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                has_elderly_or_disabled=has_ed,
                has_ipv_or_sanction=has_ipv,
                is_homeless_with_shelter_costs=case.is_homeless_with_shelter_costs,
                snap_allotment_region=case.snap_allotment_region,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    # 1b. Supplemental Nutrition: WIC (pregnant, postpartum/breastfeeding, infants, children <5), School Meals, Summer EBT
    wic_kids = maternal_nf.wic_categorical_member_count
    school_kids = sum(1 for m in members if (_a := m.age) is not None and 5 <= _a <= 18)
    if wic_kids > 0:
        try:
            specs["WIC"] = build_wic_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                max(1, len(snap_ids) + maternal_nf.wic_unborn_addition_count),
                wic_eligible_member_count=wic_kids,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
    if school_kids > 0:
        try:
            specs["National School Lunch Program"] = build_school_meals_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                school_age_child_count=school_kids,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        try:
            specs["Summer EBT"] = build_summer_ebt_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                school_age_child_count=school_kids,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    # 2. Healthcare: Medicaid, CHIP, Basic Health Program, ACA APTC, MSP, and Part D LIS (all 61 jurisdictions!)
    adult_cnt = sum(1 for i in magi_ids if (_a := by_id[i].age) is not None and 19 <= _a <= 64)
    u19_cnt = sum(1 for i in magi_ids if (_a := by_id[i].age) is not None and _a < 19)
    has_u19 = u19_cnt > 0
    try:
        specs["Medicaid"] = build_medicaid_magi_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            magi_sz,
            adult_count=adult_cnt,
            has_dependent_child=has_u19,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass
    try:
        specs["CHIP"] = build_chip_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            magi_sz,
            has_child_under_19=has_u19,
            child_ages=tuple(_a for i in magi_ids if (_a := by_id[i].age) is not None and _a < 19),
            county_fips=case.county_fips,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    if set(chain) & {"dc", "mn", "ny", "or"}:
        try:
            specs["Basic Health Program"] = build_basic_health_program_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                magi_sz,
                adult_count=adult_cnt,
                has_dependent_child=has_u19,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    if not (set(chain) & {"pr", "gu", "vi", "as", "mp"}):
        try:
            has_preg_magi = any(by_id[i].is_pregnant for i in magi_ids)
            emp_offer = any(by_id[i].has_employer_mec_offer for i in magi_ids)
            emp_prems = [
                p_c
                for i in magi_ids
                if by_id[i].has_employer_mec_offer
                and (p_c := by_id[i].lowest_employer_self_only_monthly_premium_cents) is not None
            ]
            ra_age21 = getattr(case, "aca_rating_area_age21_slcsp_monthly_cents", None)
            ad_ages_opt = (
                tuple(a for i in magi_ids if (a := by_id[i].age) is not None and 19 <= a <= 64)
                if ra_age21 is not None
                else None
            )
            ch_ages_opt = (
                tuple(a for i in magi_ids if (a := by_id[i].age) is not None and a < 19)
                if ra_age21 is not None
                else None
            )
            specs["ACA Marketplace and Premium Tax Credit"] = build_aca_aptc_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                magi_sz,
                adult_count=adult_cnt,
                child_count=u19_cnt,
                has_dependent_child=has_u19,
                has_pregnant_member=has_preg_magi,
                adult_ages=ad_ages_opt,
                child_ages=ch_ages_opt,
                rating_area_age21_slcsp_monthly_cents=ra_age21,
                has_employer_mec_offer=emp_offer,
                lowest_employer_self_only_monthly_premium_cents=min(emp_prems) if emp_prems else None,
                has_postpartum_or_medicaid_mec_bar=maternal_nf.postpartum_continuous_protected,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    has_medicare_abd = any(
        ((_a := m.age) is not None and _a >= 65)
        or m.is_elderly_or_disabled
        or m.is_permanently_totally_disabled
        for m in members
    )
    primary_abd = 1 if (
        ((_pa := primary.age) is not None and _pa >= 65)
        or primary.is_elderly_or_disabled
        or primary.is_permanently_totally_disabled
    ) else 0
    is_cpl = len(filer_ids) >= 2

    if has_medicare_abd:
        try:
            specs["Medicare Savings Programs"] = build_medicare_savings_program_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                is_couple=is_cpl,
                has_medicare_beneficiary=True,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        try:
            specs["Part D Low-Income Subsidy"] = build_part_d_lis_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                is_couple=is_cpl,
                has_medicare_beneficiary=True,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        if primary_abd == 1:
            try:
                specs["SSI"] = build_ssi_rule_ir(
                    repo,
                    case.jurisdiction,
                    case.as_of_date,
                    is_couple=is_cpl,
                    as_of_recorded=case.as_of_recorded,
                )
            except (ValueError, KeyError):
                pass

    # 3. TANF (all 61 jurisdictions, honoring state time-limit clocks & child-only assistance units)
    try:
        specs["TANF"] = build_tanf_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, tanf_nf.effective_assistance_unit_size or hh_sz),
            has_dependent_child=tanf_nf.unit_eligible_for_tanf,
            tanf_county_group=getattr(case, "tanf_county_group", "group2"),
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    # 4. LIHEAP, Lifeline, and optional Section 8 Housing Choice Voucher (all 61 jurisdictions)
    try:
        specs["LIHEAP"] = build_liheap_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            hh_sz,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    try:
        specs["Lifeline"] = build_lifeline_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            hh_sz,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    num_deps = len(units.irs_qualifying_child_ids) + len(units.irs_other_dependent_ids)
    safmr_mo = getattr(case, "pha_zip_safmr_monthly_cents", None)
    if bool(getattr(case, "has_section8_voucher", False)) or safmr_mo is not None:
        try:
            specs["Section 8 Housing Choice Voucher"] = build_section8_hcv_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                max(1, len(members)),
                num_dependents=num_deps,
                has_elderly_or_disabled=has_medicare_abd,
                pha_zip_safmr_monthly_cents=safmr_mo,
                pha_payment_standard_pct_of_fmr=int(getattr(case, "pha_payment_standard_pct_of_fmr", 100) or 100),
                pha_utility_allowance_monthly_cents=int(getattr(case, "pha_utility_allowance_monthly_cents", 0) or 0),
                hotma_annual_imputed_asset_income_cents=sec8_imputed_yr,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    # 4b. Unemployment Insurance & Paid Family and Medical Leave when 4-quarter base-period history is supplied
    has_ui_qtr = any(
        getattr(primary, qf) is not None
        for qf in (
            "base_period_q1_wages_cents",
            "base_period_q2_wages_cents",
            "base_period_q3_wages_cents",
            "base_period_q4_wages_cents",
            "alternate_base_period_recent_quarter_wages_cents",
        )
    )
    if has_ui_qtr or primary.job_separation_reason is not None:
        from policy_system.decide_eligibility.rules.housing_and_work_ir import (
            build_unemployment_insurance_rule_ir,
        )

        try:
            specs["Unemployment Insurance"] = build_unemployment_insurance_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                job_separation_reason=primary.job_separation_reason,
                use_quarterly_base_period=has_ui_qtr,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    if (has_ui_qtr and primary.qualifying_leave_reason not in {None, "none"}) or (
        primary.qualifying_leave_reason not in {None, "none"}
    ):
        from policy_system.decide_eligibility.rules.housing_and_work_ir import build_pfml_rule_ir

        try:
            specs["Paid Family and Medical Leave"] = build_pfml_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                qualifying_leave_reason=primary.qualifying_leave_reason,
                use_quarterly_base_period=has_ui_qtr,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    # 5. CCDF Child Care Assistance & Family Co-Pay (all 61 jurisdictions)
    kids_u13 = sum(
        1
        for m in members
        if (_a := m.age) is not None and (_a < 13 or (_a < 19 and (m.is_elderly_or_disabled or m.is_permanently_totally_disabled)))
    )
    try:
        specs["Child Care Assistance (CCDF)"] = build_ccdf_copay_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            hh_sz,
            num_children_in_care=kids_u13,
            is_continuing_eligibility=bool(getattr(case, "ccdf_is_continuing_eligibility", False)),
            has_qualifying_work_or_training=True,
            monthly_child_care_cost_cents=sum(max(0, m.monthly_dependent_care_cents) for m in members),
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    # 6. Federal EITC, CTC, ACTC, CDCTC, Saver's Credit/Match & Form 1040 Regular Tax
    filer_ages = [a for i in filer_ids if (a := by_id[i].age) is not None]
    age_ok = any(25 <= a < 65 for a in filer_ages) if filer_ages else True
    seniors = sum(1 for a in filer_ages if a >= 65)
    # 26 U.S.C. sec. 32(c)(1)(A)(ii)(I) & sec. 7530: PR claims local Credito por Trabajo; AS non-mirror has no US EITC
    if not (set(chain) & {"pr", "as"}):
        try:
            specs["EITC"] = build_federal_eitc_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                num_qualifying_children=len(units.irs_qualifying_child_ids),
                filer_meets_childless_age_25_to_64=age_ok,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    if not case.has_amt_qbi_cap_gains_or_itemized_deductions and "as" not in chain:
        try:
            if "pr" not in chain:
                specs["Child Tax Credit"] = build_ctc_actc_rule_ir(
                    repo,
                    case.jurisdiction,
                    case.as_of_date,
                    filing_status=units.irs_filing_status,
                    num_ctc_children=len(units.ctc_qualifying_child_ids),
                    senior_filer_count=seniors,
                    fixed_regular_tax_override_cents=None,
                    return_program="Child Tax Credit",
                    as_of_recorded=case.as_of_recorded,
                )
            specs["Additional Child Tax Credit"] = build_ctc_actc_rule_ir(
                repo,
                "us" if "pr" in chain else case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                num_ctc_children=len(units.ctc_qualifying_child_ids),
                senior_filer_count=seniors,
                fixed_regular_tax_override_cents=0 if "pr" in chain else None,
                return_program="Additional Child Tax Credit",
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

        if dep_c > 0 and kids_u13 > 0 and not (set(chain) & {"pr", "as"}):
            try:
                specs["Child and Dependent Care Tax Credit"] = build_cdctc_rule_ir(
                    repo,
                    case.jurisdiction,
                    case.as_of_date,
                    filing_status=units.irs_filing_status,
                    num_qualifying_individuals=kids_u13,
                    senior_filer_count=seniors,
                    as_of_recorded=case.as_of_recorded,
                )
            except (ValueError, KeyError):
                pass

    ret_contrib_yr = max(0, int(getattr(case, "annual_retirement_contribution_cents", 0) or 0))
    if ret_contrib_yr > 0 and not (set(chain) & {"pr", "as"}):
        try:
            specs["Saver's Credit and Saver's Match"] = build_savers_match_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    # 7. State & Municipal Earned Income Credits AND 61-Jurisdiction State Child Tax Credits
    has_u3 = any((_a := by_id[cid].age) is not None and _a < 3 for cid in units.irs_qualifying_child_ids)
    has_u6 = any((_a := by_id[cid].age) is not None and _a < 6 for cid in units.irs_qualifying_child_ids)
    try:
        specs["State Earned Income Tax Credit"] = build_state_tax_credit_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            num_qualifying_children=len(units.irs_qualifying_child_ids),
            has_child_under_3=has_u3,
            has_child_under_6=has_u6,
            filer_meets_childless_age_25_to_64=age_ok,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    st_tax_ov = getattr(case, "state_income_tax_liability_override_cents", None)
    try:
        specs["State Individual Income Tax"] = build_state_income_tax_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            num_dependents=num_deps,
            state_tax_liability_override_cents=st_tax_ov,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    child_ages = tuple(a for cid in units.irs_qualifying_child_ids if (a := by_id[cid].age) is not None)
    try:
        specs["State Child Tax Credit"] = build_state_ctc_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            child_ages=child_ages,
            state_tax_liability_override_cents=st_tax_ov,
            as_of_recorded=case.as_of_recorded,
        )
    except (ValueError, KeyError):
        pass

    # 8. State & Municipal Relief: PA, PHL, CHI, COOK, and NYC
    if "pa" in chain:
        try:
            specs["PA Schedule SP Tax Forgiveness"] = build_pa_schedule_sp_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                num_dependents=num_deps,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        try:
            specs["Pennsylvania Property Tax Rent Rebate Program"] = build_pa_ptrr_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                has_qualifying_age_or_disability=has_medicare_abd,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    if "phl" in chain:
        try:
            specs["Philadelphia Wage Tax Refund"] = build_phl_wage_tax_refund_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                num_dependents=num_deps,
                is_phl_resident=case.is_phl_resident,
                sp_override=case.qualifies_for_pa_schedule_sp_override,
                withheld_override_cents=case.phl_wage_tax_withheld_cents,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        try:
            specs["Philadelphia Tiered Assistance Program (TAP)"] = build_phl_tap_water_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                has_special_hardship=bool(getattr(case, "has_special_hardship", False)),
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    if "chi" in chain:
        try:
            specs["Chicago Utility Billing Relief"] = build_chicago_ubr_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass

    if "cook" in chain:
        has_sr_65 = any((_a := m.age) is not None and _a >= 65 for m in members)
        has_dis = any(m.is_elderly_or_disabled or m.is_permanently_totally_disabled for m in members)
        owner_occ = bool(case.is_homeowner_primary_residence) if case.is_homeowner_primary_residence is not None else has_sr_65
        if owner_occ:
            try:
                specs["Cook County Property Tax Relief"] = build_cook_county_ptax_rule_ir(
                    repo,
                    case.jurisdiction,
                    case.as_of_date,
                    is_owner_occupant=True,
                    has_senior_65_plus=has_sr_65,
                    has_disabled_member=has_dis,
                    as_of_recorded=case.as_of_recorded,
                )
            except (ValueError, KeyError):
                pass

    if "nyc" in chain:
        ad_18_64 = sum(1 for m in members if (_a := m.age) is not None and 18 <= _a <= 64)
        try:
            specs["NYC Fair Fares"] = build_nyc_fair_fares_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                hh_sz,
                adults_18_to_64_count=ad_18_64,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        try:
            specs["NYC School Tax Credit"] = build_nyc_school_tax_credit_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError):
            pass
        sr_62_dis = any(
            ((_a := m.age) is not None and _a >= 62) or m.is_elderly_or_disabled or m.is_permanently_totally_disabled
            for m in members
        )
        if sr_62_dis and rent_c > 0:
            try:
                specs["NYC Rent Freeze (SCRIE/DRIE)"] = build_nyc_rent_freeze_rule_ir(
                    repo,
                    case.jurisdiction,
                    case.as_of_date,
                    has_senior_62_or_disabled_adult=True,
                    as_of_recorded=case.as_of_recorded,
                )
            except (ValueError, KeyError):
                pass

    return CompiledHouseholdIRBundle(
        jurisdiction=case.jurisdiction,
        chain=chain,
        as_of_date=case.as_of_date,
        primary_id=pid0,
        other_snap_wages_cents=other_snap_w,
        snap_unearned_cents=snap_u,
        other_magi_wages_cents=other_magi_w,
        magi_unearned_cents=magi_u,
        other_filer_annual_earned_cents=other_filer_earn,
        filer_annual_unearned_cents=filer_u_yr,
        filer_annual_inv_cents=filer_inv_yr,
        pa_sp_extra_elig_cents=pa_sp_extra,
        pa_sp_unearned_cents=pa_sp_unearned,
        all_other_wages_annual_cents=all_other_w_yr,
        all_unearned_annual_cents=all_u_yr,
        rent_cents=rent_c,
        sua_cents=sua_c,
        medical_cents=med_c,
        dep_care_cents=dep_c,
        child_support_cents=cs_c,
        resources_cents=res_c,
        internet_fee_cents=max(0, case.internet_fee_included_in_utility_cents),
        water_bill_cents=max(0, int(getattr(case, "monthly_water_bill_cents", 0) or 0)),
        retirement_contrib_annual_cents=ret_contrib_yr,
        primary_is_abd=primary_abd,
        include_tanf_in_snap=bool(getattr(case, "include_tanf_in_snap_unearned", False)),
        has_amt_oos=case.has_amt_qbi_cap_gains_or_itemized_deductions,
        specs=specs,
        program_resources_cents=prog_res_map or None,
        ui_q1_cents=max(0, primary.base_period_q1_wages_cents or 0),
        ui_q2_cents=max(0, primary.base_period_q2_wages_cents or 0),
        ui_q3_cents=max(0, primary.base_period_q3_wages_cents or 0),
        ui_q4_cents=max(0, primary.base_period_q4_wages_cents or 0),
        ui_abp_cents=max(0, primary.alternate_base_period_recent_quarter_wages_cents or 0),
    )


