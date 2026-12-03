"""Transient public document extraction; separate from protected staff records."""

from __future__ import annotations

import asyncio
from datetime import date
from threading import BoundedSemaphore
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from policy_system.document_intelligence import (
    MAX_DOCUMENT_BYTES,
    DocumentExtractionQuality,
    PayCandidate,
    assess_extraction_quality,
    extract_document,
)
from policy_system.document_verification import (
    DocumentEvidenceAssessment,
    DocumentEvidenceRecheckRequest,
    DocumentVerificationContext,
    EvidenceComparison,
    EvidenceComparisonRequest,
    assess_document_context,
    compare_document_candidates,
    is_integrity_checked_document_rule,
)
from policy_system.repository import DocumentVerificationRuleRecord

router = APIRouter()
_scan_slot = BoundedSemaphore(1)
_ACCEPTED_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})
_VERIFICATION_PURPOSES = [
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
_CASE_STAGES = [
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


def _policy_service(request: Request) -> Any:
    provider = getattr(request.app.state, "service_provider", None)
    if not callable(provider):
        raise HTTPException(503, "The policy rules service is not available.")
    return provider()


@router.get("/api/v1/document-verification/catalog")
def document_verification_catalog(request: Request) -> dict[str, object]:
    """Lists active policy scopes and the purposes supported by this scanner."""
    service = _policy_service(request)
    today = date.today()
    scopes = {
        (chapter.program, chapter.jurisdiction_code)
        for chapter in service._repo.list_chapter_versions()
        if chapter.effective_from <= today
        and (chapter.effective_to is None or today < chapter.effective_to)
    }
    return {
        "scopes": [
            {"program": program, "jurisdiction": jurisdiction}
            for program, jurisdiction in sorted(scopes)
        ],
        "verification_purposes": _VERIFICATION_PURPOSES,
        "case_stages": _CASE_STAGES,
    }


@router.get("/api/v1/document-verification/rules")
def document_verification_rules(
    request: Request,
    program: Annotated[str, Query(min_length=1, max_length=200)],
    jurisdiction: Annotated[
        str, Query(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
    ],
    as_of_date: Annotated[date, Query()],
    verification_purpose: str | None = Query(default=None, max_length=100),
    case_stage: str | None = Query(default=None, max_length=60),
) -> list[DocumentVerificationRuleRecord]:
    """Returns active rules with intact quote checksums and HTTPS source links."""
    service = _policy_service(request)
    return [
        rule
        for rule in service._repo.list_document_verification_rules(
            program=program,
            jurisdiction=jurisdiction,
            as_of=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
        )
        if is_integrity_checked_document_rule(rule)
    ]


@router.post(
    "/api/v1/document-verification/compare",
    response_model=EvidenceComparison,
)
def compare_public_evidence(
    response: Response,
    payload: EvidenceComparisonRequest,
) -> EvidenceComparison:
    """Compare caller-supplied candidates without retaining an intake or its documents."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return compare_document_candidates(payload.documents)


@router.post(
    "/api/v1/document-verification/assess",
    response_model=DocumentEvidenceAssessment,
)
def reassess_public_document(
    request: Request,
    response: Response,
    payload: DocumentEvidenceRecheckRequest,
) -> DocumentEvidenceAssessment:
    """Recheck corrected, non-identifying candidates without uploading or retaining a file."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    context = DocumentVerificationContext(
        program=payload.program,
        jurisdiction=payload.jurisdiction,
        as_of_date=payload.as_of_date,
        verification_purpose=payload.verification_purpose,
        case_stage=payload.case_stage,
    )
    return assess_document_context(
        _policy_service(request)._repo,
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
    program: str | None = Query(default=None, max_length=200),
    jurisdiction: str | None = Query(
        default=None, min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$"
    ),
    as_of_date: date | None = None,
    verification_purpose: str | None = Query(default=None, max_length=100),
    case_stage: str | None = Query(default=None, max_length=60),
) -> PublicDocumentAnalysis:
    """Extract in memory; never create a case, staff session, audit event, or stored file."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in _ACCEPTED_TYPES:
        raise HTTPException(415, "Choose a PDF, PNG, JPEG, or TIFF document.")
    length = request.headers.get("content-length")
    if length and (not length.isdecimal() or len(length) > 12 or int(length) > MAX_DOCUMENT_BYTES):
        raise HTTPException(413, "The document exceeds the 12 MiB upload limit.")
    if not _scan_slot.acquire(blocking=False):
        raise HTTPException(
            429, "The public scanner is processing another document. Try again shortly.",
            headers={"Retry-After": "5"},
        )
    body = bytearray()
    try:
        try:
            async with asyncio.timeout(60):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > MAX_DOCUMENT_BYTES:
                        raise HTTPException(413, "The document exceeds the 12 MiB upload limit.")
                    body.extend(chunk)
        except TimeoutError as exc:
            raise HTTPException(408, "The upload timed out. Try a smaller document.") from exc
        try:
            document_type, text, candidate, method, document_types = await run_in_threadpool(
                extract_document, bytes(body), content_type,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(
                503,
                "Local OCR is unavailable or did not finish. "
                "An operator must check the OCR runtime.",
            ) from exc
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
                _policy_service(request)._repo,
                context,
                document_type=document_type,
                document_types=document_types,
                candidate_fields=candidate.model_dump(exclude_none=True),
                extraction_quality_status=assess_extraction_quality(text).status,
            )
        return PublicDocumentAnalysis(
            document_type=document_type, document_types=document_types,
            extraction_method=method,
            extracted_text=text,
            extraction_quality=assess_extraction_quality(text),
            pay_candidate=candidate,
            verification_assessment=assessment,
        )
    finally:
        body.clear()
        _scan_slot.release()
