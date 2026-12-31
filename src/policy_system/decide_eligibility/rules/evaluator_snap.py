from __future__ import annotations

from typing import Literal

from policy_system.decide_eligibility.rules.evaluator_models import (
    DwellingAndCaseFacts,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.evaluator_params import (
    _require_params,
    resolve_scaled_fpl_monthly_cents,
    resolve_snap_bbce_raised_gross_limit,
    resolve_snap_gross_limit_param,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.household_units import LegalUnitPartition, PersonFact
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    CompiledResourceLedger,
    compile_program_countable_resources,
    compute_snap_mixed_status_and_sanction_budget,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class EvaluatorSnapMixin:
    _repo: PolicyRepositoryProtocol


    def _compile_case_resources(
        self,
        program: Literal[
            "SNAP",
            "SSI",
            "TANF",
            "Medicare Savings Programs",
            "Part D Low-Income Subsidy",
            "Section 8 Housing Choice Voucher",
            "Child Care Assistance (CCDF)",
            "Territory Nutrition Assistance (NAP/PAN)",
        ],
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
        *,
        has_ipv_or_sanction: bool = False,
        is_couple: bool = False,
    ) -> tuple[int | None, CompiledResourceLedger | None]:
        if case.vehicles or case.financial_accounts:
            led = compile_program_countable_resources(
                self._repo,
                program,
                case.jurisdiction,
                case.as_of_date,
                members,
                vehicles=case.vehicles,
                financial_accounts=case.financial_accounts,
                explicit_countable_resources_cents=case.countable_resources_cents,
                federal_tax_refund_cents=case.federal_tax_refund_cents,
                months_since_tax_refund_receipt=case.months_since_tax_refund_receipt,
                has_ipv_or_sanction=has_ipv_or_sanction,
                is_couple=is_couple,
                as_of_recorded=case.as_of_recorded,
            )
            return led.countable_resources_cents, led
        return case.countable_resources_cents, None



    def _eval_snap(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
        *,
        receives_tanf: bool = False,
    ) -> ProgramDetermination:
        snap_ids = list(units.snap_member_ids)
        missing = list(units.snap_missing_facts)
        if case.monthly_rent_or_mortgage_cents is None:
            missing.append("monthly_rent_or_mortgage_cents")
        if (
            case.utility_allowance_tier is None
            and case.has_heating_cooling_or_liheap_gt_20 is None
        ):
            missing.append("has_heating_cooling_or_liheap_gt_20")

        if units.snap_separate_elderly_disabled_candidate and units.snap_other_coresident_ids:
            others_gross = 0
            for oid in units.snap_other_coresident_ids:
                om = by_id[oid]
                if om.monthly_wages_cents is None:
                    missing.append(f"{oid}.monthly_wages_cents")
                else:
                    others_gross += om.monthly_wages_cents
                if om.monthly_unearned_income_cents is None:
                    missing.append(f"{oid}.monthly_unearned_income_cents")
                else:
                    others_gross += om.monthly_unearned_income_cents
            if not missing:
                others_fpl, _, _ = resolve_scaled_fpl_monthly_cents(
                    self._repo,
                    case.jurisdiction,
                    case.as_of_date,
                    len(units.snap_other_coresident_ids),
                    case.as_of_recorded,
                )
                sep_res = self._repo.resolve_parameters(
                    jurisdiction=case.jurisdiction,
                    as_of=case.as_of_date,
                    keys_and_dimensions=[("snap_separate_unit_limit_bps", "default")],
                    as_of_recorded=case.as_of_recorded,
                )
                sep_bps = (
                    sep_res[("snap_separate_unit_limit_bps", "default")].value_int
                    if ("snap_separate_unit_limit_bps", "default") in sep_res
                    else 16_500
                )
                if others_fpl is not None and others_gross > (others_fpl * sep_bps) // 10_000:
                    snap_ids = sorted(set(snap_ids) | set(units.snap_other_coresident_ids))

        wages = 0
        unearned = 0
        medical_cents = 0
        dependent_care_cents = 0
        child_support_cents = 0
        has_elderly_or_disabled = False
        has_ipv_or_sanction = False

        for pid in snap_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                wages += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                unearned += p.monthly_unearned_income_cents
            if "is_elderly_or_disabled" in p.unresolved_facts:
                missing.append(f"{pid}.is_elderly_or_disabled")
            if (
                p.is_elderly_or_disabled
                or p.is_permanently_totally_disabled
                or (p.age is not None and p.age >= 60)
            ):
                has_elderly_or_disabled = True
            if p.has_snap_ipv_or_work_sanction:
                has_ipv_or_sanction = True
            medical_cents += max(0, p.monthly_medical_expenses_cents)
            dependent_care_cents += max(0, p.monthly_dependent_care_cents)
            child_support_cents += max(0, p.monthly_child_support_paid_cents)

        if missing:
            return ProgramDetermination(
                program="SNAP",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason=(
                    "Cannot adjudicate SNAP until unconfirmed household, income, and shelter "
                    "facts are verified (None != $0)."
                ),
            )

        verified_rent_for_nf = max(
            0,
            (case.monthly_rent_or_mortgage_cents or 0)
            - max(0, case.unverified_shelter_expense_cents)
            - max(0, case.internet_fee_included_in_utility_cents),
        )
        snap_budget = compute_snap_mixed_status_and_sanction_budget(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [by_id[pid] for pid in snap_ids],
            list(by_id.values()),
            verified_rent_cents=verified_rent_for_nf,
            abawd_geographic_waiver_active=case.abawd_geographic_waiver_active,
            receives_tanf=receives_tanf,
            as_of_recorded=case.as_of_recorded,
        )
        if snap_budget.effective_snap_household_size == 0:
            return ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                citations=snap_budget.citations or ["7 CFR secs. 273.4, 273.5 & 273.24"],
                reason="; ".join(snap_budget.ineligibility_reasons_by_person.values())
                or "No categorically eligible SNAP household members.",
            )

        has_nonfin_adjust = bool(
            snap_budget.prorated_ineligible_ids
            or snap_budget.excluded_student_ids
            or snap_budget.sanctioned_full_count_ids
        )
        if has_nonfin_adjust:
            wages = snap_budget.countable_wages_cents
            unearned = snap_budget.countable_unearned_cents
            medical_cents = snap_budget.countable_medical_cents
            dependent_care_cents = snap_budget.countable_dependent_care_cents
            child_support_cents = snap_budget.countable_child_support_cents
            has_elderly_or_disabled = any(
                by_id[pid].is_elderly_or_disabled
                or by_id[pid].is_permanently_totally_disabled
                or ((by_id[pid].age or 0) >= 60)
                for pid in snap_budget.eligible_snap_member_ids
            )

        eff_snap_resources, snap_res_ledger = self._compile_case_resources(
            "SNAP",
            list(by_id.values()),
            case,
            has_ipv_or_sanction=has_ipv_or_sanction,
        )

        raw_size = max(1, snap_budget.effective_snap_household_size)
        std_dim = f"hh_size:{min(6, raw_size)}"
        fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            raw_size,
            case.as_of_recorded,
        )
        if fpl_err or fpl_100 is None or fpl_cite is None:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing SNAP FPL parameters.",
            )

        sua_cents, sua_cite, sua_err = resolve_snap_utility_allowance(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            raw_size,
            case,
            has_elderly_or_disabled=has_elderly_or_disabled,
        )
        if sua_err:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=sua_err,
            )

        gross_rec, gross_err = resolve_snap_gross_limit_param(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            has_elderly_or_disabled=has_elderly_or_disabled,
            has_dependent_care=(dependent_care_cents > 0),
            has_earned_income=(wages > 0),
            has_ipv_or_sanction=has_ipv_or_sanction,
            as_of_recorded=case.as_of_recorded,
        )
        if gross_err or gross_rec is None:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=gross_err or "Missing SNAP gross limit parameter.",
            )

        reg_prefix = f"{case.snap_allotment_region}:" if case.snap_allotment_region else ""
        allot_dim_key = f"{reg_prefix}hh_size:{raw_size}" if raw_size <= 8 else f"{reg_prefix}hh_size:8"
        allot_add_key = f"{reg_prefix}each_additional"
        min_dim_key = case.snap_allotment_region or "default"

        allot_specs: list[tuple[str, str]] = (
            [("max_allotment_cents", allot_dim_key)]
            if raw_size <= 8
            else [
                ("max_allotment_cents", allot_dim_key),
                ("max_allotment_cents", allot_add_key),
            ]
        )
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("earned_income_deduction_bps", "default"),
                ("benefit_reduction_rate_bps", "default"),
                ("standard_deduction_cents", std_dim),
                ("excess_shelter_cap_cents", "default"),
                ("min_allotment_1_2_cents", min_dim_key),
                ("snap_medical_deduction_floor_cents", "default"),
                ("snap_homeless_shelter_cap_cents", "default"),
                *allot_specs,
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing SNAP parameters.",
            )

        opt_snap = self._repo.resolve_parameters(
            jurisdiction=case.jurisdiction,
            as_of=case.as_of_date,
            keys_and_dimensions=[
                ("max_allotment_18_plus_cap_cents", min_dim_key),
                ("max_allotment_18_plus_cap_cents", "default"),
                ("state_min_allotment_cents", "default"),
                ("bbce_active", "default"),
                ("bbce_asset_limit_eliminated", "default"),
                ("bbce_asset_limit_cents", "default"),
                ("snap_asset_limit_cents", "elderly_or_disabled" if has_elderly_or_disabled else "general"),
            ],
            as_of_recorded=case.as_of_recorded,
        )
        raised_gross = resolve_snap_bbce_raised_gross_limit(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            has_elderly_or_disabled=has_elderly_or_disabled,
            has_ipv_or_sanction=has_ipv_or_sanction,
            as_of_recorded=case.as_of_recorded,
        )

        if raw_size <= 8:
            max_allot_rec = params[("max_allotment_cents", allot_dim_key)]
            max_allot_cents = max_allot_rec.value_int
            net_cite = max_allot_rec.citation
        else:
            base8_allot = params[("max_allotment_cents", allot_dim_key)]
            add_allot = params[("max_allotment_cents", allot_add_key)]
            max_allot_cents = base8_allot.value_int + (raw_size - 8) * add_allot.value_int
            if raw_size >= 18:
                cap18_rec = opt_snap.get(("max_allotment_18_plus_cap_cents", min_dim_key)) or opt_snap.get(
                    ("max_allotment_18_plus_cap_cents", "default")
                )
                if cap18_rec is not None:
                    max_allot_cents = min(max_allot_cents, cap18_rec.value_int)
            net_cite = base8_allot.citation

        gross_bps = gross_rec.value_int
        gross_cite = gross_rec.citation
        # A higher BBCE gross limit that holds only with resources at or under the BBCE asset limit
        # (Texas and Nebraska for every household, Arkansas for an elderly or disabled one).
        gross_income = wages + unearned
        if raised_gross is not None and eff_snap_resources is not None:
            raised_rec, raised_cap = raised_gross
            if eff_snap_resources <= raised_cap.value_int and raised_rec.value_int > gross_bps:
                gross_bps = raised_rec.value_int
                gross_cite = raised_rec.citation
        max_gross = (fpl_100 * gross_bps) // 10_000
        # With resources unknown, income inside the raised limit leaves the result on that fact.
        needs_resources_for_raised_limit = (
            raised_gross is not None
            and eff_snap_resources is None
            and max_gross < gross_income <= (fpl_100 * raised_gross[0].value_int) // 10_000
        )
        # Broad-based categorical eligibility, 7 CFR 273.2(j)(2): a household in a jurisdiction
        # that runs it, with no disqualified member and gross income within its limit, is
        # categorically eligible. It meets no resource or net income limit (273.2(j)(2)(iii)(A)
        # and (B)), and a one- or two-person household gets at least the minimum benefit
        # ((iii)(C)). A household over the limit, an elderly or disabled one included, is
        # judged under the regular rules.
        bbce_rec = opt_snap.get(("bbce_active", "default"))
        categorically_eligible = (
            bbce_rec is not None
            and bbce_rec.value_int == 1
            and not has_ipv_or_sanction
            and gross_income <= max_gross
        )

        # Non-BBCE-asset-eliminated resource check (using compiled vehicle/account ledger or explicit resources)
        asset_elim_flag = (
            opt_snap[("bbce_asset_limit_eliminated", "default")].value_int
            if ("bbce_asset_limit_eliminated", "default") in opt_snap and categorically_eligible
            else 0
        )
        if asset_elim_flag == 0 and eff_snap_resources is not None:
            fed_ak = ("snap_asset_limit_cents", "elderly_or_disabled" if has_elderly_or_disabled else "general")
            fed_alim = opt_snap[fed_ak].value_int if fed_ak in opt_snap else 300_000
            bbce_alim = (
                opt_snap[("bbce_asset_limit_cents", "default")].value_int
                if ("bbce_asset_limit_cents", "default") in opt_snap and not has_ipv_or_sanction
                else 0
            )
            eff_alim = max(fed_alim, bbce_alim)
            alim_cite = (
                opt_snap[fed_ak].citation
                if fed_ak in opt_snap
                else "7 U.S.C. sec. 2014(g) & 7 CFR sec. 273.8"
            )
            if eff_snap_resources > eff_alim:
                res_cites = sorted({alim_cite, *(snap_res_ledger.citations if snap_res_ledger else [])})
                return ProgramDetermination(
                    program="SNAP",
                    status="INELIGIBLE",
                    citations=res_cites,
                    worksheet=[
                        WorksheetLine(
                            step="countable_resources",
                            label="Countable Household Resources",
                            amount_cents=eff_snap_resources,
                            citation=alim_cite,
                        ),
                        WorksheetLine(
                            step="resource_limit",
                            label="Applicable SNAP Resource Limit",
                            amount_cents=eff_alim,
                            citation=alim_cite,
                        ),
                    ],
                    reason="Countable household resources exceed the applicable SNAP resource limit.",
                )

        worksheet = [
            WorksheetLine(
                step="gross_income",
                label="Countable Monthly Gross Income",
                amount_cents=gross_income,
                citation=gross_cite,
            ),
            WorksheetLine(
                step="gross_limit",
                label=f"Gross Monthly Income Ceiling ({gross_bps // 100}% FPL)",
                amount_cents=max_gross,
                citation=gross_cite,
            ),
        ]

        def resources_decide_the_raised_limit() -> ProgramDetermination:
            # Only called when needs_resources_for_raised_limit holds, so raised_gross is set.
            assert raised_gross is not None
            raised_rec, raised_cap = raised_gross
            return ProgramDetermination(
                program="SNAP",
                status="MISSING_FACTS",
                citations=sorted({gross_cite, raised_rec.citation}),
                worksheet=worksheet,
                missing_fields=["countable_resources_cents"],
                reason=(
                    "Gross income is over the regular limit but within the "
                    f"{raised_rec.value_int // 100}% broad-based categorical eligibility limit, "
                    "which applies only when countable resources are at or under "
                    f"${raised_cap.value_int / 100:,.2f}. Enter the household's countable "
                    "resources."
                ),
            )

        if not has_elderly_or_disabled and gross_income > max_gross:
            if needs_resources_for_raised_limit:
                return resources_decide_the_raised_limit()
            return ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                citations=sorted({gross_cite}),
                worksheet=worksheet,
                reason=(
                    "Countable gross monthly income exceeds the jurisdiction "
                    "gross income limit."
                ),
            )

        eid_bps = params[("earned_income_deduction_bps", "default")].value_int
        std_ded = params[("standard_deduction_cents", std_dim)].value_int
        med_floor_rec = params[("snap_medical_deduction_floor_cents", "default")]
        homeless_cap_rec = params[("snap_homeless_shelter_cap_cents", "default")]

        earned_ded = (wages * eid_bps) // 10_000
        disallowed_med = max(0, case.unverified_medical_expense_cents)
        disallowed_dep = max(0, case.unverified_dependent_care_cents)
        disallowed_cs = max(0, case.unverified_child_support_cents)
        disallowed_shelter = max(0, case.unverified_shelter_expense_cents)
        stripped_internet = max(0, case.internet_fee_included_in_utility_cents)

        verified_medical_cents = max(0, medical_cents - disallowed_med)
        verified_dep_care_cents = max(0, dependent_care_cents - disallowed_dep)
        verified_cs_cents = max(0, child_support_cents - disallowed_cs)

        excess_medical = (
            max(0, verified_medical_cents - med_floor_rec.value_int)
            if has_elderly_or_disabled
            else 0
        )

        adjusted = max(
            0,
            (wages - earned_ded)
            + unearned
            - std_ded
            - excess_medical
            - verified_dep_care_cents
            - verified_cs_cents,
        )

        raw_rent_cents = case.monthly_rent_or_mortgage_cents or 0
        rent_cents = (
            snap_budget.countable_rent_cents
            if snap_budget.prorated_ineligible_ids
            else max(0, raw_rent_cents - disallowed_shelter - stripped_internet)
        )
        if case.is_homeless_with_shelter_costs and rent_cents + sua_cents > 0:
            homeless_ded = min(rent_cents + sua_cents, homeless_cap_rec.value_int)
            raw_excess = max(0, (rent_cents + sua_cents) - (adjusted // 2))
            shelter_cap = params[("excess_shelter_cap_cents", "default")].value_int
            capped_excess = raw_excess if has_elderly_or_disabled else min(raw_excess, shelter_cap)
            excess_shelter = max(homeless_ded, capped_excess)
            shelter_cite = homeless_cap_rec.citation
        else:
            total_shelter = rent_cents + sua_cents
            raw_excess = max(0, total_shelter - (adjusted // 2))
            excess_shelter = (
                raw_excess
                if has_elderly_or_disabled
                else min(raw_excess, params[("excess_shelter_cap_cents", "default")].value_int)
            )
            shelter_cite = sua_cite if (sua_cents > 0 and sua_cite) else net_cite

        net_income = max(0, adjusted - excess_shelter)

        worksheet.extend(
            [
                WorksheetLine(
                    step="earned_income_deduction",
                    label="Earned Income Deduction (20%)",
                    amount_cents=earned_ded,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="standard_deduction",
                    label="Standard Deduction",
                    amount_cents=std_ded,
                    citation=net_cite,
                ),
            ]
        )
        if excess_medical > 0:
            worksheet.append(
                WorksheetLine(
                    step="excess_medical_deduction",
                    label="Elderly/Disabled Excess Medical Deduction (Over $35/mo)",
                    amount_cents=excess_medical,
                    citation=med_floor_rec.citation,
                )
            )
        if verified_dep_care_cents > 0:
            worksheet.append(
                WorksheetLine(
                    step="dependent_care_deduction",
                    label="Out-of-Pocket Dependent Care Deduction",
                    amount_cents=verified_dep_care_cents,
                    citation="7 CFR sec. 273.9(d)(4)",
                )
            )
        if verified_cs_cents > 0:
            worksheet.append(
                WorksheetLine(
                    step="child_support_deduction",
                    label="Legally Obligated Child Support Paid Deduction",
                    amount_cents=verified_cs_cents,
                    citation="7 CFR sec. 273.9(d)(5)",
                )
            )
        total_disallowed_ded = disallowed_med + disallowed_dep + disallowed_cs + disallowed_shelter
        if total_disallowed_ded > 0:
            worksheet.append(
                WorksheetLine(
                    step="unverified_deduction_disallowed_non_denial",
                    label="Unverified Expense Disallowed Without Case Denial",
                    amount_cents=total_disallowed_ded,
                    citation="7 CFR sec. 273.2(f)(3)(ii)",
                )
            )
        if stripped_internet > 0:
            worksheet.append(
                WorksheetLine(
                    step="excluded_internet_fee",
                    label="Internet Service Fee Excluded From Shelter Costs",
                    amount_cents=stripped_internet,
                    citation="P.L. 119-21 sec. 10104 (7 U.S.C. sec. 2014(e)(6))",
                )
            )

        worksheet.extend(
            [
                WorksheetLine(
                    step="excess_shelter_deduction",
                    label="Excess Shelter Deduction",
                    amount_cents=excess_shelter,
                    citation=shelter_cite,
                ),
                WorksheetLine(
                    step="net_income",
                    label="Countable Monthly Net Income",
                    amount_cents=net_income,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="net_limit",
                    label=(
                        "Net Monthly Income Limit (100% FPL): does not apply, because the "
                        "household is categorically eligible"
                        if categorically_eligible
                        else "Net Monthly Income Limit (100% FPL)"
                    ),
                    amount_cents=fpl_100,
                    citation=(
                        "7 CFR sec. 273.2(j)(2)(iii)(B)" if categorically_eligible else fpl_cite
                    ),
                ),
            ]
        )
        if categorically_eligible:
            worksheet.append(
                WorksheetLine(
                    step="categorical_eligibility",
                    label=(
                        "Categorically eligible under broad-based categorical eligibility: no net "
                        "income or resource limit applies"
                    ),
                    amount_cents=0,
                    citation="7 CFR sec. 273.2(j)(2)",
                )
            )

        if net_income > fpl_100 and not categorically_eligible:
            # An elderly or disabled household within a raised limit (Arkansas 165%) is
            # categorically eligible if its resources are within the BBCE asset limit.
            if needs_resources_for_raised_limit:
                return resources_decide_the_raised_limit()
            return ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                citations=sorted({gross_cite, net_cite}),
                worksheet=worksheet,
                reason="Countable net monthly income exceeds 100% Federal Poverty Level.",
            )

        brr_bps = params[("benefit_reduction_rate_bps", "default")].value_int
        expected_contrib = (
            0 if net_income <= 0 else ((net_income * brr_bps + 999_999) // 1_000_000) * 100
        )
        raw_allotment = max(0, max_allot_cents - expected_contrib)
        min_1_2 = params[("min_allotment_1_2_cents", min_dim_key)].value_int
        fed_allotment = min_1_2 if (raw_size <= 2 and raw_allotment < min_1_2) else raw_allotment
        state_min_rec = opt_snap.get(("state_min_allotment_cents", "default"))
        state_supplement_cents = 0
        if fed_allotment > 0 and state_min_rec is not None and fed_allotment < state_min_rec.value_int:
            state_supplement_cents = state_min_rec.value_int - fed_allotment
            allotment = state_min_rec.value_int
        else:
            allotment = fed_allotment

        cites_used = {gross_cite, net_cite, *snap_budget.citations}
        if categorically_eligible:
            cites_used.add("7 CFR sec. 273.2(j)(2)")
        if snap_res_ledger is not None:
            cites_used.update(snap_res_ledger.citations)
            worksheet.append(
                WorksheetLine(
                    step="compiled_countable_resources",
                    label="Compiled Countable SNAP Resources (After Vehicle/Retirement/6409 Exclusions)",
                    amount_cents=snap_res_ledger.countable_resources_cents,
                    citation="7 CFR sec. 273.8(e)-(f)",
                )
            )
        if snap_budget.prorated_ineligible_ids:
            worksheet.append(
                WorksheetLine(
                    step="mixed_status_prorated_share_bps",
                    label=f"7 CFR 273.11(c)(2) Pro-Rata Factor ({snap_budget.proration_numerator}/{snap_budget.proration_denominator})",
                    amount_cents=(snap_budget.proration_numerator * 10_000) // snap_budget.proration_denominator,
                    citation="7 CFR sec. 273.11(c)(2)",
                )
            )
        if sua_cite:
            cites_used.add(sua_cite)
        if excess_medical > 0:
            cites_used.add(med_floor_rec.citation)
        if total_disallowed_ded > 0:
            cites_used.add("7 CFR sec. 273.2(f)(3)(ii)")
        if stripped_internet > 0:
            cites_used.add("P.L. 119-21 sec. 10104 (7 U.S.C. sec. 2014(e)(6))")

        worksheet.extend(
            [
                WorksheetLine(
                    step="expected_contribution",
                    label="30% Household Contribution (Rounded Up)",
                    amount_cents=expected_contrib,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="max_allotment",
                    label="Maximum Monthly Allotment",
                    amount_cents=max_allot_cents,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="monthly_allotment",
                    label="Monthly SNAP Allotment",
                    amount_cents=allotment,
                    citation=(
                        state_min_rec.citation
                        if (state_supplement_cents > 0 and state_min_rec is not None)
                        else net_cite
                    ),
                ),
            ]
        )
        if state_supplement_cents > 0 and state_min_rec is not None:
            cites_used.add(state_min_rec.citation)
            worksheet.append(
                WorksheetLine(
                    step="state_minimum_supplement",
                    label="State SNAP Minimum Benefit Supplement",
                    amount_cents=state_supplement_cents,
                    citation=state_min_rec.citation,
                )
            )

        if case.snap_application_day_of_month is not None:
            from policy_system.work_a_case.quality_control.pre_issuance import (
                prorate_initial_snap_allotment,
            )

            proration = prorate_initial_snap_allotment(
                repo=self._repo,
                jurisdiction=case.jurisdiction,
                as_of_date=case.as_of_date,
                full_monthly_allotment_cents=allotment,
                application_day_of_month=case.snap_application_day_of_month,
                method=case.snap_initial_proration_method,
            )
            cites_used.add(proration.citation)
            worksheet.append(
                WorksheetLine(
                    step="initial_month_prorated_allotment",
                    label=(
                        f"Initial-Month Prorated Allotment "
                        f"(Day {case.snap_application_day_of_month})"
                    ),
                    amount_cents=proration.prorated_issued_cents,
                    citation=proration.citation,
                )
            )

        if allotment <= 0:
            return ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                citations=sorted(cites_used),
                worksheet=worksheet,
                reason=(
                    "The household is categorically eligible, but 30% of its net monthly income "
                    "equals or exceeds the maximum SNAP allotment, so no benefit can be issued; "
                    "a household of three or more gets no minimum benefit."
                    if categorically_eligible
                    else "30% of net monthly income equals or exceeds maximum SNAP allotment."
                ),
            )

        return ProgramDetermination(
            program="SNAP",
            status="ELIGIBLE",
            monthly_amount_cents=allotment,
            annual_amount_cents=allotment * 12,
            citations=sorted(cites_used),
            worksheet=worksheet,
            reason=(
                "Household is categorically eligible: its gross income is within the "
                "broad-based categorical eligibility limit, so no net income or resource limit "
                "applies."
                if categorically_eligible
                else "Household meets SNAP gross and net income standards."
            ),
        )

