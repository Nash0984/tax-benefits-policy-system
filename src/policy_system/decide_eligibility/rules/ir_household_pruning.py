from __future__ import annotations

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.rules.ir_ast import (
    IRProgramName,
)
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    build_ccdf_copay_rule_ir,
    build_chip_rule_ir,
    build_cross_program_ssi_tanf_snap_dag_ir,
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
from policy_system.decide_eligibility.rules.ir_z3 import (
    OpenWorldPruningReport,
    prune_open_world_unknowns,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol

# ============================================================================
# 8. High-Level Household Partial-Fact Pruning & Multi-Program Cliff Bundle
# ============================================================================


def prune_household_program_unknowns(
    repo: PolicyRepositoryProtocol,
    program: IRProgramName,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> OpenWorldPruningReport:
    """
    Maps a household roster + DwellingAndCaseFacts (with any `None` fields left as true
    open-world Unknowns!) onto any of the 15 compiled QF_LIA ProgramRuleSpecs and runs Z3 pruning.
    """
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}
    snap_ids = units.snap_member_ids or [m.person_id for m in members]
    # The MAGI household (Medicaid, CHIP, Basic Health Program, ACA) falls back to every member,
    # the same way the SNAP household does.
    magi_ids = units.magi_member_ids or [m.person_id for m in members]

    all_snap_w = all(by_id[pid].monthly_wages_cents is not None for pid in snap_ids)
    all_snap_u = all(by_id[pid].monthly_unearned_income_cents is not None for pid in snap_ids)
    snap_wages_val: int | None = (
        sum(by_id[pid].monthly_wages_cents or 0 for pid in snap_ids) if all_snap_w else None
    )
    snap_unearned_val: int | None = (
        sum(by_id[pid].monthly_unearned_income_cents or 0 for pid in snap_ids) if all_snap_u else None
    )

    if program == "SNAP":
        has_ed = any(
            by_id[pid].is_elderly_or_disabled
            or by_id[pid].is_permanently_totally_disabled
            or ((_a := by_id[pid].age) is not None and _a >= 60)
            for pid in snap_ids
        )
        has_ipv = any(by_id[pid].has_snap_ipv_or_work_sanction for pid in snap_ids)
        spec, pvals = build_snap_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(snap_ids)),
            has_elderly_or_disabled=has_ed,
            has_ipv_or_sanction=has_ipv,
            is_homeless_with_shelter_costs=case.is_homeless_with_shelter_costs,
            snap_allotment_region=case.snap_allotment_region,
            as_of_recorded=case.as_of_recorded,
        )
        sua_known = (
            case.utility_allowance_tier is not None
            or case.has_heating_cooling_or_liheap_gt_20 is not None
            or case.actual_monthly_utilities_cents is not None
        )
        sua_val: int | None = None
        if sua_known:
            s_c, _, s_err = resolve_snap_utility_allowance(
                repo, case.jurisdiction, case.as_of_date, max(1, len(snap_ids)), case,
                has_elderly_or_disabled=has_ed,
            )
            if s_err is None:
                sua_val = s_c

        med_val: int | None = (
            sum(max(0, by_id[pid].monthly_medical_expenses_cents) for pid in snap_ids)
            if not case.medical_expenses_unknown
            else None
        )
        dep_val: int | None = (
            sum(max(0, by_id[pid].monthly_dependent_care_cents) for pid in snap_ids)
            if not case.dependent_care_unknown
            else None
        )
        cs_val: int | None = (
            sum(max(0, by_id[pid].monthly_child_support_paid_cents) for pid in snap_ids)
            if not case.child_support_unknown
            else None
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "wages_cents": snap_wages_val,
                "unearned_cents": snap_unearned_val,
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "sua_cents": sua_val,
                "medical_cents": med_val,
                "dependent_care_cents": dep_val,
                "child_support_cents": cs_val,
                "countable_resources_cents": case.countable_resources_cents,
                "internet_fee_stripped_cents": max(0, case.internet_fee_included_in_utility_cents),
            },
        )

    if program == "Medicaid":
        adult_cnt = 0
        has_kid = False
        for pid in magi_ids:
            m_age = by_id[pid].age
            if m_age is not None:
                if 19 <= m_age <= 64:
                    adult_cnt += 1
                if m_age < 19:
                    has_kid = True
        spec, pvals = build_medicaid_magi_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(magi_ids)),
            adult_count=max(1, adult_cnt),
            has_dependent_child=has_kid,
            as_of_recorded=case.as_of_recorded,
        )
        all_w = all(by_id[pid].monthly_wages_cents is not None for pid in magi_ids)
        all_u = all(by_id[pid].monthly_unearned_income_cents is not None for pid in magi_ids)
        w_val: int | None = (
            sum(by_id[pid].monthly_wages_cents or 0 for pid in magi_ids)
            if all_w
            else case.electronic_wage_match_monthly_cents
        )
        u_val: int | None = (
            sum(by_id[pid].monthly_unearned_income_cents or 0 for pid in magi_ids) if all_u else None
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "wages_cents": w_val,
                "unearned_cents": u_val,
                "pretax_deductions_cents": (None if case.pretax_deductions_unknown else 0),
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "CHIP":
        has_u19 = any((_a := by_id[pid].age) is not None and _a < 19 for pid in magi_ids)
        spec, pvals = build_chip_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(magi_ids)),
            has_child_under_19=has_u19,
            child_ages=tuple(_a for pid in magi_ids if (_a := by_id[pid].age) is not None and _a < 19),
            county_fips=case.county_fips,
            as_of_recorded=case.as_of_recorded,
        )
        all_w = all(by_id[pid].monthly_wages_cents is not None for pid in magi_ids)
        all_u = all(by_id[pid].monthly_unearned_income_cents is not None for pid in magi_ids)
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "wages_cents": (
                    sum(by_id[pid].monthly_wages_cents or 0 for pid in magi_ids)
                    if all_w
                    else case.electronic_wage_match_monthly_cents
                ),
                "unearned_cents": (
                    sum(by_id[pid].monthly_unearned_income_cents or 0 for pid in magi_ids) if all_u else None
                ),
                "pretax_deductions_cents": (None if case.pretax_deductions_unknown else 0),
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "TANF":
        has_minor = any((_a := m.age) is not None and _a < 18 for m in members)
        spec, pvals = build_tanf_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(snap_ids)),
            has_dependent_child=has_minor,
            tanf_county_group=getattr(case, "tanf_county_group", "group2"),
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "wages_cents": snap_wages_val,
                "unearned_cents": snap_unearned_val,
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "LIHEAP":
        spec, pvals = build_liheap_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(snap_ids)),
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "wages_cents": snap_wages_val,
                "unearned_cents": snap_unearned_val,
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "Child Care Assistance (CCDF)":
        kids_u13 = sum(
            1
            for m in members
            if (_a := m.age) is not None and (_a < 13 or (_a < 19 and (m.is_elderly_or_disabled or m.is_permanently_totally_disabled)))
        )
        spec, pvals = build_ccdf_copay_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(snap_ids)),
            num_children_in_care=kids_u13,
            is_continuing_eligibility=bool(getattr(case, "ccdf_is_continuing_eligibility", False)),
            has_qualifying_work_or_training=True,
            monthly_child_care_cost_cents=sum(max(0, m.monthly_dependent_care_cents) for m in members),
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "wages_cents": snap_wages_val,
                "unearned_cents": snap_unearned_val,
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "SSI":
        primary = next((m for m in members if m.is_primary_applicant), members[0])
        is_abd = (
            1
            if (
                primary.is_elderly_or_disabled
                or primary.is_permanently_totally_disabled
                or ((_pa := primary.age) is not None and _pa >= 65)
            )
            else 0
        )
        spec, pvals = build_ssi_rule_ir(
            repo, case.jurisdiction, case.as_of_date, is_couple=False, as_of_recorded=case.as_of_recorded
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "is_aged_blind_or_disabled": is_abd,
                "wages_cents": primary.monthly_wages_cents,
                "unearned_cents": primary.monthly_unearned_income_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    # Tax unit aggregates shared by EITC, CTC/ACTC, State EITC, PA Schedule SP, PA-1000, Phila Wage Tax
    all_fw = all(by_id[pid].monthly_wages_cents is not None for pid in units.irs_filer_ids)
    earn_yr: int | None = (
        sum(
            (by_id[pid].monthly_wages_cents or 0) * 12
            + max(0, by_id[pid].schedule_c_net_profit_cents or 0)
            for pid in units.irs_filer_ids
        )
        if all_fw
        else None
    )
    all_inv = all(by_id[pid].annual_investment_income_cents is not None for pid in units.irs_filer_ids)
    inv_yr: int | None = (
        sum(by_id[pid].annual_investment_income_cents or 0 for pid in units.irs_filer_ids)
        if all_inv
        else None
    )
    all_fu = all(by_id[pid].monthly_unearned_income_cents is not None for pid in units.irs_filer_ids)
    agi_yr: int | None = (
        earn_yr
        + sum((by_id[pid].monthly_unearned_income_cents or 0) * 12 for pid in units.irs_filer_ids)
        + (inv_yr or 0)
        if (earn_yr is not None and all_fu)
        else None
    )

    if program in ("EITC", "State Earned Income Tax Credit"):
        filer_ages: list[int] = [a for pid in units.irs_filer_ids if (a := by_id[pid].age) is not None]
        age_ok = any(25 <= a < 65 for a in filer_ages) if filer_ages else True
        if program == "EITC":
            spec, pvals = build_federal_eitc_rule_ir(
                repo,
                case.jurisdiction,
                case.as_of_date,
                filing_status=units.irs_filing_status,
                num_qualifying_children=len(units.irs_qualifying_child_ids),
                filer_meets_childless_age_25_to_64=age_ok,
                as_of_recorded=case.as_of_recorded,
            )
        else:
            has_u3 = any((_a := by_id[cid].age) is not None and _a < 3 for cid in units.irs_qualifying_child_ids)
            has_u6 = any((_a := by_id[cid].age) is not None and _a < 6 for cid in units.irs_qualifying_child_ids)
            spec, pvals = build_state_tax_credit_rule_ir(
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
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "annual_earned_income_cents": earn_yr,
                "annual_agi_cents": agi_yr,
                "annual_investment_income_cents": inv_yr,
            },
        )

    if program in ("Child Tax Credit", "Additional Child Tax Credit"):
        seniors = sum(1 for pid in units.irs_filer_ids if (_a := by_id[pid].age) is not None and _a >= 65)
        spec, pvals = build_ctc_actc_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            num_ctc_children=len(units.ctc_qualifying_child_ids),
            senior_filer_count=seniors,
            fixed_regular_tax_override_cents=case.federal_income_tax_liability_cents,
            return_program=program,
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "annual_earned_income_cents": earn_yr,
                "annual_agi_cents": agi_yr,
            },
        )

    if program == "PA Schedule SP Tax Forgiveness":
        num_deps = len(units.irs_qualifying_child_ids) + len(units.irs_other_dependent_ids)
        spec, pvals = build_pa_schedule_sp_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            num_dependents=num_deps,
            as_of_recorded=case.as_of_recorded,
        )
        pa_tax_c: int | None = None
        sp_el_c: int | None = None
        if earn_yr is not None:
            pa_tax_c = earn_yr + (inv_yr or 0)
            sp_el_c = pa_tax_c + sum(
                max(0, by_id[pid].pa_nontaxable_sp_eligibility_income_cents)
                + (
                    0
                    if by_id[pid].unearned_is_ss_or_pension_exempt_from_pa_sp
                    else (by_id[pid].monthly_unearned_income_cents or 0) * 12
                )
                for pid in units.irs_filer_ids
            )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "pa_taxable_income_cents": pa_tax_c,
                "sp_eligibility_income_cents": sp_el_c,
            },
        )

    if program == "Pennsylvania Property Tax Rent Rebate Program":
        qual_ad = any(
            (_a := m.age) is not None and _a >= 65
            or m.is_elderly_or_disabled
            or m.is_permanently_totally_disabled
            for m in members
        )
        spec, pvals = build_pa_ptrr_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            has_qualifying_age_or_disability=qual_ad,
            as_of_recorded=case.as_of_recorded,
        )
        w_all = (
            sum((m.monthly_wages_cents or 0) * 12 for m in members)
            if all(m.monthly_wages_cents is not None for m in members)
            else None
        )
        u_all = (
            sum((m.monthly_unearned_income_cents or 0) * 12 for m in members)
            if all(m.monthly_unearned_income_cents is not None for m in members)
            else None
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "annual_wages_cents": w_all,
                "annual_unearned_cents": u_all,
            },
        )

    if program == "Philadelphia Wage Tax Refund":
        num_deps = len(units.irs_qualifying_child_ids) + len(units.irs_other_dependent_ids)
        spec, pvals = build_phl_wage_tax_refund_rule_ir(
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
        w_yr_phl = (
            sum((by_id[pid].monthly_wages_cents or 0) * 12 for pid in units.irs_filer_ids)
            if all_fw
            else None
        )
        sp_el_phl = (
            (earn_yr or 0)
            + (inv_yr or 0)
            + sum(
                max(0, by_id[pid].pa_nontaxable_sp_eligibility_income_cents)
                + (
                    0
                    if by_id[pid].unearned_is_ss_or_pension_exempt_from_pa_sp
                    else (by_id[pid].monthly_unearned_income_cents or 0) * 12
                )
                for pid in units.irs_filer_ids
            )
            if earn_yr is not None
            else None
        )
        return prune_open_world_unknowns(
            spec,
            pvals,
            {
                "annual_phl_wages_cents": w_yr_phl,
                "sp_eligibility_income_cents": sp_el_phl,
            },
        )

    from policy_system.decide_eligibility.rules.healthcare_ir import (
        build_aca_aptc_rule_ir,
        build_basic_health_program_rule_ir,
        build_medicare_savings_program_rule_ir,
        build_part_d_lis_rule_ir,
    )
    from policy_system.decide_eligibility.rules.housing_and_work_ir import (
        build_lifeline_rule_ir,
        build_pfml_rule_ir,
        build_section8_hcv_rule_ir,
        build_unemployment_insurance_rule_ir,
    )
    from policy_system.decide_eligibility.rules.nutrition_ir import (
        build_school_meals_rule_ir,
        build_summer_ebt_rule_ir,
        build_territory_nap_rule_ir,
        build_wic_rule_ir,
    )
    from policy_system.decide_eligibility.rules.tax_and_local_ir import (
        build_cdctc_rule_ir,
        build_chicago_emergency_rental_rule_ir,
        build_chicago_ubr_rule_ir,
        build_cook_county_ptax_rule_ir,
        build_nyc_fair_fares_rule_ir,
        build_nyc_rent_freeze_rule_ir,
        build_nyc_school_tax_credit_rule_ir,
        build_phl_bsrp_rule_ir,
        build_phl_tap_water_rule_ir,
        build_phl_uesf_rule_ir,
        build_savers_match_rule_ir,
        build_state_ctc_rule_ir,
    )

    hh_sz = max(1, len(snap_ids))
    w_snap: int | None = (
        sum(by_id[i].monthly_wages_cents or 0 for i in snap_ids)
        if all(by_id[i].monthly_wages_cents is not None for i in snap_ids)
        else None
    )
    u_snap: int | None = (
        sum(by_id[i].monthly_unearned_income_cents or 0 for i in snap_ids)
        if all(by_id[i].monthly_unearned_income_cents is not None for i in snap_ids)
        else None
    )
    has_ed_any = any(
        m.is_elderly_or_disabled
        or m.is_permanently_totally_disabled
        or ((_a := m.age) is not None and _a >= 65)
        for m in members
    )

    if program == "Territory Nutrition Assistance (NAP/PAN)":
        spec, pvals = build_territory_nap_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            has_elderly_or_disabled=has_ed_any, as_of_recorded=case.as_of_recorded,
        )
        dep_k: int | None = None if case.dependent_care_unknown else sum(max(0, by_id[i].monthly_dependent_care_cents) for i in snap_ids)
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "dependent_care_cents": dep_k,
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "WIC":
        wic_cnt = sum(1 for m in members if (_a := m.age) is not None and _a < 5)
        spec, pvals = build_wic_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            wic_eligible_member_count=max(1, wic_cnt), as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "adjunct_snap_tanf_medicaid_flag": 0,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "National School Lunch Program":
        sch_kids = sum(1 for m in members if (_a := m.age) is not None and 5 <= _a <= 18)
        spec, pvals = build_school_meals_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            school_age_child_count=max(1, sch_kids), as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "direct_cert_snap_tanf_flag": 0,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "Summer EBT":
        sch_kids = sum(1 for m in members if (_a := m.age) is not None and 5 <= _a <= 18)
        spec, pvals = build_summer_ebt_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            school_age_child_count=max(1, sch_kids), as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "streamlined_cert_snap_tanf_flag": 0,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "Basic Health Program":
        ad_cnt = sum(1 for m in members if (_a := m.age) is not None and 19 <= _a <= 64)
        has_u19 = any((_a := m.age) is not None and _a < 19 for m in members)
        spec, pvals = build_basic_health_program_rule_ir(
            repo, case.jurisdiction, case.as_of_date, max(1, len(magi_ids)),
            adult_count=ad_cnt, has_dependent_child=has_u19, as_of_recorded=case.as_of_recorded,
        )
        pt_v: int | None = None if case.pretax_deductions_unknown else 0
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "pretax_deductions_cents": pt_v,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "ACA Marketplace and Premium Tax Credit":
        ad_cnt = sum(1 for m in members if (_a := m.age) is not None and 19 <= _a <= 64)
        ch_cnt = sum(1 for m in members if (_a := m.age) is not None and _a < 19)
        spec, pvals = build_aca_aptc_rule_ir(
            repo, case.jurisdiction, case.as_of_date, max(1, len(magi_ids)),
            adult_count=ad_cnt, child_count=ch_cnt, has_dependent_child=(ch_cnt > 0),
            as_of_recorded=case.as_of_recorded,
        )
        magi_yr = ((w_snap + u_snap) * 12) if (w_snap is not None and u_snap is not None) else None
        return prune_open_world_unknowns(
            spec, pvals,
            {"annual_magi_cents": magi_yr, "countable_resources_cents": case.countable_resources_cents},
        )

    if program == "Medicare Savings Programs":
        spec, pvals = build_medicare_savings_program_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            is_couple=(len(units.irs_filer_ids) >= 2), has_medicare_beneficiary=has_ed_any,
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {"wages_cents": w_snap, "unearned_cents": u_snap, "countable_resources_cents": case.countable_resources_cents},
        )

    if program == "Part D Low-Income Subsidy":
        spec, pvals = build_part_d_lis_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            is_couple=(len(units.irs_filer_ids) >= 2), has_medicare_beneficiary=has_ed_any,
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {"wages_cents": w_snap, "unearned_cents": u_snap, "countable_resources_cents": case.countable_resources_cents},
        )

    if program == "Section 8 Housing Choice Voucher":
        num_deps = len(units.irs_qualifying_child_ids) + len(units.irs_other_dependent_ids)
        spec, pvals = build_section8_hcv_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            num_dependents=num_deps, has_elderly_or_disabled=has_ed_any, as_of_recorded=case.as_of_recorded,
        )
        dep_k = None if case.dependent_care_unknown else sum(max(0, by_id[i].monthly_dependent_care_cents) for i in snap_ids)
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "rent_cents": case.monthly_rent_or_mortgage_cents,
                "dependent_care_cents": dep_k,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "Lifeline":
        spec, pvals = build_lifeline_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz, as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {
                "wages_cents": w_snap,
                "unearned_cents": u_snap,
                "adjunct_qualifying_program_flag": 0,
                "countable_resources_cents": case.countable_resources_cents,
            },
        )

    if program == "State Individual Income Tax":
        from policy_system.decide_eligibility.rules.state_income_tax_ir import (
            build_state_income_tax_rule_ir,
        )

        num_deps_pit = len(units.irs_qualifying_child_ids) + len(units.irs_other_dependent_ids)
        spec, pvals = build_state_income_tax_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            num_dependents=num_deps_pit,
            state_tax_liability_override_cents=getattr(case, "state_income_tax_liability_override_cents", None),
            as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(spec, pvals, {"annual_agi_cents": agi_yr})

    if program == "Unemployment Insurance":
        prim_u = next((m for m in members if m.is_primary_applicant), members[0])
        has_qtr = any(
            getattr(prim_u, qf) is not None
            for qf in (
                "base_period_q1_wages_cents",
                "base_period_q2_wages_cents",
                "base_period_q3_wages_cents",
                "base_period_q4_wages_cents",
                "alternate_base_period_recent_quarter_wages_cents",
            )
        )
        spec, pvals = build_unemployment_insurance_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            job_separation_reason=prim_u.job_separation_reason,
            use_quarterly_base_period=has_qtr,
            as_of_recorded=case.as_of_recorded,
        )
        if has_qtr:
            return prune_open_world_unknowns(
                spec,
                pvals,
                {
                    "base_period_q1_wages_cents": prim_u.base_period_q1_wages_cents,
                    "base_period_q2_wages_cents": prim_u.base_period_q2_wages_cents,
                    "base_period_q3_wages_cents": prim_u.base_period_q3_wages_cents,
                    "base_period_q4_wages_cents": prim_u.base_period_q4_wages_cents,
                    "alternate_base_period_recent_quarter_wages_cents": prim_u.alternate_base_period_recent_quarter_wages_cents or 0,
                    "current_monthly_wages_cents": prim_u.monthly_wages_cents or 0,
                },
            )
        return prune_open_world_unknowns(
            spec, pvals, {"prior_monthly_wages_cents": w_snap, "current_monthly_wages_cents": 0},
        )

    if program == "Paid Family and Medical Leave":
        prim_p = next((m for m in members if m.is_primary_applicant), members[0])
        has_qtr_p = any(
            getattr(prim_p, qf) is not None
            for qf in (
                "base_period_q1_wages_cents",
                "base_period_q2_wages_cents",
                "base_period_q3_wages_cents",
                "base_period_q4_wages_cents",
                "alternate_base_period_recent_quarter_wages_cents",
            )
        )
        spec, pvals = build_pfml_rule_ir(
            repo,
            case.jurisdiction,
            case.as_of_date,
            qualifying_leave_reason=prim_p.qualifying_leave_reason,
            use_quarterly_base_period=has_qtr_p,
            as_of_recorded=case.as_of_recorded,
        )
        if has_qtr_p:
            return prune_open_world_unknowns(
                spec,
                pvals,
                {
                    "base_period_q1_wages_cents": prim_p.base_period_q1_wages_cents,
                    "base_period_q2_wages_cents": prim_p.base_period_q2_wages_cents,
                    "base_period_q3_wages_cents": prim_p.base_period_q3_wages_cents,
                    "base_period_q4_wages_cents": prim_p.base_period_q4_wages_cents,
                    "alternate_base_period_recent_quarter_wages_cents": prim_p.alternate_base_period_recent_quarter_wages_cents or 0,
                },
            )
        return prune_open_world_unknowns(spec, pvals, {"prior_monthly_wages_cents": w_snap})

    if program == "State Child Tax Credit":
        c_ages = tuple(a for cid in units.irs_qualifying_child_ids if (a := by_id[cid].age) is not None)
        spec, pvals = build_state_ctc_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            filing_status=units.irs_filing_status, child_ages=c_ages, as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(
            spec, pvals,
            {"annual_earned_income_cents": earn_yr, "annual_agi_cents": agi_yr, "annual_investment_income_cents": inv_yr},
        )

    if program == "Child and Dependent Care Tax Credit":
        q_cnt = sum(1 for cid in units.irs_qualifying_child_ids if (a := by_id[cid].age) is not None and a < 13)
        seniors = sum(1 for pid in units.irs_filer_ids if (a := by_id[pid].age) is not None and a >= 65)
        spec, pvals = build_cdctc_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            filing_status=units.irs_filing_status, num_qualifying_individuals=max(1, q_cnt),
            senior_filer_count=seniors, as_of_recorded=case.as_of_recorded,
        )
        care_yr: int | None = None if case.dependent_care_unknown else sum(max(0, m.monthly_dependent_care_cents) * 12 for m in members)
        return prune_open_world_unknowns(
            spec, pvals,
            {"annual_earned_income_cents": earn_yr, "annual_agi_cents": agi_yr, "annual_dependent_care_expenses_cents": care_yr},
        )

    if program == "Saver's Credit and Saver's Match":
        spec, pvals = build_savers_match_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            filing_status=units.irs_filing_status, as_of_recorded=case.as_of_recorded,
        )
        ret_c = getattr(case, "annual_retirement_contribution_cents", None)
        return prune_open_world_unknowns(
            spec, pvals, {"annual_agi_cents": agi_yr, "annual_retirement_contribution_cents": ret_c},
        )

    if program == "Philadelphia Tiered Assistance Program (TAP)":
        spec, pvals = build_phl_tap_water_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            has_special_hardship=bool(getattr(case, "has_special_hardship", False)),
            as_of_recorded=case.as_of_recorded,
        )
        wbill = getattr(case, "monthly_water_bill_cents", None)
        return prune_open_world_unknowns(
            spec, pvals, {"wages_cents": w_snap, "unearned_cents": u_snap, "monthly_water_bill_cents": wbill},
        )

    if program == "Philadelphia Basic Systems Repair Program":
        spec, pvals = build_phl_bsrp_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            is_owner_occupant_with_repair_need=bool(case.is_homeowner_primary_residence),
            as_of_recorded=case.as_of_recorded,
        )
        inc_yr = ((w_snap + u_snap) * 12) if (w_snap is not None and u_snap is not None) else None
        return prune_open_world_unknowns(spec, pvals, {"annual_household_income_cents": inc_yr})

    if program == "Philadelphia Utility Emergency Services Fund":
        spec, pvals = build_phl_uesf_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz, as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(spec, pvals, {"wages_cents": w_snap, "unearned_cents": u_snap})

    if program == "Chicago Utility Billing Relief":
        spec, pvals = build_chicago_ubr_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz, as_of_recorded=case.as_of_recorded,
        )
        wbill = getattr(case, "monthly_water_bill_cents", None)
        return prune_open_world_unknowns(
            spec, pvals, {"wages_cents": w_snap, "unearned_cents": u_snap, "monthly_water_sewer_bill_cents": wbill},
        )

    if program == "Chicago Emergency Rental Assistance":
        spec, pvals = build_chicago_emergency_rental_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz, as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(spec, pvals, {"wages_cents": w_snap, "unearned_cents": u_snap})

    if program == "Cook County Property Tax Relief":
        has_sr = any((_a := m.age) is not None and _a >= 65 for m in members)
        has_dis = any(m.is_elderly_or_disabled or m.is_permanently_totally_disabled for m in members)
        spec, pvals = build_cook_county_ptax_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            is_owner_occupant=bool(case.is_homeowner_primary_residence if case.is_homeowner_primary_residence is not None else True),
            has_senior_65_plus=has_sr, has_disabled_member=has_dis, as_of_recorded=case.as_of_recorded,
        )
        inc_yr = ((w_snap + u_snap) * 12) if (w_snap is not None and u_snap is not None) else None
        return prune_open_world_unknowns(spec, pvals, {"annual_household_income_cents": inc_yr})

    if program == "NYC Fair Fares":
        ad_18_64 = sum(1 for m in members if (_a := m.age) is not None and 18 <= _a <= 64)
        spec, pvals = build_nyc_fair_fares_rule_ir(
            repo, case.jurisdiction, case.as_of_date, hh_sz,
            adults_18_to_64_count=ad_18_64, as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(spec, pvals, {"wages_cents": w_snap, "unearned_cents": u_snap})

    if program == "NYC School Tax Credit":
        spec, pvals = build_nyc_school_tax_credit_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            filing_status=units.irs_filing_status, as_of_recorded=case.as_of_recorded,
        )
        return prune_open_world_unknowns(spec, pvals, {"annual_agi_cents": agi_yr})

    if program == "NYC Rent Freeze (SCRIE/DRIE)":
        sr_or_dis = any(
            ((_a := m.age) is not None and _a >= 62) or m.is_elderly_or_disabled or m.is_permanently_totally_disabled
            for m in members
        )
        spec, pvals = build_nyc_rent_freeze_rule_ir(
            repo, case.jurisdiction, case.as_of_date,
            has_senior_62_or_disabled_adult=sr_or_dis, as_of_recorded=case.as_of_recorded,
        )
        inc_yr = ((w_snap + u_snap) * 12) if (w_snap is not None and u_snap is not None) else None
        return prune_open_world_unknowns(
            spec, pvals, {"annual_household_income_cents": inc_yr, "rent_cents": case.monthly_rent_or_mortgage_cents},
        )

    # CrossProgram_SSI_TANF_SNAP_DAG
    primary = next((m for m in members if m.is_primary_applicant), members[0])
    others = [m for m in members if m.person_id != primary.person_id]
    has_kid = any((_ma := m.age) is not None and _ma < 18 for m in members)
    is_abd = (
        1
        if (
            primary.is_elderly_or_disabled
            or primary.is_permanently_totally_disabled
            or ((_pa := primary.age) is not None and _pa >= 65)
        )
        else 0
    )
    spec, pvals = build_cross_program_ssi_tanf_snap_dag_ir(
        repo,
        case.jurisdiction,
        case.as_of_date,
        max(1, len(members)),
        has_elderly_or_disabled=(is_abd == 1),
        has_dependent_child=has_kid,
        as_of_recorded=case.as_of_recorded,
    )
    other_wages: int | None = (
        sum(m.monthly_wages_cents or 0 for m in others)
        if all(m.monthly_wages_cents is not None for m in others)
        else None
    )
    sua_known = (
        case.utility_allowance_tier is not None
        or case.has_heating_cooling_or_liheap_gt_20 is not None
        or case.actual_monthly_utilities_cents is not None
    )
    sua_dag: int | None = None
    if sua_known:
        sc, _, serr = resolve_snap_utility_allowance(
            repo, case.jurisdiction, case.as_of_date, max(1, len(members)), case,
            has_elderly_or_disabled=(is_abd == 1),
        )
        if serr is None:
            sua_dag = sc

    return prune_open_world_unknowns(
        spec,
        pvals,
        {
            "ssi_aged_blind_disabled": is_abd,
            "ssi_member_wages_cents": primary.monthly_wages_cents,
            "other_household_wages_cents": other_wages,
            "base_other_unearned_cents": primary.monthly_unearned_income_cents,
            "rent_cents": case.monthly_rent_or_mortgage_cents,
            "sua_cents": sua_dag,
            "countable_resources_cents": case.countable_resources_cents,
        },
    )

