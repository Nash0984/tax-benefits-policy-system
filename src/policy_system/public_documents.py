"""Transient public document extraction; separate from protected staff records."""

from __future__ import annotations

import asyncio
from datetime import date
from threading import BoundedSemaphore
from typing import Annotated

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
    assess_document_evidence,
    is_verified_document_rule,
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
]
_CASE_STAGES = [
    {"value": "initial_application", "label": "Initial application"},
    {"value": "recertification", "label": "Recertification or renewal"},
    {"value": "reported_change", "label": "Reported change"}
]


class PublicDocumentAnalysis(BaseModel):
    document_type: str
    extraction_method: str
    extracted_text: str
    extraction_quality: DocumentExtractionQuality
    pay_candidate: PayCandidate
    verification_assessment: DocumentEvidenceAssessment | None = None
    confirmation_required: bool = True
    upload_retained: bool = False


def _policy_service(request: Request):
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
    """Returns only active, source-hashed rules for the requested scope."""
    service = _policy_service(request)
    chapters = service._repo.list_chapters(
        as_of=as_of_date,
        jurisdiction=jurisdiction,
        program=program,
    )
    if not chapters:
        return []
    return [
        rule
        for rule in service._repo.list_document_verification_rules(
            program=program,
            jurisdiction=jurisdiction,
            as_of=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
        )
        if is_verified_document_rule(rule)
    ]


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
            document_type, text, candidate, method = await run_in_threadpool(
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
        if all((program, jurisdiction, as_of_date, verification_purpose, case_stage)):
            service = _policy_service(request)
            chapters = service._repo.list_chapters(
                as_of=as_of_date,
                jurisdiction=jurisdiction,
                program=program,
            )
            rules = (
                service._repo.list_document_verification_rules(
                    program=program,
                    jurisdiction=jurisdiction,
                    as_of=as_of_date,
                    verification_purpose=verification_purpose,
                    case_stage=case_stage,
                )
                if chapters
                else []
            )
            assessment = assess_document_evidence(
                program=program,
                jurisdiction=jurisdiction,
                as_of_date=as_of_date,
                verification_purpose=verification_purpose,
                case_stage=case_stage,
                document_type=document_type,
                candidate_fields=candidate.model_dump(exclude_none=True),
                rules=rules,
            )
        return PublicDocumentAnalysis(
            document_type=document_type, extraction_method=method,
            extracted_text=text,
            extraction_quality=assess_extraction_quality(text),
            pay_candidate=candidate,
            verification_assessment=assessment,
        )
    finally:
        body.clear()
        _scan_slot.release()
