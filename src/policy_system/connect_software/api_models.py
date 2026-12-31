from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from policy_system.check_documents.blob_storage import (
    AllowedUploadMime,
)
from policy_system.check_documents.documents import (
    OverrideRationaleCode,
    PreClassifiedDocument,
    ReviewAction,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.evaluator_models import ProrationMethod
from policy_system.decide_eligibility.rules.ex_parte_renewals import (
    DEFAULT_AVS_PROXIMITY_BUFFER_CENTS,
    DEFAULT_REASONABLE_COMPATIBILITY_BPS,
)
from policy_system.decide_eligibility.rules.household_units import PersonRoster
from policy_system.decide_eligibility.rules.ir_ast import IRProgramName
from policy_system.decide_eligibility.rules.jurisdiction_calendar import (
    today_in_requested_jurisdiction,
)
from policy_system.decide_eligibility.verification.prover_denial import (
    BenefitCliffProof,
    Z3DenialProof,
)
from policy_system.decide_eligibility.verification.z3_session import (
    AmbiguityBranchSpec,
    ElectionOptionSpec,
    FactAssertion,
    RemainingUnknownField,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleEvaluation,
)
from policy_system.stored_records.repository import (
    ChapterRevisionDraft,
)
from policy_system.work_a_case.notices.generator import (
    NoticeLanguageMode,
)
from policy_system.work_a_case.quality_control.application_result_checks import ApplicationQCReport
from policy_system.work_a_case.quality_control.statutory_diff import (
    StagedParameterCandidate,
)

AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]


def format_cents_usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    dollars, rem = divmod(abs_cents, 100)
    return f"{sign}${dollars:,}.{rem:02d}"


class AuthorityDrawer(BaseModel):
    citation: str
    title: str
    effective_from: date
    effective_to: date | None = None
    verbatim_authority: str
    source_url: str


class ProgramViewCard(BaseModel):
    program: str
    status: str
    badge_text: str
    monthly_display: str
    annual_display: str
    explanation: str
    practitioner_checklist: str | None = None
    worksheet: list[WorksheetLine] = Field(default_factory=list)
    authority_drawers: list[AuthorityDrawer] = Field(default_factory=list)
    # Yearly figures of this program that hold an earlier year's amount (rules/figure_years.py).
    figure_year_notes: list[str] = Field(default_factory=list)


class HouseholdUnitExplainer(BaseModel):
    snap_unit_summary: str
    irs_tax_unit_summary: str
    medicaid_magi_unit_summary: str


class HumanCenteredEvaluationResponse(BaseModel):
    audience: AudienceLens
    jurisdiction: str
    jurisdiction_chain: list[str]
    as_of_date: date
    headline_summary: str
    combined_monthly_support_cents: int
    combined_annual_tax_credits_cents: int
    next_best_action: str | None = None
    missing_fields_summary: list[str] = Field(default_factory=list)
    remaining_unknown_fields: list[RemainingUnknownField] = Field(default_factory=list)
    pruned_irrelevant_count: int = 0
    snap_z3_proof: Z3DenialProof | None = None
    snap_cliff_proof: BenefitCliffProof | None = None
    program_cards: list[ProgramViewCard]
    household_units: HouseholdUnitExplainer
    copy_ready_case_narrative: str | None = None
    audit_event_id: str | None = None
    application_qc: ApplicationQCReport | None = None
    published_rule_evaluation: PublishedRuleEvaluation | None = None


class PortalPacketExportRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    requested_programs: list[str] | None = None


class AgencySubmissionRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    requested_programs: list[str] | None = None
    agency_id: str = "pa_dhs"
    case_id: str | None = None
    irc_7216_consent_token: str | None = None
    idempotency_key: str | None = None
    dry_run: bool = False


class LifecycleChangeReportingRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts


class ExParteRenewalRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    electronic_monthly_income_cents: int | None = None
    avs_electronic_account_balance_cents: int | None = None
    reasonable_compatibility_bps: int = DEFAULT_REASONABLE_COMPATIBILITY_BPS
    avs_proximity_buffer_cents: int = DEFAULT_AVS_PROXIMITY_BUFFER_CENTS
    snap_certified_active: bool = False
    tanf_certified_active: bool = False
    language: NoticeLanguageMode = "en"


class Z3SessionCreateRequest(BaseModel):
    agency_id: str = "aps-policy-core"
    members: PersonRoster
    case: DwellingAndCaseFacts
    session_id: str | None = None


class Z3SessionTurnRequest(BaseModel):
    session_id: str
    agency_id: str | None = None
    assertions: list[FactAssertion] = Field(default_factory=list)
    programs: list[IRProgramName] | None = None


class Z3AmbiguityRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    branches: list[AmbiguityBranchSpec]


class Z3OptimizeRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    options: list[ElectionOptionSpec] | None = None


class OpenWorldPruneRequest(BaseModel):
    program: IRProgramName = "SNAP"
    members: PersonRoster
    case: DwellingAndCaseFacts

class RuleIREquivalenceRequest(BaseModel):
    program: IRProgramName = "SNAP"
    jurisdiction: str = "pa"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    hh_size: int = Field(3, ge=1, le=20)
    has_elderly_or_disabled: bool = False
    sample_environments: list[dict[str, int]] = Field(default_factory=list)

class CrossProgramDAGEvalRequest(BaseModel):
    jurisdiction: str = "pa"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    hh_size: int = Field(3, ge=1, le=20)
    has_elderly_or_disabled: bool = True
    has_dependent_child: bool = True
    ssi_aged_blind_disabled: int = Field(1, ge=0, le=1)
    ssi_member_wages_cents: int = Field(0, ge=0)
    other_household_wages_cents: int = Field(0, ge=0)
    base_other_unearned_cents: int = Field(0, ge=0)
    rent_cents: int = Field(90_000, ge=0)
    sua_cents: int = Field(88_700, ge=0)
    countable_resources_cents: int = Field(50_000, ge=0)

class RuleIRRecourseRequest(BaseModel):
    jurisdiction: str = "pa"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    hh_size: int = Field(3, ge=1, le=20)
    has_elderly_or_disabled: bool = False
    env: dict[str, int]

class EvaluationRequest(BaseModel):
    audience: AudienceLens = "caseworker"
    members: PersonRoster
    case: DwellingAndCaseFacts


class QCPreIssuanceRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    external_wage_match_cents: int | None = Field(default=None, ge=0)
    # Left blank means the internet fee was not verified; enter 0 when none was included.
    internet_fee_included_in_shelter_cents: int | None = Field(default=None, ge=0)


class ProrateInitialRequest(BaseModel):
    jurisdiction: str = "us"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    full_monthly_allotment_cents: int = Field(..., ge=0)
    application_day_of_month: int = Field(..., ge=1, le=31)
    method: ProrationMethod = "standard_30_day"


class JointCliffRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    max_monthly_wages_cents: int = Field(600_000, ge=50_000, le=2_500_000)
    coarse_step_cents: int = Field(25_000, ge=5_000, le=250_000)


class NoticeGenerationRequest(BaseModel):
    program: str = "SNAP"
    members: PersonRoster
    case: DwellingAndCaseFacts
    enforce_lint_gate: bool = True
    language: NoticeLanguageMode = "en"


class QCFNS380ReviewCreateRequest(BaseModel):
    review_id: str = "qc-rev-001"
    review_number: str = "010001"
    sample_month: str = "11/2026"
    case_id: int = 1001
    agency_id: str = "pa_dhs"
    hoh_name: str | None = "Resident Household"
    contact_email: str | None = "household@example.org"
    original_caseworker_sub: str = "worker-01"
    qc_reviewer_sub: str = "qc-01"
    agency_members: PersonRoster
    agency_case: DwellingAndCaseFacts
    qc_verified_members: PersonRoster
    qc_verified_case: DwellingAndCaseFacts
    section_e_case_narrative: str | None = None
    section_f_worksheet_narrative: str | None = None
    completed_date: date | None = None


class QCFNS380ExportRequest(BaseModel):
    jurisdiction_code: str = "pa"
    federal_fiscal_year: int = 2027
    sample_month: str = "11/2026"
    case_type: Literal["$Active", "$Negative"] = "$Active"
    review_ids: list[str] = Field(default_factory=list)
    allow_non_official_sandbox_preview: bool = False


class SNAPQCSValidateRequest(BaseModel):
    upload_text: str
    authorized_state_fips: str | None = None


class DenialProofRequest(BaseModel):
    program: str = "SNAP"
    members: PersonRoster
    case: DwellingAndCaseFacts


class StatutoryDiffRequestModel(BaseModel):
    diff_id: str = "sdiff_ty2027_rollover"
    agency_id: str = "pa_dhs"
    jurisdiction_code: str = "pa"
    baseline_as_of: date = date(2026, 12, 31)
    candidate_as_of: date = date(2027, 1, 15)
    staged_candidates: list[StagedParameterCandidate] = Field(default_factory=list)


class PhlReliefCompareRequest(BaseModel):
    case: DwellingAndCaseFacts
    prior_assessed_value_cents: int
    members: PersonRoster | None = None


class DocumentChecklistRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts


class DocumentMapToCaseRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    documents: list[PreClassifiedDocument]


class DocumentReviewDecisionRequest(BaseModel):
    record_id: str
    action: ReviewAction
    reviewer_role: Literal["caseworker", "vita_preparer", "policy_editor"] = "caseworker"
    principal_sub: str | None = None
    override_rationale_code: OverrideRationaleCode | None = None
    is_vita_quality_review: bool = False


class DemandFieldsRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    requested_programs: list[str] | None = None
    hint_document_type: str | None = None


class AbductiveRecourseRequest(BaseModel):
    jurisdiction: str = "tx"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    unsat_rule_ids: list[str]
    document_age_days: int | None = None
    verified_monthly_hours: int | None = None
    reported_monthly_income_cents: int | None = None
    electronic_wage_match_cents: int | None = None
    days_until_expiration: int | None = None


class CreateUploadIntentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: PreClassifiedDocument
    expected_mime_type: AllowedUploadMime = "application/pdf"
    expected_sha256: str
    members: PersonRoster | None = None
    case: DwellingAndCaseFacts | None = None


class IRC7216ConsentVerifyRequest(BaseModel):
    token: str
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)


class OIDCTokenExchangeVerifyRequest(BaseModel):
    id_token: str
    code_verifier: str
    expected_code_challenge: str
    code_challenge_method: str = "S256"

class StudioPublishRequest(BaseModel):
    draft: ChapterRevisionDraft
    candidate_params: dict[str, int] | None = None


class ManualSearchResponse(BaseModel):
    status: Literal["VERIFIED", "NO_VERIFIED_AUTHORITY"]
    audience: AudienceLens
    jurisdiction: str
    as_of_date: date
    chapters: list[dict[str, Any]] = Field(default_factory=list)
    message: str | None = None


class ProvenanceSummaryResponse(BaseModel):
    as_of_date: date
    jurisdiction_count: int
    active_chapter_count: int
    active_parameter_count: int
    quote_verified_parameter_count: int
    all_quotes_verified: bool
    default_claude_model: str
    # Programs, credits and tax rules a person can check. Chapter topics that are not a program
    # (REFERENCE_TOPICS) are listed apart, so every page gives one program count.
    programs_covered: list[str]
    reference_topics_covered: list[str] = []


# Chapter topics that hold reference rules shared by programs, not a program a person applies for.
REFERENCE_TOPICS = frozenset({"Cross Program", "State Median Income"})


_TAX_CREDIT_PROGRAMS = frozenset(
    {
        "EITC",
        "Child Tax Credit",
        "Additional Child Tax Credit",
        "State Earned Income Tax Credit",
        "PA Schedule SP Tax Forgiveness",
        "Philadelphia Wage Tax Refund",
    }
)


