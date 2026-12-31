from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.jurisdiction_calendar import (
    today_in_requested_jurisdiction,
)
from policy_system.decide_eligibility.verification.prover_models import (
    DocumentSufficiencyProof,
    ProofRequirementCategory,
)
from policy_system.stored_records.repository import WorkflowRole
from policy_system.work_a_case.notices.generator import NoticeLintReport
from policy_system.work_a_case.quality_control.pre_issuance import PayFrequency

EXTERNAL_AI_CONSENT_DISCLOSURE = (
    "By setting this to true, you attest that the document owner explicitly agreed, after being "
    "told that the uploaded file may contain personal, tax, income, or identity information and "
    "will be sent to the configured third-party AI provider (Anthropic or Gemini) for extraction. "
    "Extracted values remain unconfirmed until a human reviews them. Required for "
    "multimodal_zero_ocr."
)


def new_unlinked_upload_identifiers() -> tuple[str, str]:
    """Create opaque staging identifiers without linking an upload to a case."""
    return (
        f"unlinked-case-{uuid4().hex}",
        f"unlinked-person-{uuid4().hex}",
    )


FTI_FORM_TYPES: frozenset[str] = frozenset(
    {
        "W-2",
        "1099-NEC",
        "1099-MISC",
        "1099-G",
        "SSA-1099",
        "1095-A",
        "1098-T",
        "13614-C",
        "Schedule_C",
        "Schedule_SE",
    }
)

DOCTYPE_CROSS_PROGRAM_MAP: dict[str, list[str]] = {
    "paystub": ["SNAP", "Medicaid", "CHIP", "LIHEAP", "PA Schedule SP Tax Forgiveness"],
    "employer_statement": ["SNAP", "Medicaid", "CHIP", "LIHEAP"],
    "self_employment_ledger": ["SNAP", "Medicaid", "CHIP", "EITC", "VITA"],
    "drivers_license": ["SNAP", "Medicaid", "LIHEAP", "VITA", "Philadelphia Homestead Exemption"],
    "state_photo_id": ["SNAP", "Medicaid", "LIHEAP", "VITA"],
    "school_or_work_id": ["SNAP", "Medicaid", "CHIP"],
    "pr_birth_certificate": ["SNAP", "Medicaid", "CHIP", "Cross Program"],
    "us_birth_certificate": ["SNAP", "Medicaid", "CHIP", "Child Tax Credit"],
    "ssn_card": ["VITA", "EITC", "Child Tax Credit", "Additional Child Tax Credit"],
    "immigration_save_doc": ["SNAP", "Medicaid", "CHIP"],
    "lease_or_rent_receipt": [
        "SNAP",
        "Pennsylvania Property Tax Rent Rebate Program",
        "LIHEAP",
    ],
    "utility_bill": ["SNAP", "LIHEAP", "Philadelphia Homestead Exemption"],
    "medical_bill_or_rx": ["SNAP"],
    "dependent_care_receipt": ["SNAP"],
    "child_support_order_and_receipt": ["SNAP"],
    "abawd_work_hours_log": ["SNAP"],
    "disability_or_ssi_award": [
        "SNAP",
        "Medicaid",
        "Pennsylvania Property Tax Rent Rebate Program",
    ],
    "phl_property_deed": [
        "Philadelphia Homestead Exemption",
        "Philadelphia Longtime Owner Occupants Program",
    ],
    "phl_opa_tax_bill": [
        "Philadelphia Homestead Exemption",
        "Philadelphia Longtime Owner Occupants Program",
        "Pennsylvania Property Tax Rent Rebate Program",
    ],
    "W-2": [
        "VITA",
        "EITC",
        "Child Tax Credit",
        "Additional Child Tax Credit",
        "State Earned Income Tax Credit",
        "PA Schedule SP Tax Forgiveness",
        "Philadelphia Wage Tax Refund",
    ],
    "1099-NEC": ["VITA", "EITC", "PA Schedule SP Tax Forgiveness"],
    "1099-MISC": ["VITA", "PA Schedule SP Tax Forgiveness"],
    "1099-G": ["VITA", "SNAP", "Medicaid"],
    "SSA-1099": ["VITA", "Pennsylvania Property Tax Rent Rebate Program"],
    "1095-A": ["VITA", "ACA Marketplace and Premium Tax Credit"],
    "1098-T": ["VITA", "SNAP", "Medicaid", "ACA Marketplace and Premium Tax Credit"],
    "13614-C": ["VITA", "EITC", "Child Tax Credit", "SNAP", "Medicaid", "LIHEAP"],
    "Schedule_C": ["VITA", "EITC"],
    "Schedule_SE": ["VITA"],
}

DOCTYPE_DEFAULT_PROOF_TYPE: dict[str, ProofRequirementCategory] = {
    "paystub": "income_verification",
    "employer_statement": "income_verification",
    "self_employment_ledger": "income_verification",
    "drivers_license": "identity_verification",
    "state_photo_id": "identity_verification",
    "school_or_work_id": "identity_verification",
    "pr_birth_certificate": "citizenship_or_birth_record",
    "us_birth_certificate": "citizenship_or_birth_record",
    "ssn_card": "tax_document",
    "immigration_save_doc": "citizenship_or_birth_record",
    "lease_or_rent_receipt": "shelter_expense",
    "utility_bill": "utility_expense",
    "medical_bill_or_rx": "medical_expense",
    "dependent_care_receipt": "dependent_care_expense",
    "child_support_order_and_receipt": "child_support_expense",
    "abawd_work_hours_log": "abawd_work_requirement",
    "disability_or_ssi_award": "abawd_exemption",
    "phl_property_deed": "residence_verification",
    "phl_opa_tax_bill": "residence_verification",
    "W-2": "tax_document",
    "1099-NEC": "tax_document",
    "1099-MISC": "tax_document",
    "1099-G": "tax_document",
    "SSA-1099": "tax_document",
    "1095-A": "tax_document",
    "1098-T": "tax_document",
    "13614-C": "tax_document",
    "Schedule_C": "tax_document",
    "Schedule_SE": "tax_document",
}

ReviewAction = Literal["approve", "reject", "request_reupload"]
IRCAuthorityCode = Literal["6103_l_7", "6103_l_21", "7216_vita"]
OverrideRationaleCode = Literal[
    "IMAGE_ARTIFACT_MISREAD",
    "EMPLOYER_COLLATERAL_CONTACT",
    "GOOD_CAUSE_42_CFR_435_952_C_3",
    "QUESTIONABLE_RESOLVED_PA_578_3",
    "VITA_SOURCE_DOC_VERIFIED",
]
FieldDisposition = Literal["UNREVIEWED", "CONFIRMED", "CORRECTED", "REJECTED"]


class BoundingBox2D(BaseModel):
    """
    Normalized 0..1000 2D bounding box `[ymin, xmin, ymax, xmax]` (top-left origin `[0, 0]`)
    aligned with Gemini Bounding Box Detection and server/ports/DocumentVerificationPort.ts.
    """

    page_number: int = Field(default=1, ge=1)
    ymin: int = Field(..., ge=0, le=1000)
    xmin: int = Field(..., ge=0, le=1000)
    ymax: int = Field(..., ge=0, le=1000)
    xmax: int = Field(..., ge=0, le=1000)

    @model_validator(mode="after")
    def _validate_extent(self) -> BoundingBox2D:
        if self.ymin >= self.ymax:
            raise ValueError(f"Invalid box_2d vertical bounds: ymin ({self.ymin}) must be < ymax ({self.ymax}).")
        if self.xmin >= self.xmax:
            raise ValueError(f"Invalid box_2d horizontal bounds: xmin ({self.xmin}) must be < xmax ({self.xmax}).")
        return self

    def as_array(self) -> list[int]:
        return [self.ymin, self.xmin, self.ymax, self.xmax]


class GroundedExtractedField(BaseModel):
    """Per-field zero-OCR extraction record carrying spatial coordinates, confidence, and rule links."""

    field_name: str
    raw_display_text: str
    normalized_int_or_iso: int | str
    confidence_bps: int = Field(default=9600, ge=0, le=10_000)
    box_2d: BoundingBox2D | None = None
    verdict_status: Literal["SAT", "UNSAT", "NEEDS_REVIEW"] = "SAT"
    linked_rule_ids: list[str] = Field(default_factory=list)
    disposition: FieldDisposition = "UNREVIEWED"


class ZeroOcrQualityReport(BaseModel):
    passed: bool
    mime_type: str
    byte_length: int
    sha256_digest: str
    page_count: int | None = None
    width_px: int | None = None
    height_px: int | None = None
    sharpness_score: float | None = None
    contrast_span: int | None = None
    issues: list[str] = Field(default_factory=list)
    resident_feedback: str


class PreClassifiedDocument(BaseModel):
    agency_id: str = "pa_dhs"
    owner_sub: str = "anonymous_applicant"
    case_id: str = "case-demo-001"
    person_id: str = "p1"
    jurisdiction: str = "phl"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    application_stage: Literal["initial", "renewal", "change", "expedited"] = "initial"
    document_type: str = "paystub"
    proof_type: ProofRequirementCategory | None = None
    target_programs: list[str] | None = None
    extraction_mode: Literal["multimodal_zero_ocr", "pre_classified"] = "pre_classified"
    external_ai_consent: bool = Field(
        default=False,
        description=EXTERNAL_AI_CONSENT_DISCLOSURE,
    )
    confidence_bps: int = Field(default=9600, ge=0, le=10_000)
    human_confirmed: bool = True
    confirmed_by_role: WorkflowRole = "caseworker"
    has_applicant_name: bool = True
    document_effective_date: date | None = None
    expiration_date: date | None = None
    gross_pay_cents: int | None = None
    pay_frequency: PayFrequency = "biweekly"
    verified_monthly_hours: int | None = None
    has_abawd_exemption_code: bool = False
    reported_monthly_income_cents: int | None = None
    electronic_wage_match_cents: int | None = None
    prior_verified_amount_cents: int | None = None
    income_source_changed: bool = False
    expense_amount_cents: int | None = None
    internet_fee_cents: int = 0
    shelter_is_questionable: bool = False
    claiming_actual_utilities_above_sua: bool = False
    tax_year: int = 2026
    tin_or_last4: str = "9000"
    irc_authority_code: IRCAuthorityCode = "7216_vita"
    irc_7216_consent_signed: bool = False
    w2_box1_wages_cents: int = 0
    w2_box2_fed_withheld_cents: int = 0
    w2_box16_state_wages_cents: int = 0
    w2_box17_state_tax_cents: int = 0
    w2_box18_local_wages_cents: int = 0
    w2_box19_local_tax_cents: int = 0
    w2_box20_locality: str = ""
    nonemployee_comp_cents: int = 0
    unemployment_or_ssa_cents: int = 0
    schedule_c_net_cents: int = 0
    schedule_c_expenses_cents: int = 0
    f1095a_slcsp_annual_cents: int = 0
    f1095a_aptc_annual_cents: int = 0
    f1098t_half_time_student: bool = False
    f1098t_payments_received_cents: int = 0
    f13614c_is_student: bool = False
    f13614c_is_disabled: bool = False
    f13614c_dependent_care_annual_cents: int = 0
    f13614c_retirement_contribution_cents: int = 0
    grounded_fields: list[GroundedExtractedField] = Field(default_factory=list)


class DocumentSubmissionRecord(BaseModel):
    submission_id: str
    agency_id: str = "pa_dhs"
    owner_sub: str = "anonymous_applicant"
    case_id: str
    person_id: str
    jurisdiction_code: str
    document_type: str
    proof_type: ProofRequirementCategory
    counts_for_programs: list[str]
    sha256_digest: str
    mime_type: str
    extraction_mode: Literal["multimodal_zero_ocr", "pre_classified"]
    external_ai_consent: bool = False
    external_ai_authorization_checked_at: datetime | None = None
    external_ai_consent_event_id: str | None = None
    quality_report: ZeroOcrQualityReport
    confidence_bps: int
    document_effective_date: date | None = None
    expiration_date: date | None = None
    extracted_fields: dict[str, Any] = Field(default_factory=dict)
    grounded_fields: list[GroundedExtractedField] = Field(default_factory=list)
    overlay_svg: str = ""
    storage_bucket: str | None = None
    storage_object_key: str | None = None
    worm_retain_until: datetime | None = None
    human_confirmed: bool
    confirmed_by_role: WorkflowRole | None = None
    confirmed_by_sub: str | None = None
    override_rationale_code: OverrideRationaleCode | None = None
    override_hmac_sha256: str | None = None
    review_decision: Literal["pending", "approve", "reject", "request_reupload"] = "pending"
    audit_event_id: str | None = None
    sufficiency: DocumentSufficiencyProof
    created_at: datetime


class FTITaxExtractionRecord(BaseModel):
    fti_extraction_id: str
    agency_id: str = "pa_dhs"
    owner_sub: str = "anonymous_applicant"
    case_id: str
    person_id: str
    jurisdiction_code: str
    form_type: str
    counts_for_programs: list[str]
    tax_year: int
    masked_tin_last4: str
    masked_tin_display: str
    irc_authority_code: IRCAuthorityCode
    irc_7216_consent_signed: bool
    external_ai_consent: bool = False
    external_ai_authorization_checked_at: datetime | None = None
    external_ai_consent_event_id: str | None = None
    confidence_bps: int
    w2_box1_wages_cents: int = 0
    w2_box2_fed_withheld_cents: int = 0
    w2_box16_state_wages_cents: int = 0
    w2_box17_state_tax_cents: int = 0
    w2_box18_local_wages_cents: int = 0
    w2_box19_local_tax_cents: int = 0
    w2_box20_locality: str = ""
    nonemployee_comp_cents: int = 0
    unemployment_or_ssa_cents: int = 0
    schedule_c_net_cents: int = 0
    schedule_c_expenses_cents: int = 0
    f1095a_slcsp_annual_cents: int = 0
    f1095a_aptc_annual_cents: int = 0
    grounded_fields: list[GroundedExtractedField] = Field(default_factory=list)
    overlay_svg: str = ""
    storage_bucket: str | None = None
    storage_object_key: str | None = None
    worm_retain_until: datetime | None = None
    vita_preparer_sub: str | None = None
    vita_quality_reviewer_sub: str | None = None
    override_rationale_code: OverrideRationaleCode | None = None
    override_hmac_sha256: str | None = None
    human_confirmed: bool
    confirmed_by_role: WorkflowRole | None = None
    review_decision: Literal["pending", "approve", "reject", "request_reupload"] = "pending"
    audit_event_id: str | None = None
    quality_report: ZeroOcrQualityReport
    sufficiency: DocumentSufficiencyProof
    created_at: datetime


class DocumentRequirementCard(BaseModel):
    template_id: str
    proof_type: ProofRequirementCategory
    plain_language_title: str
    why_needed: str
    accepted_examples: list[str]
    where_to_get: str
    common_mistakes: list[str]
    counts_for_programs: list[str]
    status: Literal["REQUIRED", "WAIVED_ELECTRONIC", "WAIVED_NOT_QUESTIONABLE", "POSTPONED_EXPEDITED"]
    citation: str
    source_url: str


class RequiredDocumentChecklist(BaseModel):
    jurisdiction: str
    as_of_date: date
    application_stage: str
    cure_window_days: int
    cure_citation: str
    resident_headline: str
    resident_paragraphs: list[str]
    items: list[DocumentRequirementCard]
    lint_report: NoticeLintReport


class DeficiencyCureNotice(BaseModel):
    jurisdiction: str
    as_of_date: date
    cure_window_days: int
    cure_citation: str
    headline: str
    resident_paragraphs: list[str]
    spanish_headline: str | None = None
    spanish_paragraphs: list[str] = Field(default_factory=list)
    spanish_lint_report: NoticeLintReport | None = None
    statutory_citations: list[str]
    lint_report: NoticeLintReport


class DocumentSubmissionEvaluationResponse(BaseModel):
    is_fti_record: bool
    record_id: str
    counts_for_programs: list[str]
    quality_report: ZeroOcrQualityReport
    sufficiency: DocumentSufficiencyProof
    cure_notice: DeficiencyCureNotice | None = None
    submission: DocumentSubmissionRecord | None = None
    fti_extraction: FTITaxExtractionRecord | None = None


class MappedCaseEvaluationResponse(BaseModel):
    applied_record_ids: list[str]
    skipped_unconfirmed_ids: list[str]
    fti_blocked_from_benefits: bool
    fti_gate_explanation: str
    pay_conversion_notes: list[str] = Field(default_factory=list)
    updated_members: list[PersonFact]
    updated_case: DwellingAndCaseFacts
    evaluation: MultiProgramEvaluation


class SufficiencyTelemetryReport(BaseModel):
    total_evaluated: int
    first_pass_sat_count: int
    needs_review_count: int
    unsat_count: int
    fti_segregated_count: int
    operational_submissions_count: int
    first_pass_sufficiency_rate_bps: int
    first_pass_sufficiency_rate_display: str
    by_document_type: dict[str, dict[str, int]] = Field(default_factory=dict)
    by_jurisdiction: dict[str, dict[str, int]] = Field(default_factory=dict)
    top_unsat_rule_ids: list[tuple[str, int]] = Field(default_factory=list)


