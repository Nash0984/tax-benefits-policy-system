from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import AliasChoices, AwareDatetime, BaseModel, Field

from policy_system.decide_eligibility.rules.household_units import LegalUnitPartition
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    FinancialAccountAsset,
    VehicleAsset,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleEvaluation,
    PublishedRuleFact,
)

UtilityAllowanceTier = Literal["hcsua", "lua", "tua", "none"]
# 7 CFR 273.10(a)(1)(ii): the State agency prorates the initial month over a standard 30-day
# month or over the exact length of the calendar month.
ProrationMethod = Literal["standard_30_day", "exact_calendar_month"]


class DwellingAndCaseFacts(BaseModel):
    jurisdiction: str
    as_of_date: date
    # A recorded time without a time zone is ambiguous across servers, so it is rejected.
    as_of_recorded: AwareDatetime | None = None
    monthly_rent_or_mortgage_cents: int | None = None
    has_heating_cooling_or_liheap_gt_20: bool | None = None
    # True when the household's only claim to the heating and cooling utility allowance is an
    # energy assistance (LIHEAP) payment over $20, with no heating or cooling cost of its own.
    # Since P.L. 119-21 sec. 10103 (Food and Nutrition Act sec. 5(e)(6)(C)(iv)), that payment
    # gives the allowance only to a household with an elderly or disabled member.
    heating_cooling_only_from_energy_assistance: bool = False
    utility_allowance_tier: UtilityAllowanceTier | None = None
    is_homeless_with_shelter_costs: bool = False
    snap_application_day_of_month: int | None = None
    snap_initial_proration_method: ProrationMethod = "standard_30_day"
    countable_resources_cents: int | None = None
    federal_income_tax_liability_cents: int | None = None
    has_amt_qbi_cap_gains_or_itemized_deductions: bool = False
    is_homeowner_primary_residence: bool | None = None
    years_owned_and_occupied: int | None = None
    property_assessed_value_cents: int | None = None
    assessment_increase_1yr_bps: int | None = None
    assessment_increase_5yr_bps: int | None = None
    real_estate_taxes_current_or_in_payment_agreement: bool | None = None
    is_phl_resident: bool = True
    phl_wage_tax_withheld_cents: int | None = None
    qualifies_for_pa_schedule_sp_override: bool | None = None
    federal_tax_refund_cents: int | None = None
    months_since_tax_refund_receipt: int | None = None
    irc_7216_consent_signed: bool = False
    application_stage: Literal['initial', 'renewal', 'change', 'expedited'] = 'initial'
    electronic_wage_match_monthly_cents: int | None = None
    shelter_is_questionable: bool = False
    internet_fee_included_in_utility_cents: int = 0
    unverified_shelter_expense_cents: int = 0
    unverified_medical_expense_cents: int = 0
    unverified_dependent_care_cents: int = 0
    unverified_child_support_cents: int = 0
    snap_allotment_region: Literal['urban', 'rural_1', 'rural_2'] | None = None
    snap_sua_region: str | None = None
    actual_monthly_utilities_cents: int | None = None
    medical_expenses_unknown: bool = False
    dependent_care_unknown: bool = False
    child_support_unknown: bool = False
    pretax_deductions_unknown: bool = False
    tanf_county_group: Literal['group1', 'group2', 'group3', 'group4'] = 'group2'
    # Five-digit county FIPS code, where a rule differs by county (California's CHIP limit).
    county_fips: str | None = None
    ccdf_is_continuing_eligibility: bool = False
    include_tanf_in_snap_unearned: bool = False
    has_section8_voucher: bool = False
    monthly_water_bill_cents: int = 0
    annual_retirement_contribution_cents: int = 0
    has_special_hardship: bool = False
    vehicles: list[VehicleAsset] = Field(default_factory=list)
    financial_accounts: list[FinancialAccountAsset] = Field(default_factory=list)
    abawd_geographic_waiver_active: bool = False
    zip_code: str | None = None
    aca_rating_area_age21_slcsp_monthly_cents: int | None = None
    pha_zip_safmr_monthly_cents: int | None = None
    pha_payment_standard_pct_of_fmr: int = 100
    pha_utility_allowance_monthly_cents: int = 0
    state_income_tax_liability_override_cents: int | None = None
    certification_start_date: date | None = None
    months_into_certification: int = 0
    prior_certified_monthly_gross_cents: int | None = None
    # Typed facts for locally published corpus rules, by program code then fact key.
    # GitHub main called this field axiom_facts; both names are accepted.
    published_rule_facts: dict[
        Annotated[str, Field(min_length=1, max_length=120)],
        Annotated[
            dict[Annotated[str, Field(min_length=1, max_length=120)], PublishedRuleFact],
            Field(max_length=128),
        ],
    ] = Field(
        default_factory=dict,
        max_length=128,
        validation_alias=AliasChoices("published_rule_facts", "axiom_facts"),
    )


class WorksheetLine(BaseModel):
    step: str
    label: str
    amount_cents: int
    citation: str


class ProgramDetermination(BaseModel):
    program: str
    status: Literal[
        "ELIGIBLE",
        "INELIGIBLE",
        "MISSING_FACTS",
        "NO_VERIFIED_AUTHORITY",
        "CONSENT_REQUIRED",
        "OUT_OF_SCOPE",
        "RULE_REVIEW_REQUIRED",
    ]
    monthly_amount_cents: int = 0
    annual_amount_cents: int = 0
    reason: str
    missing_fields: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    worksheet: list[WorksheetLine] = Field(default_factory=list)


class DemandDrivenFieldPlan(BaseModel):
    """
    PercepLog backward-chaining goal plan computed from active bi-temporal statutory rules:
    extracts ONLY leaf document fields needed by unresolved eligibility branches.
    """

    jurisdiction: str
    as_of_date: date
    requested_programs: list[str]
    target_fields: list[str] = Field(default_factory=list)
    suppressed_fields: list[str] = Field(default_factory=list)
    postponed_fields: list[str] = Field(default_factory=list)
    medicaid_paper_income_suppressed: bool = False
    snap_expedited_identity_only: bool = False
    pa_shelter_proof_suppressed: bool = False
    z3_relevant_ir_variables: list[str] = Field(default_factory=list)
    z3_pruned_ir_variables: list[str] = Field(default_factory=list)
    program_modalities: dict[str, str] = Field(default_factory=dict)
    rationale: list[str] = Field(default_factory=list)


class MultiProgramEvaluation(BaseModel):
    jurisdiction: str
    jurisdiction_chain: list[str]
    as_of_date: date
    units: LegalUnitPartition
    results: list[ProgramDetermination]
    published_rule_evaluation: PublishedRuleEvaluation | None = None


