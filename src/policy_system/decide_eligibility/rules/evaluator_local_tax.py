from __future__ import annotations

from policy_system.decide_eligibility.rules.evaluator_models import (
    DwellingAndCaseFacts,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.evaluator_params import (
    _require_params,
    phl_wage_tax_withheld_cents,
    resolve_phl_wage_tax_year_rates_ppm,
)
from policy_system.decide_eligibility.rules.household_units import LegalUnitPartition, PersonFact
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class EvaluatorLocalTaxMixin:
    _repo: PolicyRepositoryProtocol

    def _eval_pa_schedule_sp(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing = list(units.irs_missing_facts)
        pa_taxable_cents = 0
        sp_elig_income_cents = 0
        for pid in units.irs_filer_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                w_yr = p.monthly_wages_cents * 12
                sc_yr = max(0, p.schedule_c_net_profit_cents or 0)
                inv_yr = p.annual_investment_income_cents or 0
                pa_taxable_cents += w_yr + sc_yr + inv_yr
                sp_elig_income_cents += w_yr + sc_yr + inv_yr + max(
                    0, p.pa_nontaxable_sp_eligibility_income_cents
                )
            if p.monthly_unearned_income_cents is not None and not (
                p.unearned_is_ss_or_pension_exempt_from_pa_sp
            ):
                sp_elig_income_cents += p.monthly_unearned_income_cents * 12

        if missing:
            return ProgramDetermination(
                program="PA Schedule SP Tax Forgiveness",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing wage or dependent facts for PA Schedule SP Tax Forgiveness.",
            )

        table_dim = (
            "married"
            if units.irs_filing_status == "married_filing_jointly"
            else "unmarried"
        )
        params, err = _require_params(
            self._repo,
            "pa",
            case.as_of_date,
            [
                ("pa_pit_rate_bps", "default"),
                ("pa_sp_base_100_cents", table_dim),
                ("pa_sp_dependent_add_cents", "default"),
                ("pa_sp_decile_step_cents", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="PA Schedule SP Tax Forgiveness",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing PA Schedule SP parameters.",
            )

        pit_bps = params[("pa_pit_rate_bps", "default")].value_int
        base_100 = params[("pa_sp_base_100_cents", table_dim)].value_int
        dep_add = params[("pa_sp_dependent_add_cents", "default")].value_int
        step_250 = params[("pa_sp_decile_step_cents", "default")].value_int
        cite = params[("pa_sp_base_100_cents", table_dim)].citation
        pit_cite = params[("pa_pit_rate_bps", "default")].citation

        num_deps = len(units.irs_qualifying_child_ids) + len(units.irs_other_dependent_ids)
        elig_whole_cents = ((sp_elig_income_cents + 50) // 100) * 100
        limit_100_cents = base_100 + num_deps * dep_add
        limit_10_cents = limit_100_cents + 9 * step_250

        if elig_whole_cents <= limit_100_cents:
            forgiveness_bps = 10_000
        elif elig_whole_cents > limit_10_cents:
            forgiveness_bps = 0
        else:
            steps_over = (elig_whole_cents - limit_100_cents + step_250 - 1) // step_250
            forgiveness_bps = max(0, 10_000 - int(steps_over) * 1_000)

        pa_tax_whole_cents = (((pa_taxable_cents * pit_bps) // 10_000 + 50) // 100) * 100
        forgiven_cents = (((pa_tax_whole_cents * forgiveness_bps) // 10_000 + 50) // 100) * 100
        qualifies = forgiveness_bps >= 1_000

        return ProgramDetermination(
            program="PA Schedule SP Tax Forgiveness",
            status="ELIGIBLE" if qualifies else "INELIGIBLE",
            annual_amount_cents=forgiven_cents,
            monthly_amount_cents=forgiven_cents // 12,
            citations=sorted({cite, pit_cite}),
            worksheet=[
                WorksheetLine(
                    step="pa_sp_eligibility_income",
                    label="PA Schedule SP Line 11 Eligibility Income",
                    amount_cents=elig_whole_cents,
                    citation=cite,
                ),
                WorksheetLine(
                    step="pa_sp_100_threshold",
                    label=f"100% Forgiveness Threshold ({table_dim.title()}, {num_deps} Deps)",
                    amount_cents=limit_100_cents,
                    citation=cite,
                ),
                WorksheetLine(
                    step="pa_sp_10_ceiling",
                    label="10% Forgiveness Maximum Ceiling",
                    amount_cents=limit_10_cents,
                    citation=cite,
                ),
                WorksheetLine(
                    step="pa_sp_forgiveness_bps",
                    label="Tax Forgiveness Percentage (Basis Points)",
                    amount_cents=forgiveness_bps,
                    citation=cite,
                ),
                WorksheetLine(
                    step="pa_gross_pit",
                    label="Gross Pennsylvania Personal Income Tax (3.07%)",
                    amount_cents=pa_tax_whole_cents,
                    citation=pit_cite,
                ),
                WorksheetLine(
                    step="pa_sp_credit",
                    label="PA Schedule SP Tax Forgiveness Credit",
                    amount_cents=forgiven_cents,
                    citation=cite,
                ),
            ],
            reason=(
                f"Qualifies for {forgiveness_bps // 100}% PA Schedule SP Tax Forgiveness "
                f"(${forgiven_cents / 100:,.2f} PA tax forgiven)."
                if qualifies
                else "Eligibility income exceeds the PA Schedule SP 10% forgiveness ceiling."
            ),
        )

    def _eval_vita_scope(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("vita_schedule_c_expense_cap", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="VITA",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing VITA parameters.",
            )

        cap = params[("vita_schedule_c_expense_cap", "default")].value_int
        cite = params[("vita_schedule_c_expense_cap", "default")].citation

        for pid in units.irs_filer_ids:
            filer = by_id[pid]
            if filer.has_rental_or_k1_income:
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    reason="Rental or K-1 income is Out of Scope under IRS Publication 4012.",
                )
            if filer.has_schedule_c_inventory_or_employees:
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    reason=(
                        "Schedule C with inventory or employees is Out of Scope under "
                        "IRS Publication 4012."
                    ),
                )
            if (
                filer.schedule_c_net_profit_cents is not None
                and filer.schedule_c_net_profit_cents < 0
            ):
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    reason="Schedule C net loss is Out of Scope under IRS Publication 4012.",
                )
            if (
                filer.schedule_c_expenses_cents is not None
                and filer.schedule_c_expenses_cents > cap
            ):
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    worksheet=[
                        WorksheetLine(
                            step="schedule_c_expenses",
                            label="Reported Schedule C Expenses",
                            amount_cents=filer.schedule_c_expenses_cents,
                            citation=cite,
                        ),
                        WorksheetLine(
                            step="vita_expense_cap",
                            label="IRS Pub. 4012 Schedule C Expense Limit",
                            amount_cents=cap,
                            citation=cite,
                        ),
                    ],
                    reason=(
                        "Schedule C business expenses exceed the IRS Publication 4012 "
                        "scope limit."
                    ),
                )

        if not case.irc_7216_consent_signed:
            return ProgramDetermination(
                program="VITA",
                status="CONSENT_REQUIRED",
                citations=[cite],
                reason=(
                    "Needs more information: confirm the client signed the consent form to use "
                    "their tax information (26 U.S.C. sec. 7216). The benefit results above do "
                    "not depend on it."
                ),
            )

        return ProgramDetermination(
            program="VITA",
            status="ELIGIBLE",
            citations=[cite],
            reason=(
                "Return is within IRS Publication 4012 VITA scope and IRC sec. 7216 "
                "consent is verified."
            ),
        )

    def _eval_cross_program_refund_shield(
        self,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        if case.federal_tax_refund_cents is None or case.months_since_tax_refund_receipt is None:
            return ProgramDetermination(
                program="Cross Program",
                status="MISSING_FACTS",
                missing_fields=["federal_tax_refund_cents", "months_since_tax_refund_receipt"],
                reason="Tax refund amount or receipt month not reported.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("tax_refund_resource_shield_mos", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Cross Program",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing 26 U.S.C. sec. 6409 parameter.",
            )

        shield_mos = params[("tax_refund_resource_shield_mos", "default")].value_int
        cite = params[("tax_refund_resource_shield_mos", "default")].citation
        excluded = case.months_since_tax_refund_receipt <= shield_mos
        countable_res = 0 if excluded else case.federal_tax_refund_cents

        return ProgramDetermination(
            program="Cross Program",
            status="ELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="countable_income",
                    label="Countable Income from Federal Tax Refund",
                    amount_cents=0,
                    citation=cite,
                ),
                WorksheetLine(
                    step="countable_resource",
                    label="Countable Resource from Federal Tax Refund",
                    amount_cents=countable_res,
                    citation=cite,
                ),
            ],
            reason=(
                "Federal tax refunds are excluded from income and excluded from resources for "
                "12 months under 26 U.S.C. sec. 6409."
            ),
        )

    def _eval_pa_property_tax_rent_rebate(
        self,
        by_id: dict[str, PersonFact],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("pa1000_max_base_rebate_cents", "default"),
                ("pa1000_income_limit_cents", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Pennsylvania Property Tax Rent Rebate Program",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing PA-1000 parameters.",
            )

        max_rebate = params[("pa1000_max_base_rebate_cents", "default")].value_int
        inc_limit = params[("pa1000_income_limit_cents", "default")].value_int
        cite = params[("pa1000_max_base_rebate_cents", "default")].citation

        qualifies_age_or_disability = any(
            (p.age is not None and p.age >= 65)
            or bool(p.is_elderly_or_disabled)
            or bool(p.is_permanently_totally_disabled)
            for p in by_id.values()
        )
        if not qualifies_age_or_disability:
            return ProgramDetermination(
                program="Pennsylvania Property Tax Rent Rebate Program",
                status="INELIGIBLE",
                citations=[cite],
                reason="No claimant age 65+ or adult with disabilities in household.",
            )

        annual_countable = sum(
            ((p.monthly_wages_cents or 0) * 12)
            + (((p.monthly_unearned_income_cents or 0) * 12) // 2)
            for p in by_id.values()
        )
        eligible = annual_countable <= inc_limit
        return ProgramDetermination(
            program="Pennsylvania Property Tax Rent Rebate Program",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            annual_amount_cents=max_rebate if eligible else 0,
            monthly_amount_cents=(max_rebate // 12) if eligible else 0,
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="pa1000_income",
                    label="PA-1000 Countable Income (50% Social Security Excluded)",
                    amount_cents=annual_countable,
                    citation=cite,
                ),
                WorksheetLine(
                    step="pa1000_limit",
                    label="PA-1000 Income Ceiling",
                    amount_cents=inc_limit,
                    citation=cite,
                ),
            ],
            reason=(
                "Eligible for PA-1000 Property Tax/Rent Rebate."
                if eligible
                else "Countable income exceeds PA-1000 ceiling."
            ),
        )

    def _eval_phl_homestead(self, case: DwellingAndCaseFacts) -> ProgramDetermination:
        if case.is_homeowner_primary_residence is None:
            return ProgramDetermination(
                program="Philadelphia Homestead Exemption",
                status="MISSING_FACTS",
                missing_fields=["is_homeowner_primary_residence"],
                reason="Confirm whether property is owner-occupied primary residence.",
            )
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("phl_homestead_exemption_cents", "default"),
                ("phl_real_estate_tax_rate_ppm", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Philadelphia Homestead Exemption",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing Homestead parameters.",
            )

        exemption = params[("phl_homestead_exemption_cents", "default")].value_int
        tax_rate_ppm = params[("phl_real_estate_tax_rate_ppm", "default")].value_int
        cite = params[("phl_homestead_exemption_cents", "default")].citation
        eff_reduction = (
            min(case.property_assessed_value_cents, exemption)
            if case.property_assessed_value_cents is not None
            else exemption
        )
        annual_savings = (
            (eff_reduction * tax_rate_ppm) // 1_000_000
            if case.is_homeowner_primary_residence
            else 0
        )

        return ProgramDetermination(
            program="Philadelphia Homestead Exemption",
            status="ELIGIBLE" if case.is_homeowner_primary_residence else "INELIGIBLE",
            annual_amount_cents=annual_savings,
            monthly_amount_cents=annual_savings // 12,
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="assessment_reduction",
                    label="Assessed Value Reduction",
                    amount_cents=eff_reduction if case.is_homeowner_primary_residence else 0,
                    citation=cite,
                ),
                WorksheetLine(
                    step="estimated_tax_savings",
                    label="Estimated Annual Real Estate Tax Savings",
                    amount_cents=annual_savings,
                    citation=cite,
                ),
            ],
            reason=(
                "Owner-occupied Philadelphia primary residence qualifies "
                "(mutually exclusive with LOOP)."
                if case.is_homeowner_primary_residence
                else "Property is not an owner-occupied primary residence."
            ),
        )

    def _eval_phl_loop(
        self,
        by_id: dict[str, PersonFact],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing: list[str] = []
        if case.is_homeowner_primary_residence is None:
            missing.append("is_homeowner_primary_residence")
        if case.years_owned_and_occupied is None:
            missing.append("years_owned_and_occupied")
        if case.assessment_increase_1yr_bps is None and case.assessment_increase_5yr_bps is None:
            missing.extend(["assessment_increase_1yr_bps", "assessment_increase_5yr_bps"])
        if case.real_estate_taxes_current_or_in_payment_agreement is None:
            missing.append("real_estate_taxes_current_or_in_payment_agreement")

        annual_hh_income = 0
        for pid, p in by_id.items():
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                annual_hh_income += p.monthly_wages_cents * 12 + max(
                    0, p.schedule_c_net_profit_cents or 0
                )
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                annual_hh_income += p.monthly_unearned_income_cents * 12 + (
                    p.annual_investment_income_cents or 0
                )

        if missing:
            return ProgramDetermination(
                program="Philadelphia Longtime Owner Occupants Program",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason=(
                    "Missing homeowner tenure, assessment spike, tax-compliance status, or "
                    "household income facts for LOOP."
                ),
            )

        hh_dim = f"hh_size:{min(10, max(1, len(by_id)))}"
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("phl_loop_min_tenure_years", "default"),
                ("phl_loop_spike_1yr_bps", "default"),
                ("phl_loop_spike_5yr_bps", "default"),
                ("phl_loop_income_limit_cents", hh_dim),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Philadelphia Longtime Owner Occupants Program",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing LOOP parameters.",
            )

        min_yrs = params[("phl_loop_min_tenure_years", "default")].value_int
        spike_1yr = params[("phl_loop_spike_1yr_bps", "default")].value_int
        spike_5yr = params[("phl_loop_spike_5yr_bps", "default")].value_int
        inc_limit = params[("phl_loop_income_limit_cents", hh_dim)].value_int
        cite = params[("phl_loop_income_limit_cents", hh_dim)].citation

        assert case.years_owned_and_occupied is not None
        meets_owner = bool(case.is_homeowner_primary_residence)
        meets_tenure = case.years_owned_and_occupied >= min_yrs
        meets_spike = (
            (case.assessment_increase_1yr_bps or 0) >= spike_1yr
            or (case.assessment_increase_5yr_bps or 0) >= spike_5yr
        )
        meets_taxes = bool(case.real_estate_taxes_current_or_in_payment_agreement)
        meets_income = annual_hh_income <= inc_limit

        eligible = meets_owner and meets_tenure and meets_spike and meets_taxes and meets_income

        if not meets_taxes:
            reason = (
                "Ineligible for LOOP: property taxes must be current or in an "
                "Owner-Occupied Payment Agreement (OOPA) or installment plan."
            )
        elif not meets_income:
            reason = (
                "Ineligible for LOOP: household annual income exceeds the 120% AMI limit "
                "for family size."
            )
        elif eligible:
            reason = (
                "Meets 10-year owner-occupancy, assessment spike, tax-compliance, and 120% AMI "
                "income criteria for LOOP (mutually exclusive with Homestead Exemption)."
            )
        else:
            reason = "Does not meet primary-residence, 10-year tenure, or assessment spike rules."

        return ProgramDetermination(
            program="Philadelphia Longtime Owner Occupants Program",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="loop_household_income",
                    label="Annual Household Income",
                    amount_cents=annual_hh_income,
                    citation=cite,
                ),
                WorksheetLine(
                    step="loop_income_limit",
                    label="LOOP 120% AMI Income Ceiling",
                    amount_cents=inc_limit,
                    citation=cite,
                ),
            ],
            reason=reason,
        )

    def _eval_phl_wage_tax_refund(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        pa_sp_det: ProgramDetermination | None,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        res_dim = "resident" if case.is_phl_resident else "nonresident"
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("phl_wage_tax_reduced_rate_bps", "default")],
            case.as_of_recorded,
        )
        year_rates = resolve_phl_wage_tax_year_rates_ppm(
            self._repo, case.as_of_date, res_dim, case.as_of_recorded
        )
        if err is None and year_rates is None:
            err = f"No verified Philadelphia wage tax rate for {case.as_of_date.year}."
        if err or params is None or year_rates is None:
            return ProgramDetermination(
                program="Philadelphia Wage Tax Refund",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing Philadelphia Wage Tax Refund parameters.",
            )

        red_rec = params[("phl_wage_tax_reduced_rate_bps", "default")]
        reduced_bps = red_rec.value_int
        # The City changes the rate each July 1 (phila.gov Wage Tax: 3.74% from July 1, 2025,
        # 3.735% from July 1, 2026), so a tax year's wages are taxed half at each rate.
        first_half_ppm, second_half_ppm, rate_cites = year_rates
        cites = sorted({red_rec.citation, *rate_cites})

        annual_wages_cents = 0
        missing_wages: list[str] = []
        for pid in units.irs_filer_ids:
            m = by_id[pid]
            if m.monthly_wages_cents is None:
                missing_wages.append(f"{pid}.monthly_wages_cents")
            else:
                annual_wages_cents += m.monthly_wages_cents * 12

        if case.phl_wage_tax_withheld_cents is None and missing_wages:
            return ProgramDetermination(
                program="Philadelphia Wage Tax Refund",
                status="MISSING_FACTS",
                missing_fields=sorted({"phl_wage_tax_withheld_cents", *missing_wages}),
                reason="Missing Philadelphia Wage Tax withheld and wage facts.",
            )

        if case.phl_wage_tax_withheld_cents is None and annual_wages_cents == 0:
            return ProgramDetermination(
                program="Philadelphia Wage Tax Refund",
                status="MISSING_FACTS",
                missing_fields=["phl_wage_tax_withheld_cents"],
                reason="Missing Philadelphia Wage Tax withheld amount.",
            )

        withheld_cents = (
            case.phl_wage_tax_withheld_cents
            if case.phl_wage_tax_withheld_cents is not None
            else phl_wage_tax_withheld_cents(annual_wages_cents, first_half_ppm, second_half_ppm)
        )

        if case.qualifies_for_pa_schedule_sp_override is not None:
            sp_qualifies = case.qualifies_for_pa_schedule_sp_override
        elif pa_sp_det is not None:
            if pa_sp_det.status == "MISSING_FACTS":
                return ProgramDetermination(
                    program="Philadelphia Wage Tax Refund",
                    status="MISSING_FACTS",
                    missing_fields=pa_sp_det.missing_fields,
                    reason="Awaiting PA Schedule SP eligibility facts.",
                )
            sp_qualifies = pa_sp_det.status == "ELIGIBLE"
        else:
            sp_qualifies = False

        discounted_tax_cents = (annual_wages_cents * reduced_bps + 5_000) // 10_000
        refund_cents = max(0, withheld_cents - discounted_tax_cents) if sp_qualifies else 0
        eligible = sp_qualifies and refund_cents > 0

        return ProgramDetermination(
            program="Philadelphia Wage Tax Refund",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            annual_amount_cents=refund_cents,
            monthly_amount_cents=refund_cents // 12,
            citations=cites,
            worksheet=[
                WorksheetLine(
                    step="phl_subject_wages",
                    label="Annual Philadelphia-Taxable Wages",
                    amount_cents=annual_wages_cents,
                    citation=rate_cites[-1],
                ),
                WorksheetLine(
                    step="phl_wage_tax_withheld",
                    label=(
                        f"Philadelphia Wage Tax Withheld "
                        f"({first_half_ppm / 10_000:.3f}% to June 30, "
                        f"{second_half_ppm / 10_000:.3f}% from July 1, {res_dim.title()} Rate)"
                        if first_half_ppm != second_half_ppm
                        else f"Philadelphia Wage Tax Withheld "
                        f"({first_half_ppm / 10_000:.3f}% {res_dim.title()} Rate)"
                    ),
                    amount_cents=withheld_cents,
                    citation="; ".join(rate_cites),
                ),
                WorksheetLine(
                    step="phl_discounted_wage_tax",
                    label="Discounted 1.50% Income-Based Wage Tax",
                    amount_cents=discounted_tax_cents,
                    citation=red_rec.citation,
                ),
                WorksheetLine(
                    step="phl_wage_tax_refund",
                    label="Refundable Wage Tax Above 1.50%",
                    amount_cents=refund_cents,
                    citation=red_rec.citation,
                ),
            ],
            reason=(
                f"Qualifies via PA Schedule SP for 1.50% Philadelphia Wage Tax rate "
                f"(${refund_cents / 100:,.2f} annual refund)."
                if eligible
                else (
                    "Ineligible: taxpayer does not qualify for PA Schedule SP Tax Forgiveness."
                    if not sp_qualifies
                    else "No Philadelphia Wage Tax withheld above the 1.50% discounted rate."
                )
            ),
        )

