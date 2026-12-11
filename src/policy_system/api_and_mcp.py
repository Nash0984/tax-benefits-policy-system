from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from policy_system.auth0_auth import (
    APP_AUTH_ERROR_DETAILS,
    create_auth0_router,
    create_auth0_runtime,
)
from policy_system.axiom_contracts import AxiomEvaluation
from policy_system.chat import (
    ChatRequest,
    ChatTurnResponse,
    GroundedPolicyChatOrchestrator,
    RuleMapRequest,
    RuleMapResponse,
    RuleSuggestionItem,
    TermHelpItem,
    enforce_no_ssn,
)
from policy_system.document_intelligence import (
    MAX_DOCUMENT_BYTES,
    CorrectiveActionRecord,
    DocumentReviewRecord,
    EphemeralStaffSessions,
    PayCandidate,
    StaffIntakeSummary,
    add_document,
    create_intake,
    extract_document,
    get_document,
    refresh_document_conflicts,
    require_document_owner,
    require_intake_owner,
    visible_documents,
    visible_intakes,
)
from policy_system.document_verification import (
    DocumentVerificationContext,
    EvidenceScope,
    ExtractionStatus,
    StaffDocumentRecheckRequest,
    assess_document_context,
)
from policy_system.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
    WorksheetLine,
)
from policy_system.glossary import (
    GlossarySearchRequest,
    UnknownGlossaryJurisdiction,
    list_glossary_terms,
)
from policy_system.mcp_auth import MCPHTTPConfig, load_mcp_http_config
from policy_system.mcp_server import CataloguedMCPServerProtocol
from policy_system.model_providers import ChatProviderStatus, LLMClientProtocol
from policy_system.navigator_services import (
    NAVIGATOR_SERVICES,
    AudienceLens,
    NavigatorGuidance,
    NavigatorServiceArea,
    navigator_guidance,
)
from policy_system.partners import PostgresPartnerStore
from policy_system.policy_authoring import (
    PolicyAuthoringService,
    StudioCheckRequest,
    StudioDraftRequest,
    StudioDraftResponse,
    StudioPublishRequest,
    StudioStatusResponse,
)
from policy_system.public_capabilities import (
    JointCliffRequest,
    JointCliffSchedule,
    NoticeDraft,
    NoticeDraftRequest,
    compute_joint_cliff_schedule,
    generate_notice_draft,
)
from policy_system.public_documents import router as public_document_router
from policy_system.qc import (
    ApplicationQCReport,
    InitialProrationTrace,
    PayConversionTrace,
    PayFrequency,
    PreIssuanceQCReport,
    ProrationMethod,
    convert_pay_to_monthly_cents,
    prorate_initial_snap_allotment,
    run_application_qc_checks,
    run_pre_issuance_qc_check,
)
from policy_system.qc_exports import (
    MAX_EXPORT_REQUEST_BYTES,
    QCExportRequest,
    QCExportValidationError,
    build_snap_qcs_export,
    snap_qcs_schema,
)
from policy_system.repository import (
    AuditChainVerificationReport,
    ChapterRevisionDraft,
    JurisdictionRecord,
    ParameterRecord,
    ParameterRevisionDraft,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    verify_parameter_against_quote,
)
from policy_system.settings import PolicySystemSettings, load_settings
from policy_system.source_evidence import SourceTextRetriever
from policy_system.staff_auth import (
    StaffPrincipal,
    auth0_browser_config,
    can_publish_policy,
    require_roles,
    require_staff_principal,
)
from policy_system.staleness import (
    SourceReport,
    WindowReport,
    audit_parameter_windows,
    check_regulatory_sources,
)
from policy_system.tool_directory import load_tool_directory
from policy_system.ui_pages import render_ui_page
from policy_system.units import PersonRoster
from policy_system.verification import (
    BenefitCliffProof,
    ParameterConsistencyReport,
    PropertyReliefComparison,
    Z3DenialProof,
    compare_phl_homestead_vs_loop_10yr,
    prove_snap_denial_unsat_core,
    solve_snap_gross_income_cliff,
)

_VERIFIED_REFERRALS = [
    {
        "jurisdiction": "us",
        "program": "*",
        "title": "USA.gov benefits finder",
        "description": "Use the federal benefits finder to locate official program and agency "
        "information.",
        "url": "https://www.usa.gov/benefit-finder",
        "source_label": "USA.gov",
        "scope": "general",
    },
    {
        "jurisdiction": "pa",
        "program": "*",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage Pennsylvania health and human services benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "general",
    },
    {
        "jurisdiction": "phl",
        "program": "*",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage Pennsylvania health and human services benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "general",
    },
    {
        "jurisdiction": "ny",
        "program": "*",
        "title": "New York myBenefits",
        "description": "Use New York's official benefits portal.",
        "url": "https://mybenefits.ny.gov/mybenefits/begin",
        "source_label": "New York State",
        "scope": "general",
    },
    {
        "jurisdiction": "nyc",
        "program": "*",
        "title": "New York myBenefits",
        "description": "Use New York's official benefits portal.",
        "url": "https://mybenefits.ny.gov/mybenefits/begin",
        "source_label": "New York State",
        "scope": "general",
    },
    {
        "jurisdiction": "va",
        "program": "*",
        "title": "Virginia CommonHelp",
        "description": "Apply for or manage Virginia assistance programs.",
        "url": "https://commonhelp.virginia.gov/",
        "source_label": "Virginia Department of Social Services",
        "scope": "general",
    },
    {
        "jurisdiction": "pa",
        "program": "snap",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage SNAP and other Pennsylvania benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "program",
    },
    {
        "jurisdiction": "phl",
        "program": "snap",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage SNAP and other Pennsylvania benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "program",
    },
    {
        "jurisdiction": "phl",
        "program": "philadelphia homestead exemption",
        "title": "Philadelphia Homestead Exemption",
        "description": "Read Philadelphia's official Homestead Exemption instructions.",
        "url": "https://www.phila.gov/services/payments-assistance-taxes/taxes/property-and-real-estate-taxes/get-real-estate-tax-relief/get-the-homestead-exemption/",
        "source_label": "City of Philadelphia",
        "scope": "program",
    },
    {
        "jurisdiction": "phl",
        "program": "philadelphia longtime owner occupants program",
        "title": "Philadelphia LOOP",
        "description": "Read Philadelphia's official Longtime Owner Occupants Program "
        "instructions.",
        "url": "https://www.phila.gov/services/payments-assistance-taxes/payment-plans-and-assistance-programs/income-based-programs-for-residents/apply-for-the-longtime-owner-occupants-program-loop/",
        "source_label": "City of Philadelphia",
        "scope": "program",
    },
    {
        "jurisdiction": "us",
        "program": "vita",
        "title": "IRS free tax preparation",
        "description": "Find free tax return preparation assistance through the IRS.",
        "url": "https://www.irs.gov/individuals/free-tax-return-preparation-for-qualifying-taxpayers",
        "source_label": "Internal Revenue Service",
        "scope": "program",
    },
]


def format_cents_usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    dollars, rem = divmod(abs_cents, 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def uncovered_jurisdiction_message(requested: str, covered: list[str], subject: str) -> str:
    """Plain-words 404 text for a jurisdiction the service does not cover."""
    listing = ", ".join(covered) if covered else "none"
    return (
        f"No {subject} are available for '{requested}' because it is not a covered "
        f"jurisdiction. Covered jurisdictions: {listing}. Federal rules apply as the "
        "fallback, so use jurisdiction 'us' for the federal baseline."
    )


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
    missing_fields: list[str] = Field(default_factory=list)
    practitioner_checklist: str | None = None
    worksheet: list[WorksheetLine] = Field(default_factory=list)
    authority_drawers: list[AuthorityDrawer] = Field(default_factory=list)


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
    snap_z3_proof: Z3DenialProof | None = None
    snap_cliff_proof: BenefitCliffProof | None = None
    program_cards: list[ProgramViewCard]
    application_qc: ApplicationQCReport
    household_units: HouseholdUnitExplainer
    copy_ready_case_narrative: str | None = None
    audit_event_id: str | None = None
    navigator_guidance: NavigatorGuidance | None = None
    axiom_evaluation: AxiomEvaluation | None = None


class EvaluationRequest(BaseModel):
    audience: AudienceLens = "public"
    service_area: NavigatorServiceArea | None = None
    members: PersonRoster
    case: DwellingAndCaseFacts


class QCPreIssuanceRequest(BaseModel):
    members: PersonRoster
    case: DwellingAndCaseFacts
    external_wage_match_cents: int | None = Field(default=None, ge=0)
    internet_fee_included_in_shelter_cents: int | None = Field(default=None, ge=0)

class PayConversionRequest(BaseModel):
    raw_pay_cents: int = Field(ge=0)
    frequency: PayFrequency = "biweekly"


class InitialProrationRequest(BaseModel):
    members: PersonRoster = Field(min_length=1)
    case: DwellingAndCaseFacts
    method: ProrationMethod
    application_date: date


class DenialProofRequest(BaseModel):
    program: str = Field(default="SNAP", min_length=1, max_length=120)
    members: PersonRoster = Field(min_length=1)
    case: DwellingAndCaseFacts


class ConfirmDocumentRequest(BaseModel):
    confirmed: bool
    gross_pay_cents: int | None = Field(default=None, ge=0)
    pay_frequency: PayFrequency | None = None
    evidence_revision: str = Field(default="", max_length=64)
    conflict_review_reason: str | None = Field(default=None, min_length=1, max_length=1000)


class DocumentEvaluationRequest(BaseModel):
    members: PersonRoster = Field(min_length=1)
    case: DwellingAndCaseFacts
    member_id: str = Field(min_length=1, max_length=100)
    confirm_replace_monthly_wages: bool = False


class ReviewSampleRequest(BaseModel):
    sample_size: int = Field(ge=1, le=100)
    reviewer_subject: str | None = Field(default=None, min_length=1, max_length=200)


class ReviewDecisionRequest(BaseModel):
    decision: Literal["accepted", "correction_required", "recheck_requested"]
    note: str = Field(default="", max_length=2000)


class NewCorrectiveActionRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=2000)


class CorrectiveActionUpdateRequest(BaseModel):
    status: Literal["open", "resolved"]


class ReferralItem(BaseModel):
    program: str
    jurisdiction: str
    title: str
    description: str
    url: str
    source_label: str
    scope: Literal["program", "general"]


class ReferralResponse(BaseModel):
    program: str
    jurisdiction: str
    referrals: list[ReferralItem]
    message: str


class PhlReliefCompareRequest(BaseModel):
    case: DwellingAndCaseFacts
    prior_assessed_value_cents: int
    members: PersonRoster | None = None




OWNER_PUBLISH_MESSAGE = "Only the signed-in Owner may publish policy revisions."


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
    programs_covered: list[str]


_TAX_CREDIT_PROGRAMS = frozenset(
    {
        "EITC",
        "Child Tax Credit",
        "Additional Child Tax Credit",
        "State Earned Income Tax Credit",
    }
)


class PolicyService:
    def __init__(
        self,
        repo: PolicyRepositoryProtocol,
        llm_client: LLMClientProtocol | None = None,
        settings: PolicySystemSettings | None = None,
        partner_store: PostgresPartnerStore | None = None,
        source_retriever: SourceTextRetriever | None = None,
    ) -> None:
        self._repo = repo
        self.partner_store = partner_store
        resolved_settings = settings or load_settings()
        self._evaluator = MultiProgramEvaluator(repo)
        self._chat = GroundedPolicyChatOrchestrator(
            self,
            llm_client=llm_client,
            settings=resolved_settings,
        )
        self._authoring = PolicyAuthoringService(
            repo,
            self._chat,
            resolved_settings,
            source_retriever=source_retriever,
        )

    def chat_status(self) -> ChatProviderStatus:
        return self._chat.provider_status()

    def suggest_rules(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
    ) -> list[RuleSuggestionItem]:
        return self._chat.suggest_rules(query=query, jurisdiction=jurisdiction, as_of=as_of)

    def list_terms(self, jurisdiction: str, as_of: date) -> list[TermHelpItem]:
        return self._chat.list_terms(jurisdiction=jurisdiction, as_of=as_of)

    def run_grounded_chat(self, req: ChatRequest) -> ChatTurnResponse:
        return self._chat.run_turn(req)

    def validate_chat_provider(self, req: ChatRequest) -> None:
        self._chat.resolve_selected_llm(req)

    def stream_grounded_chat(self, req: ChatRequest) -> Iterator[str]:
        return self._chat.stream_turn_sse(req)

    def build_rule_map(self, req: RuleMapRequest) -> RuleMapResponse:
        return self._chat.build_rule_map(req)

    def provenance_summary(self, as_of: date) -> ProvenanceSummaryResponse:
        jurisdictions = self._repo.list_jurisdictions()
        seen_chapters: dict[str, PolicyChapterRecord] = {}
        for jur in jurisdictions:
            for ch in self._repo.list_chapters(as_of=as_of, jurisdiction=jur.code):
                seen_chapters[ch.chapter_id] = ch

        total_params = 0
        verified_params = 0
        for ch_id in seen_chapters:
            for p in self._repo.list_chapter_parameters(chapter_id=ch_id, as_of=as_of):
                total_params += 1
                if verify_parameter_against_quote(p)[0]:
                    verified_params += 1

        programs = sorted({ch.program for ch in seen_chapters.values()})
        status = self.chat_status()
        return ProvenanceSummaryResponse(
            as_of_date=as_of,
            jurisdiction_count=len(jurisdictions),
            active_chapter_count=len(seen_chapters),
            active_parameter_count=total_params,
            quote_verified_parameter_count=verified_params,
            all_quotes_verified=(total_params == verified_params),
            default_claude_model=status.default_claude_model,
            programs_covered=programs,
        )

    def search_living_manual(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
        audience: AudienceLens = "caseworker",
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> ManualSearchResponse:
        hits = self._repo.search_manual(
            query=query,
            as_of=as_of,
            jurisdiction=jurisdiction,
            program=program,
            as_of_recorded=as_of_recorded,
        )
        if not hits:
            return ManualSearchResponse(
                status="NO_VERIFIED_AUTHORITY",
                audience=audience,
                jurisdiction=jurisdiction,
                as_of_date=as_of,
                message=(
                    "No verified statutory or policy manual section matched your query for "
                    f"'{jurisdiction}' on {as_of}. Escalate to a Policy Supervisor "
                    "rather than guessing."
                ),
            )

        formatted: list[dict[str, Any]] = [
            {
                "chapter_id": ch.chapter_id,
                "slug": ch.slug,
                "program": ch.program,
                "jurisdiction_code": ch.jurisdiction_code,
                "citation": ch.citation,
                "title": ch.title,
                "effective_from": ch.effective_from.isoformat(),
                "effective_to": ch.effective_to.isoformat() if ch.effective_to else None,
                "guidance": ch.public_summary if audience == "public" else ch.practitioner_guide,
                "public_summary": ch.public_summary,
                "practitioner_guide": ch.practitioner_guide if audience != "public" else None,
                "verbatim_authority": ch.verbatim_authority,
                "source_url": ch.source_url,
            }
            for ch in hits
        ]

        return ManualSearchResponse(
            status="VERIFIED",
            audience=audience,
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            chapters=formatted,
        )

    def evaluate_household(self, req: EvaluationRequest) -> HumanCenteredEvaluationResponse:
        recorded_ts = req.case.as_of_recorded or datetime.now(UTC)
        evaluation_case = req.case.model_copy(update={"as_of_recorded": recorded_ts})
        raw_eval = self._evaluator.evaluate_all(req.members, evaluation_case)
        active_chapters = self._repo.list_chapters(
            as_of=req.case.as_of_date,
            jurisdiction=req.case.jurisdiction,
            as_of_recorded=recorded_ts,
        )
        chapters_by_program: dict[str, list[PolicyChapterRecord]] = {}
        for ch in active_chapters:
            chapters_by_program.setdefault(ch.program, []).append(ch)

        response = self._compose_view(req.audience, raw_eval, chapters_by_program)
        response.navigator_guidance = navigator_guidance(req.service_area)
        response.snap_z3_proof = prove_snap_denial_unsat_core(
            self._repo, req.members, evaluation_case,
        )
        response.snap_cliff_proof = solve_snap_gross_income_cliff(
            self._repo, req.members, evaluation_case,
        )

        all_citations = sorted({cite for det in raw_eval.results for cite in det.citations})
        audit_id = self._repo.record_audit_event(
            workflow_role=req.audience,
            jurisdiction=req.case.jurisdiction,
            as_of_date=req.case.as_of_date,
            as_of_recorded=recorded_ts,
            input_payload=cast(dict[str, Any], jsonable_encoder(
                req, exclude={"case": {"axiom_facts"}},
            )),
            decision_output=cast(dict[str, Any], jsonable_encoder(response)),
            citations_used=all_citations,
        )
        response.audit_event_id = audit_id
        return response

    def evaluate_household_ephemeral(
        self,
        req: EvaluationRequest,
    ) -> HumanCenteredEvaluationResponse:
        """Run the existing evaluator without writing household data to audit storage."""
        recorded_ts = req.case.as_of_recorded or datetime.now(UTC)
        raw_eval = self._evaluator.evaluate_all(
            req.members, req.case.model_copy(update={"as_of_recorded": recorded_ts}),
        )
        chapters = self._repo.list_chapters(
            as_of=req.case.as_of_date,
            jurisdiction=req.case.jurisdiction,
            as_of_recorded=recorded_ts,
        )
        chapters_by_program: dict[str, list[PolicyChapterRecord]] = {}
        for chapter in chapters:
            chapters_by_program.setdefault(chapter.program, []).append(chapter)
        response = self._compose_view(req.audience, raw_eval, chapters_by_program)
        response.navigator_guidance = navigator_guidance(req.service_area)
        return response

    def studio_status(self) -> StudioStatusResponse:
        return self._authoring.status()

    def draft_revision_proposal(
        self,
        req: StudioDraftRequest,
    ) -> StudioDraftResponse:
        return self._authoring.draft_revision(req)

    def check_revision(
        self,
        draft: ChapterRevisionDraft | None,
        parameter_candidates: list[ParameterRevisionDraft],
        candidate_params: dict[str, int] | None = None,
    ) -> ParameterConsistencyReport:
        return self._authoring.check_revision(
            draft,
            parameter_candidates,
            candidate_params,
        )

    def publish_revision(
        self,
        draft: ChapterRevisionDraft,
        candidate_params: dict[str, int] | None = None,
        parameter_candidates: list[ParameterRevisionDraft] | None = None,
        *,
        principal: StaffPrincipal | None = None,
    ) -> PolicyChapterRecord:
        return self._authoring.publish_revision(
            draft,
            candidate_params,
            parameter_candidates,
            principal=principal,
        )

    def audit_pre_issuance(self, req: QCPreIssuanceRequest) -> PreIssuanceQCReport:
        ev = self._evaluator.evaluate_all(req.members, req.case)
        return run_pre_issuance_qc_check(
            repo=self._repo,
            evaluation=ev,
            external_wage_match_cents=req.external_wage_match_cents,
            internet_fee_included_in_shelter_cents=req.internet_fee_included_in_shelter_cents,
        )

    def prorate_initial_snap(self, req: InitialProrationRequest) -> InitialProrationTrace:
        evaluation = self._evaluator.evaluate_all(req.members, req.case)
        snap = next((result for result in evaluation.results if result.program == "SNAP"), None)
        if snap is None or snap.status != "ELIGIBLE":
            status = "NO_VERIFIED_AUTHORITY" if snap is None else snap.status
            raise ValueError(
                f"Initial-month proration requires a verified, eligible full-month SNAP amount; "
                f"the rule engine returned {status}."
            )
        return prorate_initial_snap_allotment(
            full_monthly_allotment_cents=snap.monthly_amount_cents,
            application_date=req.application_date,
            method=req.method,
        )

    def analyze_joint_cliffs(self, req: JointCliffRequest) -> JointCliffSchedule:
        return compute_joint_cliff_schedule(self._repo, req)

    def draft_notice(self, req: NoticeDraftRequest) -> NoticeDraft:
        return generate_notice_draft(self._repo, req)

    def parameter_windows(self, as_of: date, warn_days: int = 60) -> WindowReport:
        return audit_parameter_windows(self._repo, as_of, warn_days)

    def regulatory_sources(
        self, as_of: date, warn_days: int = 60, *, live: bool = False
    ) -> SourceReport:
        return check_regulatory_sources(self._repo, as_of, warn_days, live=live)

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        return self._repo.verify_audit_chain()

    def compare_phl_property_relief(
        self,
        req: PhlReliefCompareRequest,
    ) -> PropertyReliefComparison:
        return compare_phl_homestead_vs_loop_10yr(
            repo=self._repo,
            case=req.case,
            prior_assessed_value_cents=req.prior_assessed_value_cents,
            members=req.members,
        )

    def _compose_view(
        self,
        audience: AudienceLens,
        ev: MultiProgramEvaluation,
        chapters_by_program: dict[str, list[PolicyChapterRecord]],
    ) -> HumanCenteredEvaluationResponse:
        monthly_recurring = sum(
            d.monthly_amount_cents
            for d in ev.results
            if d.status == "ELIGIBLE" and d.program not in _TAX_CREDIT_PROGRAMS
        )
        annual_tax_credits = sum(
            d.annual_amount_cents
            for d in ev.results
            if d.status == "ELIGIBLE" and d.program in _TAX_CREDIT_PROGRAMS
        )

        core_missing: list[str] = []
        consent_needed = False
        for d in ev.results:
            if d.program in ("SNAP", "Medicaid", "CHIP", "EITC") and d.status == "MISSING_FACTS":
                core_missing.extend(d.missing_fields)
            if d.program == "VITA" and d.status == "CONSENT_REQUIRED":
                consent_needed = True

        dedup_missing = sorted(set(core_missing))
        next_action: str | None = None
        if dedup_missing:
            if audience == "public":
                next_action = (
                    "Please confirm these remaining household details so we can finish your exact "
                    f"estimate (we never assume blank answers are $0): {', '.join(dedup_missing)}."
                )
            elif audience == "navigator":
                next_action = (
                    "Help the household confirm missing information: "
                    f"{', '.join(dedup_missing)}. The administering agency decides eligibility."
                )
            else:
                next_action = (
                    "Verification hold (None != $0): confirm and document "
                    f"{', '.join(dedup_missing)} before authorizing benefits."
                )
        elif consent_needed:
            next_action = (
                "Needs more information: confirm the client signed the IRS consent form "
                "(26 U.S.C. § 7216) before their tax information goes into a benefit application."
            )

        headline = (
            f"Estimated recurring monthly support: {format_cents_usd(monthly_recurring)}/mo "
            f"plus {format_cents_usd(annual_tax_credits)}/yr in tax credits."
        )

        cards: list[ProgramViewCard] = []
        for det in ev.results:
            prog_chapters = chapters_by_program.get(det.program, [])
            drawers = [
                AuthorityDrawer(
                    citation=ch.citation,
                    title=ch.title,
                    effective_from=ch.effective_from,
                    effective_to=ch.effective_to,
                    verbatim_authority=ch.verbatim_authority,
                    source_url=ch.source_url,
                )
                for ch in prog_chapters
            ]
            explanation = det.reason
            if audience == "public" and prog_chapters:
                explanation = f"{det.reason} {prog_chapters[0].public_summary}"

            practitioner_note = (
                prog_chapters[0].practitioner_guide
                if (audience != "public" and prog_chapters)
                else None
            )

            badge = det.status.replace("_", " ")
            if det.status == "CONSENT_REQUIRED":
                badge = "Needs more information"
            if (
                det.status == "ELIGIBLE"
                and det.monthly_amount_cents > 0
                and det.program not in _TAX_CREDIT_PROGRAMS
            ):
                badge = f"{format_cents_usd(det.monthly_amount_cents)} / mo"
            elif det.status == "ELIGIBLE" and det.annual_amount_cents > 0:
                badge = f"{format_cents_usd(det.annual_amount_cents)} / yr"

            cards.append(
                ProgramViewCard(
                    program=det.program,
                    status=det.status,
                    badge_text=badge,
                    monthly_display=format_cents_usd(det.monthly_amount_cents),
                    annual_display=format_cents_usd(det.annual_amount_cents),
                    explanation=explanation,
                    missing_fields=det.missing_fields,
                    practitioner_checklist=practitioner_note,
                    worksheet=det.worksheet if audience != "public" else [],
                    authority_drawers=drawers,
                )
            )

        u = ev.units
        units_explainer = HouseholdUnitExplainer(
            snap_unit_summary=(
                f"{len(u.snap_member_ids)} member(s) ({', '.join(u.snap_member_ids)}) counted "
                "together under 7 CFR § 273.1 purchase-and-prepare and mandatory family rules."
            ),
            irs_tax_unit_summary=(
                f"Filing status '{u.irs_filing_status}' with filer(s) "
                f"{', '.join(u.irs_filer_ids)} and {len(u.irs_qualifying_child_ids)} "
                "qualifying child(ren) under 26 U.S.C. § 152."
            ),
            medicaid_magi_unit_summary=(
                f"{len(u.magi_member_ids)} member(s) ({', '.join(u.magi_member_ids)}) in the "
                "Medicaid and CHIP MAGI household under 42 CFR § 435.603."
            ),
        )

        narrative: str | None = None
        if audience != "public":
            lines = [
                (
                    f"CASE DETERMINATION SUMMARY ({ev.jurisdiction.upper()} | "
                    f"AS OF {ev.as_of_date.isoformat()})"
                ),
                f"JURISDICTION CHAIN: {' -> '.join(ev.jurisdiction_chain)}",
            ]
            for d in ev.results:
                cite_str = ", ".join(d.citations) if d.citations else "Pending"
                lines.append(
                    f"- {d.program}: {d.status} "
                    f"| Monthly={format_cents_usd(d.monthly_amount_cents)} "
                    f"| Annual={format_cents_usd(d.annual_amount_cents)} [{cite_str}]"
                )
            narrative = "\n".join(lines)

        return HumanCenteredEvaluationResponse(
            audience=audience,
            jurisdiction=ev.jurisdiction,
            jurisdiction_chain=ev.jurisdiction_chain,
            as_of_date=ev.as_of_date,
            headline_summary=headline,
            combined_monthly_support_cents=monthly_recurring,
            combined_annual_tax_credits_cents=annual_tax_credits,
            next_best_action=next_action,
            missing_fields_summary=dedup_missing,
            program_cards=cards,
            application_qc=run_application_qc_checks(ev, chapters_by_program),
            household_units=units_explainer,
            copy_ready_case_narrative=narrative,
            axiom_evaluation=ev.axiom_evaluation,
        )


def get_policy_service(request: Request) -> PolicyService:
    """Returns the PolicyService for this request from the provider stored on the app."""
    provider = cast(Callable[[], PolicyService], request.app.state.service_provider)
    return provider()


PolicyServiceDep = Annotated[PolicyService, Depends(get_policy_service)]


def create_app_and_mcp(
    service_provider: Callable[[], PolicyService],
    *,
    mcp_http_config: MCPHTTPConfig | None = None,
) -> tuple[FastAPI, CataloguedMCPServerProtocol]:
    """
    Creates the multi-page FastAPI application and MCP server over one PolicyService.
    """
    staff_sessions = EphemeralStaffSessions()

    async def expire_staff_sessions() -> None:
        while True:
            await asyncio.sleep(60)
            staff_sessions.purge_expired()

    mcp_http_config = mcp_http_config or load_mcp_http_config()
    from policy_system.mcp_tools import create_policy_mcp_server

    mcp = create_policy_mcp_server(service_provider, mcp_http_config)
    mcp_http_app = (
        mcp.streamable_http_app(
            streamable_http_path="/mcp",
            stateless_http=True,
            transport_security=mcp_http_config.transport_security(),
        )
        if mcp_http_config
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        cleanup_task = asyncio.create_task(expire_staff_sessions())
        try:
            if mcp_http_app:
                async with mcp_http_app.router.lifespan_context(mcp_http_app):
                    yield
            else:
                yield
        finally:
            cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cleanup_task

    app = FastAPI(
        title="Tax and Benefits Policy Navigator & Multi-Program Rules Engine",
        version="2.0.0",
        lifespan=lifespan,
    )
    app.state.service_provider = service_provider
    auth0_runtime = create_auth0_runtime()
    app.state.auth0_runtime = auth0_runtime
    app.state.auth_client = auth0_runtime.client if auth0_runtime else None
    app.include_router(create_auth0_router(auth0_runtime))
    from policy_system.axiom_corpus_routes import router as axiom_corpus_router
    from policy_system.brand_routes import router as brand_router
    from policy_system.imported_source_routes import router as imported_source_router
    from policy_system.partner_routes import router as partner_router
    from policy_system.service_coverage import router as coverage_router
    from policy_system.web_routes import create_web_router

    app.include_router(brand_router)
    app.include_router(partner_router)
    app.include_router(imported_source_router)
    app.include_router(axiom_corpus_router)
    app.include_router(public_document_router)
    app.include_router(coverage_router)

    def render_page(filename: str, active_path: str | None = None) -> HTMLResponse:
        from policy_system.branding import read_brand_configuration

        return render_ui_page(
            filename, active_path,
            branding=read_brand_configuration(service_provider()._repo),
            repo=service_provider()._repo,
        )

    @app.middleware("http")
    async def protect_transient_staff_responses(request: Request, call_next):
        response = await call_next(request)
        if (
            request.url.path in {"/auth/callback", "/auth/logout", "/auth/backchannel-logout"}
            and response.status_code >= 400
        ):
            chunks = [chunk async for chunk in response.body_iterator]  # type: ignore[attr-defined]
            body = b"".join(c if isinstance(c, bytes) else c.encode() for c in chunks)
            detail: object = None
            with contextlib.suppress(ValueError):
                parsed = json.loads(body)
                detail = parsed.get("detail") if isinstance(parsed, dict) else None
            if not isinstance(detail, str) or detail not in APP_AUTH_ERROR_DETAILS:
                detail = ("Auth0 could not complete this request. "
                          "Start sign-in again; if it fails, contact the service administrator.")
            # Keep the original headers (Set-Cookie clears the stale session or transaction
            # cookie) and status; only the body is replaced.
            safe = JSONResponse(status_code=response.status_code, content={"detail": detail})
            for key, value in response.raw_headers:
                if key.lower() not in {b"content-length", b"content-type"}:
                    safe.raw_headers.append((key, value))
            response = safe
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith(("/studio/imported-sources",
                                        "/api/v1/studio/imported-sources",
                                        "/api/v1/studio/axiom-corpus",
                                        "/admin/brand-options", "/api/v1/admin/branding",
                                        "/api/v1/branding", "/auth/")):
            response.headers["Cache-Control"] = "no-store, private"
        if request.url.path.startswith("/auth/"):
            response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(
            ("/staff", "/documents", "/review-queue", "/api/v1/staff",
             "/api/v1/staff/qc-exports",
             "/partners", "/api/v1/partners", "/api/v1/documents",
             "/analysis", "/document-scan", "/pay-conversion", "/cliffs", "/notices",
             "/proration", "/denial-proof", "/pre-issuance", "/property-relief", "/api/v1/qc",
             "/api/v1/cliffs", "/api/v1/notices", "/api/v1/proofs",
             "/api/v1/verify/phl-relief")
        ):
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
        return response

    section_cache: dict[str, Any] = {"at": 0.0, "paths": frozenset()}

    def goal_section_paths() -> frozenset[str]:
        # Stored navigation changes rarely; a short cache keeps unmatched requests cheap.
        now = time.monotonic()
        if now - float(section_cache["at"]) > 10.0:
            data = service_provider()._repo.read_app_reference_data()
            section_cache["paths"] = frozenset(row["path"] for row in data.goal_sections)
            section_cache["at"] = now
        return cast(frozenset[str], section_cache["paths"])

    app.state.goal_section_paths = goal_section_paths
    app.include_router(create_web_router(render_page))

    @app.get("/api/build")
    def api_build_info() -> dict[str, str | None]:
        git_commit = (
            os.environ.get("RENDER_GIT_COMMIT")
            or os.environ.get("RAILWAY_GIT_COMMIT_SHA")
            or None
        )
        return {
            "git_commit": git_commit,
            "status": "available" if git_commit is not None else "unavailable",
        }

    @app.get("/api/v1/jurisdictions", response_model=list[JurisdictionRecord])
    def api_list_jurisdictions(
        *,
        svc: PolicyServiceDep,
    ) -> list[JurisdictionRecord]:
        return svc._repo.list_jurisdictions()

    @app.get("/api/v1/capabilities")
    def api_capability_cards(svc: PolicyServiceDep) -> list[dict[str, Any]]:
        return list(load_tool_directory(svc._repo).cards)

    @app.post("/api/v1/glossary/search")
    def api_glossary_terms(
        request: GlossarySearchRequest,
        svc: PolicyServiceDep,
    ) -> dict[str, Any]:
        try:
            return list_glossary_terms(
                svc._repo,
                request.jurisdiction,
                request.q,
                request.limit,
                request.offset,
            )
        except UnknownGlossaryJurisdiction as exc:
            raise HTTPException(
                status_code=404,
                detail=uncovered_jurisdiction_message(
                    exc.code or request.jurisdiction, exc.covered, "glossary terms"
                ),
            ) from exc

    @app.get("/api/v1/tasks")
    def api_task_cards(svc: PolicyServiceDep) -> list[dict[str, Any]]:
        return list(load_tool_directory(svc._repo).cards)

    @app.get("/api/v1/next-steps", response_model=ReferralResponse)
    def api_next_steps(
        *,
        jurisdiction: Annotated[str, Query(min_length=2, max_length=12)],
        program: Annotated[str, Query(min_length=1, max_length=120)] = "*",
        svc: PolicyServiceDep,
    ) -> ReferralResponse:
        known_jurisdictions = {item.code for item in svc._repo.list_jurisdictions()}
        code = jurisdiction.strip().lower()
        if code not in known_jurisdictions:
            raise HTTPException(
                status_code=404,
                detail=uncovered_jurisdiction_message(
                    code or jurisdiction,
                    [
                        f"{item.name} ({item.code})"
                        for item in svc._repo.list_jurisdictions()
                    ],
                    "verified next steps",
                ),
            )
        normalized_program = re.sub(r"\s+", " ", program.strip().lower())
        exact = [
            item
            for item in _VERIFIED_REFERRALS
            if item["jurisdiction"] == code and item["program"] == normalized_program
        ]
        if not exact and normalized_program != "*":
            exact = [
                item
                for item in _VERIFIED_REFERRALS
                if item["jurisdiction"] == "us" and item["program"] == normalized_program
            ]
        general = [
            item
            for item in _VERIFIED_REFERRALS
            if item["jurisdiction"] == code and item["program"] == "*"
        ]
        if not general:
            general = [
                item
                for item in _VERIFIED_REFERRALS
                if item["jurisdiction"] == "us" and item["program"] == "*"
            ]
        chosen = exact or general
        return ReferralResponse(
            jurisdiction=code,
            program=program.strip(),
            referrals=[ReferralItem(**item) for item in chosen],
            message=(
                "Official next step verified for this program and jurisdiction."
                if exact
                else "No program-specific link is verified here. These official sources can help "
                     "locate the right agency."
            ),
        )

    @app.get("/api/v1/integration-catalog")
    def api_integration_catalog() -> dict[str, Any]:
        operations = {"GET", "POST", "PUT", "PATCH", "DELETE"}

        def access_for(path: str, method: str) -> str:
            if path == "/api/v1/staff/config":
                return "Public setup information"
            if path.startswith("/api/v1/staff/"):
                return "Auth0 sign-in and an assigned staff role"
            if path.startswith("/api/v1/partners/"):
                return "Auth0 sign-in and partner or agency access"
            if path in {
                "/api/v1/admin/branding",
                "/api/v1/studio/draft",
                "/api/v1/studio/chapters",
                "/api/v1/studio/imported-sources",
                "/api/v1/studio/axiom-corpus",
                "/api/v1/studio/axiom-corpus/source-file",
            } or (path == "/api/v1/staleness/sources" and method == "POST"):
                return "Auth0 sign-in as Owner in the platform-owner organization"
            return "Public"

        rest = [
            {
                "path": path,
                "methods": sorted(
                    method.upper() for method in path_item if method.upper() in operations
                ),
                "operations": [
                    {"method": method.upper(), "access": access_for(path, method.upper())}
                    for method in sorted(path_item)
                    if method.upper() in operations
                ],
                "access": "; ".join(
                    sorted(
                        {
                            access_for(path, method.upper())
                            for method in path_item
                            if method.upper() in operations
                        }
                    )
                ),
            }
            for path, path_item in app.openapi()["paths"].items()
            if path.startswith("/api/v1/")
            and any(method.upper() in operations for method in path_item)
        ]
        rest.sort(key=lambda item: (item["path"], item["methods"]))
        return {
            "rest": rest,
            "rest_docs": "/docs",
            "mcp_transport": (
                "stdio and streamable HTTP" if mcp_http_config else "stdio"
            ),
            "mcp_command": "policy-system mcp",
            "mcp_http_endpoint": (
                mcp_http_config.resource_url if mcp_http_config else None
            ),
            "mcp_http_status": (
                "Auth0 OAuth required" if mcp_http_config else "Not configured"
            ),
            "mcp_http_required_scope": (
                "policy:use" if mcp_http_config else None
            ),
            "mcp_tools": list(mcp.registered_tool_names),
            "mcp_resources": list(mcp.registered_resources),
        }

    @app.get("/api/v1/staff/config")
    def api_staff_browser_config(request: Request) -> dict[str, str | bool]:
        return auth0_browser_config(request)

    @app.get("/api/v1/staff/me")
    async def api_staff_identity(
        request: Request,
        response: Response,
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> dict[str, str | bool | None]:
        return {
            "subject": principal.subject,
            "role": principal.role,
            "organization_id": principal.organization_id,
            "can_publish_policy": can_publish_policy(principal),
        }

    @app.get("/api/v1/staff/qc-exports/schema")
    def api_snap_qcs_export_schema(
        case_type: Annotated[Literal["Active", "Negative"], Query()],
        principal: Annotated[
            StaffPrincipal,
            Depends(require_roles("caseworker", "reviewer", "supervisor", "owner")),
        ],
    ) -> dict[str, Any]:
        return snap_qcs_schema(case_type)

    @app.post(
        "/api/v1/staff/qc-exports/download",
        response_class=Response,
        responses={
            200: {
                "description": "Validated SNAP-QCS text file; the response is not stored.",
                "content": {
                    "text/plain": {
                        "schema": {"type": "string", "format": "binary"},
                    },
                },
            },
            413: {"description": "Export input exceeds the request size limit."},
            415: {"description": "Request must use application/json."},
            422: {"description": "Export fields or official QC rules are not satisfied."},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": QCExportRequest.model_json_schema(),
                    },
                },
            },
        },
    )
    async def api_download_snap_qcs_export(
        request: Request,
        principal: Annotated[
            StaffPrincipal,
            Depends(require_roles("caseworker", "reviewer", "supervisor", "owner")),
        ],
    ) -> Response:
        content_type = request.headers.get("content-type", "")
        if content_type.split(";", maxsplit=1)[0].strip() != "application/json":
            raise HTTPException(status_code=415, detail="Submit the export as JSON.")

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_EXPORT_REQUEST_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="The export input exceeds the 1 MiB request limit.",
                )
            body.extend(chunk)

        try:
            export_request = QCExportRequest.model_validate_json(bytes(body))
        except ValidationError as exc:
            errors = [
                {
                    "loc": list(error["loc"]),
                    "msg": error["msg"],
                    "type": error["type"],
                }
                for error in exc.errors(include_input=False)
            ]
            raise HTTPException(status_code=422, detail=errors) from None

        try:
            file_text = build_snap_qcs_export(export_request)
        except QCExportValidationError as exc:
            raise HTTPException(status_code=422, detail={"issues": exc.issues}) from None

        filename = (
            f"snap-qcs-{export_request.case_type.lower()}-"
            f"{export_request.fiscal_year}-{export_request.state_fips}.txt"
        )
        return Response(
            content=file_text,
            media_type="text/plain",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store, private",
            },
        )

    @app.post("/api/v1/staff/session")
    def api_start_staff_session(
        *,
        request: Request,
        response: Response,
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> dict[str, Any]:
        if principal.role not in {"owner", "caseworker", "reviewer", "supervisor"}:
            raise HTTPException(
                status_code=403,
                detail="This role cannot open a staff case session.",
            )
        try:
            session = staff_sessions.start(
                principal,
                request.cookies.get("policy_staff_session"),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        response.set_cookie(
            "policy_staff_session",
            session.session_id,
            httponly=True,
            secure=True,
            samesite="strict",
            path="/",
        )
        return {
            "started": True,
            "created_at": session.created_at,
            "idle_timeout_minutes": 30,
            "document_count": len(session.documents),
        }

    @app.get("/api/v1/staff/session")
    def api_read_staff_session(
        *,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> dict[str, Any]:
        try:
            session = staff_sessions.get(
                request.cookies.get("policy_staff_session"),
                principal,
            )
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            return {
                "created_at": session.created_at,
                "idle_timeout_minutes": 30,
                "document_count": len(session.documents),
            }

    @app.delete("/api/v1/staff/session")
    def api_end_staff_session(
        *,
        request: Request,
        response: Response,
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> dict[str, bool]:
        try:
            staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
        except KeyError:
            pass
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        response.delete_cookie(
            "policy_staff_session",
            path="/",
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return {"left": True}

    @app.post("/api/v1/staff/workspace/clear")
    def api_clear_staff_workspace(
        *,
        request: Request,
        response: Response,
        principal: Annotated[StaffPrincipal, Depends(require_roles("supervisor"))],
    ) -> dict[str, bool]:
        try:
            staff_sessions.clear(request.cookies.get("policy_staff_session"), principal)
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        response.delete_cookie(
            "policy_staff_session",
            path="/",
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return {"cleared": True}

    @app.get("/api/v1/staff/intakes", response_model=list[StaffIntakeSummary])
    def api_list_staff_intakes(
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("caseworker", "supervisor"))],
    ) -> list[StaffIntakeSummary]:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            return visible_intakes(session, principal)
        except KeyError as exc:
            raise HTTPException(401, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc

    @app.post("/api/v1/staff/intakes", response_model=StaffIntakeSummary)
    def api_create_staff_intake(
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("caseworker", "supervisor"))],
    ) -> StaffIntakeSummary:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            return create_intake(session, principal.subject)
        except KeyError as exc:
            raise HTTPException(401, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/staff/documents", response_model=DocumentReviewRecord)
    async def api_upload_staff_document(
        *,
        request: Request,
        svc: PolicyServiceDep,
        principal: Annotated[StaffPrincipal, Depends(require_roles("caseworker", "supervisor"))],
        program: str | None = Query(default=None, max_length=200),
        jurisdiction: str | None = Query(
            default=None, min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$"
        ),
        as_of_date: date | None = None,
        verification_purpose: str | None = Query(default=None, max_length=100),
        case_stage: str | None = Query(default=None, max_length=60),
        evidence_scope_header: str | None = Header(
            default=None, alias="X-Evidence-Scope", max_length=1000,
            description=(
                "JSON EvidenceScope: intake_id, member_id, fact_reference, "
                "fact_period_start, fact_period_end. Keep household associations out of URLs."
            ),
        ),
    ) -> DocumentReviewRecord:
        try:
            session = staff_sessions.get(
                request.cookies.get("policy_staff_session"),
                principal,
            )
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        evidence_scope = None
        if evidence_scope_header is not None:
            try:
                evidence_scope = EvidenceScope.model_validate_json(evidence_scope_header)
                require_intake_owner(session, evidence_scope.intake_id, principal)
            except ValidationError as exc:
                raise HTTPException(
                    422, "Enter a valid intake, member, fact reference, and ordered date range.",
                ) from exc
            except KeyError as exc:
                raise HTTPException(404, str(exc)) from exc
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc

        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > MAX_DOCUMENT_BYTES:
            raise HTTPException(status_code=413, detail="Documents may not exceed 12 MiB.")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_DOCUMENT_BYTES:
                raise HTTPException(status_code=413, detail="Documents may not exceed 12 MiB.")
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        context_values = (program, jurisdiction, as_of_date, verification_purpose, case_stage)
        if any(value is not None for value in context_values) and not all(
            value is not None for value in context_values
        ):
            body.clear()
            raise HTTPException(
                status_code=422,
                detail=(
                    "Provide the program, jurisdiction, policy date, purpose, "
                    "and case stage together."
                ),
            )
        verification_context = None
        if (
            program is not None
            and jurisdiction is not None
            and as_of_date is not None
            and verification_purpose is not None
            and case_stage is not None
        ):
            verification_context = DocumentVerificationContext(
                program=program,
                jurisdiction=jurisdiction,
                as_of_date=as_of_date,
                verification_purpose=verification_purpose,
                case_stage=case_stage,
            )
        try:
            (
                document_type,
                extracted_text,
                candidate,
                method,
                document_types,
            ) = await run_in_threadpool(
                extract_document,
                bytes(body),
                content_type,
            )
            try:
                staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            except KeyError as exc:
                raise HTTPException(status_code=401, detail=str(exc)) from exc
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            record = add_document(
                session,
                principal.subject,
                document_type,
                extracted_text,
                candidate,
                method,
                document_types=document_types,
                verification_context=verification_context,
                evidence_scope=evidence_scope,
            )
            if verification_context is not None:
                assessment = assess_document_context(
                    svc._repo,
                    verification_context,
                    document_type,
                    candidate.model_dump(exclude_none=True),
                    cast(ExtractionStatus, record.extraction_quality["status"]),
                    document_types=document_types,
                )
                record.verification_assessment = cast(
                    dict[str, object], jsonable_encoder(assessment)
                )
            return next(
                item for item in visible_documents(session, principal)
                if item.document_id == record.document_id
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/staff/documents/{document_id}/reassess",
        response_model=DocumentReviewRecord,
    )
    def api_reassess_staff_document(
        *,
        document_id: str,
        req: StaffDocumentRecheckRequest,
        request: Request,
        svc: PolicyServiceDep,
        principal: Annotated[
            StaffPrincipal,
            Depends(require_roles("caseworker", "owner", "supervisor")),
        ],
    ) -> DocumentReviewRecord:
        try:
            session = staff_sessions.get(
                request.cookies.get("policy_staff_session"),
                principal,
            )
            record = get_document(session, document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        try:
            require_document_owner(record, principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        with session.lock:
            if req.evidence_scope is not None:
                try:
                    require_intake_owner(session, req.evidence_scope.intake_id, principal)
                except KeyError as exc:
                    raise HTTPException(404, str(exc)) from exc
                except PermissionError as exc:
                    raise HTTPException(403, str(exc)) from exc
            returned_for_correction = record.review_decision in {
                "correction_required", "recheck_requested",
            }
            if (record.sampled_for_review or record.review_decision is not None) and (
                not returned_for_correction
            ):
                raise HTTPException(
                    status_code=409,
                    detail="A case selected for independent review cannot be changed here.",
                )
            candidate_fields: dict[str, object] = dict(req.candidate_fields)
            gross_pay = candidate_fields.get("gross_pay_cents")
            if gross_pay is not None and (
                not isinstance(gross_pay, int) or isinstance(gross_pay, bool) or gross_pay < 0
            ):
                raise HTTPException(
                    status_code=422,
                    detail="Corrected gross pay must be a nonnegative whole number of cents.",
                )
            gross_pay_cents = gross_pay
            context = DocumentVerificationContext(
                program=req.program,
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                verification_purpose=req.verification_purpose,
                case_stage=req.case_stage,
            )
            assessment = assess_document_context(
                svc._repo,
                context,
                req.document_type,
                candidate_fields,
                cast(ExtractionStatus, record.extraction_quality["status"]),
                case_facts=req.case_facts,
            )
            record.document_type = req.document_type
            record.document_types = [req.document_type]
            record.candidate_fields = candidate_fields
            record.pay_candidate = PayCandidate(
                gross_pay_cents=gross_pay_cents,
                pay_frequency=req.pay_frequency,
            )
            record.verification_context = context
            if req.evidence_scope is not None:
                record.evidence_scope = req.evidence_scope
            record.verification_assessment = cast(
                dict[str, object], jsonable_encoder(assessment)
            )
            if returned_for_correction:
                record.sampled_for_review = False
                record.assigned_reviewer = None
                record.review_decision = None
                record.reviewer_subject = None
                record.corrective_action = None
            record.conflict_reviewed_revision = None
            record.conflict_review_reason = None
            record.worker_confirmed_by = None
            record.confirmed_pay = None
            record.pay_conversion = None
            record.evaluation = None
            record.state = "needs_worker_confirmation"
            refresh_document_conflicts(session)
        return next(
            item for item in visible_documents(session, principal)
            if item.document_id == record.document_id
        )

    @app.get("/api/v1/staff/documents", response_model=list[DocumentReviewRecord])
    def api_list_staff_documents(
        *,
        request: Request,
        principal: Annotated[
            StaffPrincipal,
            Depends(require_roles("caseworker", "reviewer", "supervisor")),
        ],
    ) -> list[DocumentReviewRecord]:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return visible_documents(session, principal)

    @app.post("/api/v1/staff/documents/{document_id}/confirm", response_model=DocumentReviewRecord)
    def api_confirm_document_extraction(
        *,
        document_id: str,
        req: ConfirmDocumentRequest,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("caseworker", "supervisor"))],
    ) -> DocumentReviewRecord:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            record = get_document(session, document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        try:
            require_document_owner(record, principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            refresh_document_conflicts(session)
            if record.evidence_scope is None:
                raise HTTPException(
                    409, "Associate the document with an intake, member, fact reference, "
                    "and evidence period before confirmation.",
                )
            if req.evidence_revision != record.evidence_revision:
                raise HTTPException(
                    409, "The evidence changed. Reload the documents and review before confirming.",
                )
            if record.conflicts and (
                req.conflict_review_reason is None or not req.conflict_review_reason.strip()
            ):
                raise HTTPException(
                    409, "Review the conflicting documents and explain the value being confirmed.",
                )
            if principal.role == "caseworker" and any(
                session.documents[source.document_id].uploaded_by_subject != principal.subject
                for conflict in record.conflicts for source in conflict.sources
            ):
                raise HTTPException(
                    403, "A supervisor must review this conflict because another source "
                    "is outside your document access.",
                )
            if record.sampled_for_review or record.review_decision is not None:
                raise HTTPException(
                    status_code=409,
                    detail="A case selected for independent review cannot be changed here.",
                )
            if not req.confirmed:
                raise HTTPException(
                    status_code=400,
                    detail="A worker must confirm the extracted facts.",
                )
            if (req.gross_pay_cents is None) != (req.pay_frequency is None):
                raise HTTPException(
                    status_code=422,
                    detail="Confirm both gross pay and pay frequency, or confirm neither.",
                )
            if not record.conflicts and req.gross_pay_cents is not None and (
                req.gross_pay_cents != record.pay_candidate.gross_pay_cents
                or req.pay_frequency != record.pay_candidate.pay_frequency
            ):
                raise HTTPException(
                    409, "Correct and recheck changed pay facts before confirming them.",
                )
            record.confirmed_pay = (
                PayCandidate(
                    gross_pay_cents=req.gross_pay_cents,
                    pay_frequency=req.pay_frequency,
                )
                if req.gross_pay_cents is not None
                else None
            )
            record.worker_confirmed_by = principal.subject
            record.conflict_reviewed_revision = (
                record.evidence_revision if record.conflicts else None
            )
            record.conflict_review_reason = (
                req.conflict_review_reason.strip()
                if record.conflicts and req.conflict_review_reason else None
            )
            refresh_document_conflicts(session)
            record.evaluation = None
            record.pay_conversion = None
            record.state = "ready_for_review"
        return next(
            item for item in visible_documents(session, principal)
            if item.document_id == record.document_id
        )

    @app.post("/api/v1/staff/documents/{document_id}/evaluate")
    def api_evaluate_confirmed_document(
        *,
        document_id: str,
        req: DocumentEvaluationRequest,
        request: Request,
        svc: PolicyServiceDep,
        principal: Annotated[StaffPrincipal, Depends(require_roles("caseworker", "supervisor"))],
    ) -> HumanCenteredEvaluationResponse:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            record = get_document(session, document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        try:
            require_document_owner(record, principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            refresh_document_conflicts(session)
            if record.conflict_status == "CONFLICT_REQUIRES_STAFF_REVIEW":
                raise HTTPException(
                    409, "Review conflicting document facts and confirm them before calculation.",
                )
            if record.evidence_scope is None:
                raise HTTPException(
                    409,
                    "Associate the document with an intake, member, and evidence period first.",
                )
            if record.evidence_scope.member_id != req.member_id:
                raise HTTPException(
                    422, "Choose the household member associated with this document.",
                )
            if record.sampled_for_review or record.review_decision is not None:
                raise HTTPException(
                    status_code=409,
                    detail="A case selected for independent review cannot be changed here.",
                )
            if record.worker_confirmed_by is None or record.confirmed_pay is None:
                raise HTTPException(
                    status_code=409,
                    detail="Confirm gross pay and frequency before evaluation.",
                )
            if not req.confirm_replace_monthly_wages:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Confirm that this document replaces the selected member's "
                        "monthly wage amount."
                    ),
                )
            if (
                record.confirmed_pay.gross_pay_cents is None
                or record.confirmed_pay.pay_frequency is None
            ):
                raise HTTPException(status_code=409, detail="Confirmed pay facts are incomplete.")
            try:
                converted = convert_pay_to_monthly_cents(
                    record.confirmed_pay.gross_pay_cents,
                    record.confirmed_pay.pay_frequency,
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail="Confirmed pay could not be converted.",
                ) from exc
            person_ids = [member.person_id for member in req.members]
            if len(person_ids) != len(set(person_ids)):
                raise HTTPException(status_code=422, detail="Household member IDs must be unique.")
            if not any(member_id == req.member_id for member_id in person_ids):
                raise HTTPException(
                    status_code=422,
                    detail="member_id must identify a submitted member.",
                )
            members = [
                member.model_copy(update={"monthly_wages_cents": converted.monthly_converted_cents})
                if member.person_id == req.member_id
                else member
                for member in req.members
            ]
            evaluation = svc.evaluate_household_ephemeral(
                EvaluationRequest(audience="caseworker", members=members, case=req.case)
            )
            record.evaluation = cast(dict[str, object], jsonable_encoder(evaluation))
            record.pay_conversion = cast(dict[str, object], jsonable_encoder(converted))
            record.state = "ready_for_review"
            return evaluation

    @app.post("/api/v1/staff/review-queue/sample")
    def api_sample_review_queue(
        *,
        req: ReviewSampleRequest,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("supervisor"))],
    ) -> dict[str, Any]:
        import secrets

        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            refresh_document_conflicts(session)
            eligible = [
                item for item in session.documents.values()
                if item.state == "ready_for_review" and not item.sampled_for_review
                and item.conflict_status != "CONFLICT_REQUIRES_STAFF_REVIEW"
            ]
            sample = secrets.SystemRandom().sample(eligible, min(req.sample_size, len(eligible)))
            for item in sample:
                item.sampled_for_review = True
                item.assigned_reviewer = req.reviewer_subject
        return {
            "requested_sample_size": req.sample_size,
            "sampled_count": len(sample),
            "document_ids": [item.document_id for item in sample],
        }

    @app.post("/api/v1/staff/review-queue/{document_id}/decision")
    def api_review_sampled_document(
        *,
        document_id: str,
        req: ReviewDecisionRequest,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("reviewer", "supervisor"))],
    ) -> DocumentReviewRecord:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            record = get_document(session, document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            refresh_document_conflicts(session)
            if (
                (
                    record.conflict_status == "CONFLICT_REQUIRES_STAFF_REVIEW"
                    or record.worker_confirmed_by is None
                )
                and req.decision == "accepted"
            ):
                raise HTTPException(
                    409, "Unconfirmed or conflicting evidence cannot be accepted. "
                    "Request correction or another review.",
                )
            if not record.sampled_for_review:
                raise HTTPException(
                    status_code=409,
                    detail="Only supervisor-selected review samples can be decided.",
                )
            if record.assigned_reviewer and principal.role == "reviewer":
                if record.assigned_reviewer != principal.subject:
                    raise HTTPException(
                        status_code=403,
                        detail="This review item is assigned to another reviewer.",
                    )
            if principal.role == "reviewer" and req.decision == "accepted":
                accessible = {
                    item.document_id for item in visible_documents(session, principal)
                }
                if any(
                    source.document_id not in accessible
                    for conflict in record.conflicts for source in conflict.sources
                ):
                    raise HTTPException(
                        403, "A supervisor must review this conflict because some sources "
                        "are outside your assigned review access.",
                    )
            record.review_decision = req.decision
            record.reviewer_subject = principal.subject
            record.corrective_action = req.note or None
            record.state = "reviewed" if req.decision == "accepted" else "corrective_action"
        return next(
            item for item in visible_documents(session, principal)
            if item.document_id == record.document_id
        )

    @app.get("/api/v1/staff/reports")
    def api_staff_review_report(
        *,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("supervisor"))],
    ) -> dict[str, Any]:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            refresh_document_conflicts(session)
            records = list(session.documents.values())
            actions = [item.model_copy(deep=True) for item in session.corrective_actions]
        return {
            "total_documents": len(records),
            "documents_with_conflicts": sum(bool(item.conflicts) for item in records),
            "documents_needing_conflict_review": sum(
                item.conflict_status == "CONFLICT_REQUIRES_STAFF_REVIEW" for item in records
            ),
            "awaiting_worker_confirmation": sum(
                item.state == "needs_worker_confirmation" for item in records
            ),
            "awaiting_review": sum(
                item.state == "ready_for_review" and item.sampled_for_review for item in records
            ),
            "reviewed": sum(item.state == "reviewed" for item in records),
            "corrective_action": sum(item.state == "corrective_action" for item in records),
            "actions": actions,
        }

    @app.post("/api/v1/staff/corrective-actions")
    def api_add_corrective_action(
        *,
        req: NewCorrectiveActionRequest,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("supervisor"))],
    ) -> CorrectiveActionRecord:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            record = get_document(session, req.document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            action = CorrectiveActionRecord(document_id=record.document_id, action=req.action)
            session.corrective_actions.append(action)
            record.state = "corrective_action"
            record.corrective_action = action.action
        return action

    @app.post("/api/v1/staff/corrective-actions/{document_id}/resolve")
    def api_resolve_corrective_action(
        *,
        document_id: str,
        req: CorrectiveActionUpdateRequest,
        request: Request,
        principal: Annotated[StaffPrincipal, Depends(require_roles("supervisor"))],
    ) -> dict[str, str]:
        try:
            session = staff_sessions.get(request.cookies.get("policy_staff_session"), principal)
            record = get_document(session, document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session.lock:
            actions = [
                item for item in session.corrective_actions if item.document_id == document_id
            ]
            if not actions:
                raise HTTPException(status_code=404, detail="Corrective action was not found.")
            for action in actions:
                action.status = req.status
            if req.status == "resolved":
                record.state = "reviewed"
        return {"document_id": document_id, "status": req.status}

    @app.get("/api/v1/manual/provenance", response_model=ProvenanceSummaryResponse)
    def api_provenance_summary(
        *,
        as_of: Annotated[date, Query(default_factory=date.today)],
        svc: PolicyServiceDep,
    ) -> ProvenanceSummaryResponse:
        return svc.provenance_summary(as_of=as_of)

    @app.get("/api/v1/manual/chapters", response_model=list[PolicyChapterRecord])
    def api_list_chapters(
        *,
        jurisdiction: Annotated[str, Query()] = "phl",
        as_of: Annotated[date, Query(default_factory=date.today)],
        program: Annotated[str | None, Query()] = None,
        svc: PolicyServiceDep,
    ) -> list[PolicyChapterRecord]:
        return svc._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction, program=program)

    @app.get(
        "/api/v1/manual/chapters/{chapter_id}/parameters",
        response_model=list[ParameterRecord],
    )
    def api_list_chapter_parameters(
        *,
        chapter_id: str,
        as_of: Annotated[date, Query(default_factory=date.today)],
        svc: PolicyServiceDep,
    ) -> list[ParameterRecord]:
        return svc._repo.list_chapter_parameters(chapter_id=chapter_id, as_of=as_of)

    @app.get("/api/v1/manual/search", response_model=ManualSearchResponse)
    def api_search_manual(
        *,
        q: Annotated[str, Query(min_length=1)],
        jurisdiction: Annotated[str, Query()] = "pa",
        as_of: Annotated[date, Query(default_factory=date.today)],
        audience: Annotated[AudienceLens, Query()] = "public",
        program: Annotated[str | None, Query()] = None,
        svc: PolicyServiceDep,
    ) -> ManualSearchResponse:
        return svc.search_living_manual(
            query=q,
            jurisdiction=jurisdiction,
            as_of=as_of,
            audience=audience,
            program=program,
        )

    @app.get("/api/v1/manual/suggest", response_model=list[RuleSuggestionItem])
    def api_suggest_rules(
        *,
        q: Annotated[str, Query()] = "",
        jurisdiction: Annotated[str, Query()] = "pa",
        as_of: Annotated[date, Query(default_factory=date.today)],
        svc: PolicyServiceDep,
    ) -> list[RuleSuggestionItem]:
        return svc.suggest_rules(query=q, jurisdiction=jurisdiction, as_of=as_of)

    @app.get("/api/v1/manual/terms", response_model=list[TermHelpItem])
    def api_list_terms(
        *,
        jurisdiction: Annotated[str, Query()] = "pa",
        as_of: Annotated[date, Query(default_factory=date.today)],
        svc: PolicyServiceDep,
    ) -> list[TermHelpItem]:
        return svc.list_terms(jurisdiction=jurisdiction, as_of=as_of)

    @app.post("/api/v1/manual/rule-map", response_model=RuleMapResponse)
    def api_build_rule_map(
        *,
        req: RuleMapRequest,
        svc: PolicyServiceDep,
    ) -> RuleMapResponse:
        return svc.build_rule_map(req)

    @app.get("/api/v1/chat/status", response_model=ChatProviderStatus)
    def api_chat_status(
        *,
        svc: PolicyServiceDep,
    ) -> ChatProviderStatus:
        return svc.chat_status()

    @app.post("/api/v1/chat", response_model=ChatTurnResponse)
    def api_grounded_chat(
        *,
        req: ChatRequest,
        svc: PolicyServiceDep,
    ) -> ChatTurnResponse:
        try:
            return svc.run_grounded_chat(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/v1/chat/stream")
    def api_grounded_chat_stream(
        *,
        req: ChatRequest,
        svc: PolicyServiceDep,
    ) -> StreamingResponse:
        try:
            enforce_no_ssn(req.message)
            for h in req.history:
                enforce_no_ssn(h.content)
            svc.validate_chat_provider(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return StreamingResponse(svc.stream_grounded_chat(req), media_type="text/event-stream")

    @app.post("/api/v1/evaluate", response_model=HumanCenteredEvaluationResponse)
    def api_evaluate_household(
        *,
        req: EvaluationRequest,
        svc: PolicyServiceDep,
    ) -> HumanCenteredEvaluationResponse:
        return svc.evaluate_household(req)

    @app.post("/api/v1/evaluate/ephemeral", response_model=HumanCenteredEvaluationResponse)
    def api_evaluate_household_ephemeral(
        *,
        req: EvaluationRequest,
        svc: PolicyServiceDep,
    ) -> HumanCenteredEvaluationResponse:
        return svc.evaluate_household_ephemeral(req)

    @app.get("/api/v1/staleness/windows", response_model=WindowReport)
    def api_parameter_windows(
        *,
        svc: PolicyServiceDep,
        as_of_date: Annotated[date | None, Query()] = None,
        warn_days: Annotated[int, Query(ge=0, le=3660)] = 60,
    ) -> WindowReport:
        return svc.parameter_windows(as_of_date or date.today(), warn_days)

    @app.get("/api/v1/staleness/sources", response_model=SourceReport)
    def api_regulatory_source_scope(
        *,
        svc: PolicyServiceDep,
        as_of_date: Annotated[date | None, Query()] = None,
        warn_days: Annotated[int, Query(ge=0, le=3660)] = 60,
    ) -> SourceReport:
        return svc.regulatory_sources(as_of_date or date.today(), warn_days)

    @app.post("/api/v1/staleness/sources", response_model=SourceReport)
    def api_check_regulatory_sources(
        *,
        svc: PolicyServiceDep,
        principal: Annotated[StaffPrincipal, Depends(require_roles("owner"))],
        as_of_date: Annotated[date | None, Query()] = None,
        warn_days: Annotated[int, Query(ge=0, le=3660)] = 60,
    ) -> SourceReport:
        return svc.regulatory_sources(as_of_date or date.today(), warn_days, live=True)

    @app.get("/api/v1/navigator/services", response_model=list[NavigatorGuidance])
    def api_navigator_services() -> list[NavigatorGuidance]:
        return [item.model_copy(deep=True) for item in NAVIGATOR_SERVICES.values()]

    @app.get("/api/v1/studio/status", response_model=StudioStatusResponse)
    def api_studio_status(
        *,
        svc: PolicyServiceDep,
    ) -> StudioStatusResponse:
        return svc.studio_status()

    @app.post("/api/v1/studio/draft", response_model=StudioDraftResponse)
    def api_draft_studio_revision(
        *,
        req: StudioDraftRequest,
        svc: PolicyServiceDep,
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> StudioDraftResponse:
        if principal.role != "owner":
            raise HTTPException(
                status_code=403,
                detail="Only the owner may draft policy revisions.",
            )
        try:
            return svc.draft_revision_proposal(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/v1/studio/check", response_model=ParameterConsistencyReport)
    def api_check_studio_parameters(
        *,
        req: StudioCheckRequest,
        svc: PolicyServiceDep,
    ) -> ParameterConsistencyReport:
        return svc.check_revision(
            req.draft,
            req.parameter_candidates,
            req.candidate_params,
        )

    @app.post(
        "/api/v1/studio/chapters",
        response_model=PolicyChapterRecord,
        responses={403: {"description": OWNER_PUBLISH_MESSAGE}},
    )
    def api_publish_chapter_revision(
        *,
        req: StudioPublishRequest | ChapterRevisionDraft,
        svc: PolicyServiceDep,
        principal: Annotated[StaffPrincipal, Depends(require_roles("owner"))],
    ) -> PolicyChapterRecord:
        if not can_publish_policy(principal):
            raise HTTPException(status_code=403, detail=OWNER_PUBLISH_MESSAGE)
        try:
            if isinstance(req, StudioPublishRequest):
                return svc.publish_revision(
                    req.draft, req.candidate_params, req.parameter_candidates,
                    principal=principal,
                )
            return svc.publish_revision(req, principal=principal)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/qc/convert-pay", response_model=PayConversionTrace)
    def api_convert_pay(
        *,
        raw_pay_cents: Annotated[int, Query(ge=0)],
        frequency: Annotated[PayFrequency, Query()] = "biweekly",
    ) -> PayConversionTrace:
        return convert_pay_to_monthly_cents(raw_pay_cents=raw_pay_cents, frequency=frequency)

    @app.post("/api/v1/qc/convert-pay", response_model=PayConversionTrace)
    def api_convert_pay_privately(req: PayConversionRequest) -> PayConversionTrace:
        return convert_pay_to_monthly_cents(
            raw_pay_cents=req.raw_pay_cents, frequency=req.frequency,
        )

    @app.post("/api/v1/qc/prorate-initial", response_model=InitialProrationTrace)
    def api_prorate_initial_snap(
        *,
        req: InitialProrationRequest,
        svc: PolicyServiceDep,
    ) -> InitialProrationTrace:
        try:
            return svc.prorate_initial_snap(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/qc/pre-issuance", response_model=PreIssuanceQCReport)
    def api_qc_pre_issuance(
        *,
        req: QCPreIssuanceRequest,
        svc: PolicyServiceDep,
    ) -> PreIssuanceQCReport:
        return svc.audit_pre_issuance(req)

    @app.post("/api/v1/cliffs", response_model=JointCliffSchedule)
    def api_analyze_joint_cliffs(
        *,
        req: JointCliffRequest,
        svc: PolicyServiceDep,
    ) -> JointCliffSchedule:
        try:
            return svc.analyze_joint_cliffs(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/notices/draft", response_model=NoticeDraft)
    def api_generate_notice_draft(
        *,
        req: NoticeDraftRequest,
        svc: PolicyServiceDep,
    ) -> NoticeDraft:
        try:
            return svc.draft_notice(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/proofs/denial", response_model=Z3DenialProof)
    def api_prove_program_denial(
        *,
        req: DenialProofRequest,
        svc: PolicyServiceDep,
    ) -> Z3DenialProof:
        if req.program != "SNAP":
            return Z3DenialProof(
                solver_status="NO_VERIFIED_AUTHORITY",
                proof_explanation=(
                    "The formal denial proof currently covers SNAP only; no proof was attempted "
                    "for the requested program."
                ),
            )
        return prove_snap_denial_unsat_core(svc._repo, req.members, req.case)

    @app.get("/api/v1/audit/verify", response_model=AuditChainVerificationReport)
    def api_verify_audit_chain(
        svc: PolicyServiceDep,
    ) -> AuditChainVerificationReport:
        try:
            return svc.verify_audit_chain()
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/v1/verify/phl-relief", response_model=PropertyReliefComparison)
    def api_compare_phl_relief(
        *,
        req: PhlReliefCompareRequest,
        svc: PolicyServiceDep,
    ) -> PropertyReliefComparison:
        return svc.compare_phl_property_relief(req)

    if mcp_http_app:
        app.mount("/", mcp_http_app)

    return app, mcp
