"""Which yearly figures may be out of date, and how a page or result says so.

Many figures change every year by law: an index, a cost-of-living adjustment or a yearly
agency table. Several hundred of them hold one amount for several years, because only one
year's source was found. Until each has its own year, a page or result dated after the year
its source covers says which year's amount it uses and that the current one is not confirmed.
The year comes from the source's own words (its citation or quote); where the source names no
year, the note gives the date the figure was last checked instead.

Every dollar figure falls in one of three groups, so a new kind of figure must be placed in one:
YEARLY_BY_LAW changes every year; CHANGED_BY_LEGISLATURE_OR_AGENCY changes only when a
legislature or an agency acts; FIXED is set in law and has not changed in years.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from policy_system.stored_records.repository_models import ParameterRecord

# Plain names for the figures that change every year by law.
YEARLY_BY_LAW: dict[str, str] = {
    "aca_slcsp_adult_monthly_cents": "the benchmark Marketplace premium for an adult",
    "aca_slcsp_child_monthly_cents": "the benchmark Marketplace premium for a child",
    "actc_earned_income_floor_cents": "the Additional Child Tax Credit earned income floor",
    "actc_refundable_cap_cents": "the refundable Child Tax Credit limit",
    "bhp_adult_monthly_value_cents": "the Basic Health Program value",
    "ca_caleitc_max_credit_cents": "the CalEITC maximum credit",
    "ca_caleitc_max_income_cents": "the CalEITC income limit",
    "ca_yctc_max_credit_cents": "the Young Child Tax Credit maximum",
    "ccdf_continuing_exit_3p_monthly_cents": "the child care exit income limit",
    "ccdf_initial_limit_3p_monthly_cents": "the child care entry income limit",
    "ccdf_max_monthly_subsidy_cents": "the child care maximum subsidy",
    "ccdf_per_person_step_monthly_cents": "the child care income limit step per person",
    "eitc_completed_phaseout_cents": "the EITC income limit",
    "eitc_investment_cap_cents": "the EITC investment income limit",
    "eitc_max_credit_cents": "the EITC maximum credit",
    "eitc_phase_out_start_no_children_cents": "the EITC phase-out start",
    "eitc_phase_out_start_with_children_cents": "the EITC phase-out start",
    "excess_shelter_cap_cents": "the SNAP shelter deduction limit",
    "fed_senior_deduction_cents": "the federal senior deduction",
    "fed_standard_deduction_cents": "the federal standard deduction",
    "fed_tax_bracket_upper_cents": "the federal tax brackets",
    "fpl_100_monthly_cents": "the federal poverty level",
    "hcsua_cents": "the heating and cooling utility allowance",
    "liheap_annual_benefit_cents": "the LIHEAP benefit",
    "liheap_territorial_fpg_100_annual_cents": "the poverty guideline for LIHEAP",
    "lis_annual_subsidy_value_cents": "the Extra Help subsidy value",
    "lis_resource_limit_cents": "the Extra Help resource limit",
    "lua_cents": "the limited utility allowance",
    "max_allotment_18_plus_cap_cents": "the SNAP maximum benefit for 18 or more people",
    "max_allotment_cents": "the SNAP maximum benefit",
    "medicaid_magi_disregard_cents": "the Medicaid income disregard",
    "medicaid_parent_caretaker_limit_cents": "the parent and caretaker Medicaid limit",
    "min_allotment_1_2_cents": "the SNAP minimum benefit",
    "mn_wfc_max_credit_cents": "the Minnesota Working Family Credit maximum",
    "mn_wfc_phaseout_start_cents": "the Minnesota Working Family Credit phase-out start",
    "msp_part_b_monthly_premium_cents": "the Medicare Part B premium",
    "msp_qmb_cost_sharing_monthly_cents": "the Medicare cost sharing value",
    "msp_resource_limit_cents": "the Medicare Savings Program resource limit",
    "nap_max_allotment_cents": "the nutrition assistance maximum benefit",
    "nap_net_income_limit_cents": "the nutrition assistance income limit",
    "nap_standard_deduction_cents": "the nutrition assistance standard deduction",
    "nslp_annual_free_value_cents": "the free school meal value",
    "nslp_annual_reduced_value_cents": "the reduced-price school meal value",
    "pa1000_income_limit_cents": "the Property Tax/Rent Rebate income limit",
    "pa_ccdf_smi_85_annual_cents": "the child care state median income limit",
    "pfml_max_weekly_benefit_cents": "the paid leave maximum weekly benefit",
    "savers_25b_10pct_cap_cents": "the Saver's Credit income limits",
    "savers_25b_20pct_cap_cents": "the Saver's Credit income limits",
    "savers_25b_50pct_cap_cents": "the Saver's Credit income limits",
    "savers_match_phaseout_end_cents": "the Saver's Match income limits",
    "savers_match_phaseout_start_cents": "the Saver's Match income limits",
    "sebt_summer_benefit_per_child_cents": "the Summer EBT benefit",
    "sec8_dependent_deduction_annual_cents": "the housing voucher dependent deduction",
    "sec8_elderly_disabled_deduction_annual_cents": "the housing voucher elderly or disabled deduction",
    "sec8_hotma_asset_limit_cents": "the housing voucher asset limit",
    "sec8_hotma_imputed_asset_threshold_cents": "the housing voucher asset income threshold",
    "smd_offset_cents": "the standard medical deduction",
    "smi_100_annual_cents": "the state median income",
    "smi_60_annual_cents": "60% of the state median income",
    "smi_85_annual_cents": "85% of the state median income",
    "snap_asset_limit_cents": "the SNAP resource limit",
    "snap_homeless_shelter_cap_cents": "the SNAP homeless shelter deduction",
    "ssi_able_exclusion_cap_cents": "the ABLE account limit",
    "ssi_fbr_monthly_cents": "the SSI federal benefit rate",
    "ssi_ssp_monthly_cents": "the state SSI supplement",
    "ssi_student_exclusion_annual_cents": "the SSI student earnings exclusion",
    "ssi_student_exclusion_monthly_cents": "the SSI student earnings exclusion",
    "standard_deduction_cents": "the SNAP standard deduction",
    "state_pit_bracket_upper_cents": "the state income tax brackets",
    "state_pit_dependent_exemption_cents": "the state dependent exemption",
    "state_pit_exemption_credit_cents": "the state exemption credit",
    "state_pit_dependent_credit_cents": "the state dependent credit",
    "state_pit_bracket_base_cents": "the state tax at a bracket's lower bound",
    "state_pit_personal_exemption_cents": "the state personal exemption",
    "state_pit_std_deduction_cents": "the state standard deduction",
    "sua_electricity_cents": "the electricity utility allowance",
    "sua_gas_fuel_cents": "the gas utility allowance",
    "sua_sewage_cents": "the sewer utility allowance",
    "sua_trash_cents": "the trash utility allowance",
    "sua_water_cents": "the water utility allowance",
    "tua_cents": "the telephone allowance",
    "ui_max_wba_cents": "the unemployment maximum weekly benefit",
    "ui_taxable_wage_base_cents": "the unemployment taxable wage base",
    "ut_taxpayer_credit_phaseout_start_cents": "the Utah taxpayer credit phase-out start",
    "wa_wftc_max_credit_cents": "the Working Families Tax Credit maximum",
    "wa_wftc_min_credit_cents": "the Working Families Tax Credit minimum",
    "wic_annual_income_limit_cents": "the WIC income limit",
    "wic_monthly_package_per_person_cents": "the WIC food package value",
}

CHANGED_BY_LEGISLATURE_OR_AGENCY = frozenset(
    {
        "bbce_asset_limit_cents",
        "ccdf_asset_limit_cents",
        "cdctc_expense_cap_cents",
        "cdctc_tier1_agi_cents",
        "cdctc_tier2_agi_cents",
        "chi_rap_max_grant_cents",
        "chi_ubr_ref_monthly_bill_cents",
        "cook_disability_eav_cents",
        "cook_homeowner_eav_cents",
        "cook_senior_eav_cents",
        "cook_senior_freeze_annual_value_cents",
        "cook_senior_freeze_income_limit_cents",
        "ctc_max_per_child_cents",
        "nap_resource_limit_cents",
        "ny_escc_older_child_4_16_cents",
        "nyc_eitc_band_threshold_cents",
        "nyc_fair_fares_monthly_per_adult_cents",
        "nyc_rent_freeze_annual_value_cents",
        "nyc_rent_freeze_income_limit_cents",
        "nyc_stc_fixed_cents",
        "nyc_stc_income_limit_cents",
        "nys_household_credit_cents",
        "pa1000_max_base_rebate_cents",
        "pa_sp_base_100_cents",
        "pa_sp_decile_step_cents",
        "pa_sp_dependent_add_cents",
        "pa_tanf_applicant_earned_deduction_cents",
        "pa_tanf_fsa_monthly_cents",
        "pfml_min_base_period_wages_cents",
        "phl_bsrp_max_grant_cents",
        "phl_homestead_exemption_cents",
        "phl_loop_income_limit_cents",
        "phl_tap_min_bill_monthly_cents",
        "phl_tap_ref_monthly_water_cents",
        "phl_uesf_max_grant_cents",
        "pr_eitc_max_credit_cents",
        "pr_eitc_max_income_cents",
        "savers_25b_max_contrib_cents",
        "savers_match_max_contribution_cents",
        "snap_state_additional_vehicle_fmv_exempt_cents",
        "snap_state_first_vehicle_fmv_exempt_cents",
        "state_ctc_max_per_child_cents",
        "state_ctc_phaseout_start_cents",
        "state_eitc_cap_cents",
        "state_min_allotment_cents",
        "state_std_deduction_single_cents",
        "tanf_earned_disregard_flat_cents",
        "tanf_max_grant_cents",
        "tanf_resource_limit_cents",
        "tanf_vehicle_exemption_cents",
        "ui_min_base_period_wages_cents",
        "vita_schedule_c_expense_cap",
    }
)

FIXED = frozenset(
    {
        "doc_expense_change_verify_threshold_cents",
        "doc_income_change_verify_threshold_cents",
        "doc_twn_variance_tolerance_cents",
        "lifeline_monthly_credit_cents",
        "lis_burial_allowance_cents",
        "sec8_min_rent_monthly_cents",
        "snap_initial_proration_min_issuance_cents",
        "snap_medical_deduction_floor_cents",
        "snap_qc_error_tolerance_cents",
        "snap_vehicle_fmv_threshold_cents",
        "snap_vehicle_inaccessible_return_cents",
        "ssi_burial_fund_exclusion_cents",
        "ssi_earned_income_exclusion_cents",
        "ssi_general_income_exclusion_cents",
        "ssi_life_insurance_face_cap_cents",
        "ssi_resource_limit_cents",
    }
)

# A row whose dates cover more than this is held for several years with one amount.
ONE_YEAR_DAYS = 400

_FISCAL = re.compile(r"\bF?FY[\s_-]?(20\d\d|\d\d)(?!\d)", re.IGNORECASE)
_CALENDAR = re.compile(
    r"\b(?:CY|TY|PY|Tax Year|Plan Year|Program Year)\s?(20\d\d)\b", re.IGNORECASE
)
_YEAR = re.compile(r"\b(20\d\d)\b")


@dataclass(frozen=True)
class SourceYear:
    label: str
    first_day: date
    last_day: date


def source_year(row: ParameterRecord) -> SourceYear | None:
    """The year the row's own source covers, read from its citation, quote and address.

    A named fiscal year wins (the federal fiscal year ends September 30), then a named calendar,
    tax or plan year, then a plain year; a plain year is often only the date a page was updated,
    so it counts only when nothing more specific is named. The latest year of the kind found wins.
    """
    text = f"{row.citation} {row.source_quote} {row.source_url}"
    fiscal = [int(m.group(1)) for m in _FISCAL.finditer(text)]
    if fiscal:
        year = max(y if y >= 2000 else 2000 + y for y in fiscal)
        return SourceYear(f"FY{year}", date(year - 1, 10, 1), date(year, 9, 30))
    for pattern in (_CALENDAR, _YEAR):
        years = [int(m.group(1)) for m in pattern.finditer(f"{row.citation} {row.source_quote}")]
        if years:
            year = max(years)
            return SourceYear(str(year), date(year, 1, 1), date(year, 12, 31))
    return None


def held_for_several_years(row: ParameterRecord) -> bool:
    if row.effective_to is None:
        return True
    return (row.effective_to - row.effective_from) > timedelta(days=ONE_YEAR_DAYS)


# Words a correction's citation uses when a year keeps another year's amount because that year's
# own source was not found (migrations 035 and 036); such a row is labelled though it is short.
HELD_AMOUNT_MARKERS = (
    "held until",
    "no source for this year was found",
)


def holds_another_years_amount(row: ParameterRecord) -> bool:
    citation = row.citation.lower()
    return any(marker in citation for marker in HELD_AMOUNT_MARKERS)


def figure_year_note(row: ParameterRecord, as_of: date) -> str | None:
    """The sentence a page or result shows for a yearly figure that may be out of date."""
    name = YEARLY_BY_LAW.get(row.param_key)
    if name is None or not (held_for_several_years(row) or holds_another_years_amount(row)):
        return None
    year = source_year(row)
    if year is not None:
        # Dated inside the source's own year: the amount is the right one. A date before it
        # uses a later year's amount, and a date after it an earlier year's; both get the note.
        if year.first_day <= as_of <= year.last_day:
            return None
        # A federal fiscal year runs October 1 to September 30.
        current = (
            f"FY{as_of.year + 1 if as_of.month >= 10 else as_of.year}"
            if year.label.startswith("FY")
            else str(as_of.year)
        )
        return (
            f"This uses the {year.label} amount of {name}. "
            f"The amount for {current} is not confirmed."
        )
    if as_of.year <= row.checked_date.year:
        return None
    return (
        f"This uses the amount of {name} last checked on {row.checked_date:%B} "
        f"{row.checked_date.day}, {row.checked_date.year}. The amount for {as_of.year} is not confirmed."
    )


def figure_year_notes(rows: list[ParameterRecord], as_of: date) -> list[str]:
    """Each distinct note for the rows, in a steady order."""
    return sorted({note for row in rows if (note := figure_year_note(row, as_of)) is not None})
