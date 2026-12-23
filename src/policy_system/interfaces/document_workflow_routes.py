"""Document upload, checklist, case mapping, review decision and telemetry routes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from policy_system.intake.document_models import EXTERNAL_AI_CONSENT_DISCLOSURE
from policy_system.intake.documents import (
    DocumentSubmissionEvaluationResponse,
    MappedCaseEvaluationResponse,
    PreClassifiedDocument,
    RequiredDocumentChecklist,
    SufficiencyTelemetryReport,
)
from policy_system.interfaces.api_models import (
    DocumentChecklistRequest,
    DocumentMapToCaseRequest,
    DocumentReviewDecisionRequest,
)
from policy_system.interfaces.policy_service import PolicyService
from policy_system.quality_control.pre_issuance import PayFrequency
from policy_system.rules.jurisdiction_calendar import today_in


def create_document_workflow_router(
    service_provider: Callable[[], PolicyService],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/documents/upload",
        response_model=DocumentSubmissionEvaluationResponse,
    )
    async def api_upload_document_zero_ocr(
        file: UploadFile = File(...),
        jurisdiction: str = Form("phl"),
        as_of_date: date | None = Form(None),
        document_type: str = Form("paystub"),
        application_stage: Literal["initial", "renewal", "change", "expedited"] = Form("initial"),
        extraction_mode: Literal["multimodal_zero_ocr", "pre_classified"] = Form("pre_classified"),
        external_ai_consent: bool = Form(
            False,
            description=EXTERNAL_AI_CONSENT_DISCLOSURE,
        ),
        confidence_bps: int = Form(9600),
        human_confirmed: bool = Form(False),
        document_effective_date: date | None = Form(None),
        expiration_date: date | None = Form(None),
        gross_pay_cents: int | None = Form(None),
        pay_frequency: PayFrequency = Form("biweekly"),
        irc_7216_consent_signed: bool = Form(False),
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentSubmissionEvaluationResponse:
        if extraction_mode == "multimodal_zero_ocr" and not external_ai_consent:
            raise HTTPException(
                status_code=400,
                detail="External-model extraction requires explicit external_ai_consent=true.",
            )
        raw_bytes = await file.read()
        mime = (file.content_type or "application/pdf").strip()
        doc = PreClassifiedDocument(
            jurisdiction=jurisdiction,
            as_of_date=as_of_date or today_in(jurisdiction),
            document_type=document_type,
            application_stage=application_stage,
            extraction_mode=extraction_mode,
            external_ai_consent=external_ai_consent,
            confidence_bps=confidence_bps,
            human_confirmed=human_confirmed,
            document_effective_date=document_effective_date,
            expiration_date=expiration_date,
            gross_pay_cents=gross_pay_cents,
            pay_frequency=pay_frequency,
            irc_7216_consent_signed=irc_7216_consent_signed,
        )
        try:
            return svc.evaluate_document(doc=doc, raw_bytes=raw_bytes, mime_type=mime)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/v1/documents/checklist",
        response_model=RequiredDocumentChecklist,
    )
    def api_build_document_checklist(
        req: DocumentChecklistRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> RequiredDocumentChecklist:
        try:
            return svc.build_document_checklist(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/v1/documents/map-to-case",
        response_model=MappedCaseEvaluationResponse,
    )
    def api_map_documents_to_case(
        req: DocumentMapToCaseRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> MappedCaseEvaluationResponse:
        try:
            return svc.map_documents_to_case(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/documents/review-decision")
    def api_review_document_submission(
        req: DocumentReviewDecisionRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> dict[str, Any]:
        try:
            return svc.review_document_submission(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/documents/telemetry", response_model=SufficiencyTelemetryReport)
    def api_document_telemetry(
        svc: PolicyService = Depends(service_provider),
    ) -> SufficiencyTelemetryReport:
        return svc.document_telemetry()

    return router
