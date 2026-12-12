"""Public document check, document verification rules, service coverage and notice drafts.

These routes came from GitHub main and keep its paths and methods. Nothing here stores an
upload, an extracted fact or a household: document reading runs in memory with the local
reader in `policy_system.intake.local_document_reading` (pypdf text or local Tesseract OCR), and
no route sends what a person types or uploads to an outside AI model.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date
from threading import BoundedSemaphore
from typing import Annotated, Any, cast

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from policy_system.intake import local_document_reading
from policy_system.intake.document_verification_rules import (
    DocumentEvidenceAssessment,
    DocumentEvidenceRecheckRequest,
    DocumentEvidenceRequest,
    DocumentVerificationContext,
    DocumentVerificationRuleQuery,
    EvidenceComparison,
    EvidenceComparisonRequest,
    assess_document_context,
    assess_document_evidence,
    compare_document_candidates,
    is_integrity_checked_document_rule,
)
from policy_system.intake.local_document_reading import (
    MAX_DOCUMENT_BYTES,
    DocumentExtractionQuality,
    PayCandidate,
    assess_extraction_quality,
)
from policy_system.intake.service_coverage import ServiceCoverage, build_service_coverage
from policy_system.interfaces.api_models import (
    EvaluationRequest,
    HumanCenteredEvaluationResponse,
)
from policy_system.interfaces.mcp_protocol import MCPServerProtocol
from policy_system.interfaces.policy_service import PolicyService
from policy_system.notices.notice_drafts import (
    NoticeDraft,
    NoticeDraftRequest,
)
from policy_system.notices.notice_drafts import generate_notice_draft as build_notice_draft
from policy_system.persistence.repository_document_rules import (
    DocumentRuleRepositoryProtocol,
    DocumentVerificationRuleRecord,
)
from policy_system.quality_control.pre_issuance import (
    PayConversionMode,
    PayConversionTrace,
    PayFrequency,
)

logger = logging.getLogger(__name__)

_scan_slot = BoundedSemaphore(1)
_ACCEPTED_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})
_NO_STORE = "no-store, private"
VERIFICATION_PURPOSES: list[dict[str, str]] = [
    {"value": "gross_nonexempt_income", "label": "Gross nonexempt income"},
    {"value": "residency", "label": "Residency"},
    {"value": "identity", "label": "Identity"},
    {"value": "utility_expense", "label": "Utility expense"},
    {"value": "medical_expense", "label": "Medical expense"},
    {"value": "disability", "label": "Disability"},
    {"value": "state_tax_credit_documentation", "label": "State earned-income tax credit records"},
    {"value": "health_coverage_income", "label": "Medicaid or CHIP income"},
    {"value": "health_coverage_citizenship", "label": "Medicaid or CHIP citizenship"},
    {"value": "health_coverage_immigration", "label": "Medicaid immigration status"},
    {"value": "health_coverage_residency", "label": "Medicaid or CHIP residency"},
    {"value": "health_coverage_household", "label": "Medicaid or CHIP age or household"},
    {"value": "renewal_available_information", "label": "Renewal using available information"},
    {"value": "verification_response_period", "label": "Time to provide verification"},
    {"value": "community_engagement", "label": "Medicaid community engagement"},
    {"value": "tax_preparation_documents", "label": "VITA tax preparation documents"},
    {"value": "federal_tax_credit_due_diligence", "label": "Federal tax-credit due diligence"},
    {"value": "liheap_state_plan", "label": "LIHEAP state-plan requirements"},
    {"value": "ptrr_age", "label": "Pennsylvania PTRR age"},
    {"value": "ptrr_disability", "label": "Pennsylvania PTRR disability"},
    {"value": "ptrr_rent_paid", "label": "Pennsylvania PTRR rent paid"},
    {"value": "ptrr_real_estate_tax_paid", "label": "Pennsylvania PTRR property taxes paid"},
    {"value": "ptrr_income", "label": "Pennsylvania PTRR income"},
    {
        "value": "homestead_application_support",
        "label": "Philadelphia Homestead application information",
    },
    {"value": "loop_income", "label": "Philadelphia LOOP income"},
    {
        "value": "wage_tax_refund_documentation",
        "label": "Philadelphia wage-tax refund documents",
    },
    {"value": "philly_wage_tax_income_based", "label": "Philadelphia income-based wage-tax refund"},
    {"value": "tax_refund_exclusion", "label": "Federal tax-refund exclusion"},
    {"value": "nap_program_scope", "label": "Puerto Rico NAP document scope"},
]
CASE_STAGES: list[dict[str, str]] = [
    {"value": "initial_application", "label": "Initial application"},
    {"value": "recertification", "label": "Recertification or renewal"},
    {"value": "reported_change", "label": "Reported change"},
    {"value": "tax_return_preparation", "label": "Tax return preparation"},
]


class PublicDocumentAnalysis(BaseModel):
    document_type: str
    document_types: list[str]
    extraction_method: str
    extracted_text: str
    extraction_quality: DocumentExtractionQuality
    pay_candidate: PayCandidate
    verification_assessment: DocumentEvidenceAssessment | None = None
    confirmation_required: bool = True
    upload_retained: bool = False


class PayConversionRequest(BaseModel):
    """Pay amounts go in the request body, so they stay out of URLs and access logs."""

    raw_pay_cents: int = Field(ge=0)
    frequency: PayFrequency = "biweekly"
    jurisdiction: str = Field(default="us", min_length=2, max_length=40)
    as_of: date = date(2026, 11, 27)
    conversion_mode: PayConversionMode = "strict_jurisdiction"


def _document_rules(svc: PolicyService) -> DocumentRuleRepositoryProtocol:
    return cast(DocumentRuleRepositoryProtocol, svc._repo)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = _NO_STORE
    response.headers["Pragma"] = "no-cache"


def _refusal(status_code: int, detail: str, **headers: str) -> HTTPException:
    """An error that is also never cached, because it answers a private upload."""
    return HTTPException(
        status_code, detail,
        headers={"Cache-Control": _NO_STORE, "Pragma": "no-cache", **headers},
    )


def create_document_check_router(
    service_provider: Callable[[], PolicyService],
    mcp: MCPServerProtocol,
) -> APIRouter:
    """Build the routes and register the matching MCP tools on `mcp`."""
    router = APIRouter()

    @router.get("/api/v1/document-verification/catalog")
    def document_verification_catalog(
        svc: PolicyService = Depends(service_provider),
    ) -> dict[str, object]:
        """Lists active policy scopes and the purposes supported by the document check."""
        today = date.today()
        scopes = {
            (chapter.program, chapter.jurisdiction_code)
            for chapter in _document_rules(svc).list_chapter_versions()
            if chapter.effective_from <= today
            and (chapter.effective_to is None or today < chapter.effective_to)
        }
        return {
            "scopes": [
                {"program": program, "jurisdiction": jurisdiction}
                for program, jurisdiction in sorted(scopes)
            ],
            "verification_purposes": VERIFICATION_PURPOSES,
            "case_stages": CASE_STAGES,
        }

    @router.get(
        "/api/v1/document-verification/rules",
        response_model=list[DocumentVerificationRuleRecord],
    )
    def document_verification_rules(
        program: Annotated[str, Query(min_length=1, max_length=200)],
        jurisdiction: Annotated[
            str, Query(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
        ],
        as_of_date: Annotated[date, Query()],
        verification_purpose: Annotated[str | None, Query(max_length=100)] = None,
        case_stage: Annotated[str | None, Query(max_length=60)] = None,
        svc: PolicyService = Depends(service_provider),
    ) -> list[DocumentVerificationRuleRecord]:
        """Returns active rules with intact quote checksums and HTTPS source links."""
        return [
            rule
            for rule in _document_rules(svc).list_document_verification_rules(
                program=program,
                jurisdiction=jurisdiction,
                as_of=as_of_date,
                verification_purpose=verification_purpose,
                case_stage=case_stage,
            )
            if is_integrity_checked_document_rule(rule)
        ]

    @router.post("/api/v1/document-verification/compare", response_model=EvidenceComparison)
    def compare_public_evidence(
        response: Response,
        payload: EvidenceComparisonRequest,
    ) -> EvidenceComparison:
        """Compare caller-supplied candidates without retaining an intake or its documents."""
        _no_store(response)
        return compare_document_candidates(payload.documents)

    @router.post(
        "/api/v1/document-verification/assess",
        response_model=DocumentEvidenceAssessment,
    )
    def reassess_public_document(
        response: Response,
        payload: DocumentEvidenceRecheckRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentEvidenceAssessment:
        """Recheck corrected, non-identifying candidates without uploading or retaining a file."""
        _no_store(response)
        context = DocumentVerificationContext(
            program=payload.program,
            jurisdiction=payload.jurisdiction,
            as_of_date=payload.as_of_date,
            verification_purpose=payload.verification_purpose,
            case_stage=payload.case_stage,
        )
        return assess_document_context(
            _document_rules(svc),
            context,
            payload.document_type,
            payload.candidate_fields,
            "LIMITED_TEXT",
            case_facts=payload.case_facts,
        )

    @router.post("/api/v1/documents/analyze", response_model=PublicDocumentAnalysis)
    async def analyze_public_document(
        request: Request,
        response: Response,
        program: Annotated[str | None, Query(max_length=200)] = None,
        jurisdiction: Annotated[
            str | None, Query(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
        ] = None,
        as_of_date: date | None = None,
        verification_purpose: Annotated[str | None, Query(max_length=100)] = None,
        case_stage: Annotated[str | None, Query(max_length=60)] = None,
        svc: PolicyService = Depends(service_provider),
    ) -> PublicDocumentAnalysis:
        """Read the document in memory; never create a case, audit event or stored file."""
        _no_store(response)
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in _ACCEPTED_TYPES:
            raise _refusal(415, "Choose a PDF, PNG, JPEG, or TIFF document.")
        length = request.headers.get("content-length")
        if length and (
            not length.isdecimal() or len(length) > 12 or int(length) > MAX_DOCUMENT_BYTES
        ):
            raise _refusal(413, "The document exceeds the 12 MiB upload limit.")
        if not _scan_slot.acquire(blocking=False):
            raise _refusal(
                429, "The document check is reading another document. Try again shortly.",
                **{"Retry-After": "5"},
            )
        body = bytearray()
        try:
            try:
                async with asyncio.timeout(60):
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > MAX_DOCUMENT_BYTES:
                            raise _refusal(
                                413, "The document exceeds the 12 MiB upload limit.",
                            )
                        body.extend(chunk)
            except TimeoutError as exc:
                raise _refusal(408, "The upload timed out. Try a smaller document.") from exc
            try:
                document_type, text, candidate, method, document_types = await run_in_threadpool(
                    local_document_reading.extract_document, bytes(body), content_type,
                )
            except ValueError as exc:
                raise _refusal(400, str(exc)) from exc
            except RuntimeError as exc:
                raise _refusal(
                    503,
                    "Local OCR is unavailable or did not finish. "
                    "An operator must check the OCR runtime.",
                ) from exc
            quality = assess_extraction_quality(text)
            assessment = None
            if (
                program is not None
                and jurisdiction is not None
                and as_of_date is not None
                and verification_purpose is not None
                and case_stage is not None
            ):
                context = DocumentVerificationContext(
                    program=program,
                    jurisdiction=jurisdiction,
                    as_of_date=as_of_date,
                    verification_purpose=verification_purpose,
                    case_stage=case_stage,
                )
                assessment = assess_document_context(
                    _document_rules(svc),
                    context,
                    document_type=document_type,
                    document_types=document_types,
                    candidate_fields=candidate.model_dump(exclude_none=True),
                    extraction_quality_status=quality.status,
                )
            return PublicDocumentAnalysis(
                document_type=document_type,
                document_types=document_types,
                extraction_method=method,
                extracted_text=text,
                extraction_quality=quality,
                pay_candidate=candidate,
                verification_assessment=assessment,
            )
        finally:
            body.clear()
            _scan_slot.release()

    @router.get("/api/v1/service-coverage", response_model=ServiceCoverage)
    def service_coverage(
        as_of: Annotated[date, Query()],
        svc: PolicyService = Depends(service_provider),
    ) -> ServiceCoverage:
        try:
            return build_service_coverage(_document_rules(svc), as_of)
        except (ValueError, psycopg.Error) as exc:
            logger.error(
                "service_coverage_unavailable",
                extra={"operation": "read_service_coverage", "reason": type(exc).__name__},
            )
            raise HTTPException(
                503, "Coverage could not be established from the stored policy records.",
            ) from exc

    @router.post("/api/v1/notices/draft", response_model=NoticeDraft)
    def api_generate_notice_draft(
        req: NoticeDraftRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> NoticeDraft:
        try:
            return build_notice_draft(svc._repo, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/v1/evaluate/ephemeral",
        response_model=HumanCenteredEvaluationResponse,
    )
    def api_evaluate_household_ephemeral(
        response: Response,
        req: EvaluationRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> HumanCenteredEvaluationResponse:
        """Run the household rules without writing the household to the audit record."""
        _no_store(response)
        return svc.evaluate_household_ephemeral(req)

    @router.post("/api/v1/qc/convert-pay", response_model=PayConversionTrace)
    def api_convert_pay_privately(
        response: Response,
        req: PayConversionRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> PayConversionTrace:
        """Same conversion as GET /api/v1/qc/convert-pay, with the amount in the body."""
        _no_store(response)
        try:
            return svc.convert_pay(
                raw_pay_cents=req.raw_pay_cents,
                frequency=req.frequency,
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of,
                conversion_mode=req.conversion_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    _register_document_mcp_tools(mcp, service_provider)
    return router


def _register_document_mcp_tools(
    mcp: MCPServerProtocol,
    service_provider: Callable[[], PolicyService],
) -> None:
    @mcp.tool()
    def assess_document_evidence_candidate(
        payload: DocumentEvidenceRequest,
    ) -> dict[str, Any]:
        """Checks a non-identifying candidate against stored source-linked requirements.

        Raw files, OCR text, names, and household records are not accepted through MCP.
        """
        repo = _document_rules(service_provider())
        rules = [
            rule
            for rule in repo.list_document_verification_rules(
                program=payload.program,
                jurisdiction=payload.jurisdiction,
                as_of=payload.as_of_date,
                verification_purpose=payload.verification_purpose,
                case_stage=payload.case_stage,
            )
            if is_integrity_checked_document_rule(rule)
        ]
        result = assess_document_evidence(
            program=payload.program,
            jurisdiction=payload.jurisdiction,
            as_of_date=payload.as_of_date,
            verification_purpose=payload.verification_purpose,
            case_stage=payload.case_stage,
            document_type=payload.document_type,
            document_types=[payload.document_type],
            candidate_fields={"gross_pay_cents": payload.gross_pay_cents},
            rules=rules,
        )
        return cast(dict[str, Any], jsonable_encoder(result))

    @mcp.tool()
    def get_document_verification_rules(
        payload: DocumentVerificationRuleQuery,
    ) -> dict[str, Any]:
        """Reads effective-dated document requirements and their source text without case data."""
        repo = _document_rules(service_provider())
        chapters = repo.list_chapters(
            as_of=payload.as_of_date,
            jurisdiction=payload.jurisdiction,
            program=payload.program,
        )
        rules = (
            [
                rule
                for rule in repo.list_document_verification_rules(
                    program=payload.program,
                    jurisdiction=payload.jurisdiction,
                    as_of=payload.as_of_date,
                    verification_purpose=payload.verification_purpose,
                    case_stage=payload.case_stage,
                )
                if is_integrity_checked_document_rule(rule)
            ]
            if chapters
            else []
        )
        return {
            "program": payload.program,
            "jurisdiction": payload.jurisdiction,
            "as_of_date": payload.as_of_date.isoformat(),
            "verification_purpose": payload.verification_purpose,
            "case_stage": payload.case_stage,
            "rules": cast(list[dict[str, Any]], jsonable_encoder(rules)),
            "status": "SOURCE_RULES_FOUND" if rules else "NO_VERIFIED_AUTHORITY",
        }

    @mcp.tool()
    def generate_notice_draft(payload: NoticeDraftRequest) -> dict[str, Any]:
        """Builds a non-official, citation-linked draft from verified evaluator results."""
        draft = build_notice_draft(service_provider()._repo, payload)
        return cast(dict[str, Any], jsonable_encoder(draft))
