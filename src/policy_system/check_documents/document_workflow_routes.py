"""Document upload, checklist, case mapping, review decision and telemetry routes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from policy_system.check_documents.document_models import (
    EXTERNAL_AI_CONSENT_DISCLOSURE,
    new_unlinked_upload_identifiers,
)
from policy_system.check_documents.documents import (
    DocumentSubmissionEvaluationResponse,
    MappedCaseEvaluationResponse,
    PreClassifiedDocument,
    RequiredDocumentChecklist,
    SufficiencyTelemetryReport,
)
from policy_system.connect_software.api_models import (
    DocumentChecklistRequest,
    DocumentMapToCaseRequest,
    DocumentReviewDecisionRequest,
)
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.web_app.policy_service import PolicyService
from policy_system.work_a_case.quality_control.pre_issuance import PayFrequency
from policy_system.work_a_case.staff_access import (
    DocumentUploaderPrincipal,
    StaffPrincipal,
    can_publish_policy,
    require_document_review_staff,
    require_document_uploader,
)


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
        _uploader: DocumentUploaderPrincipal = Depends(require_document_uploader),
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
        case_id, person_id = new_unlinked_upload_identifiers()
        doc = doc.model_copy(update={"case_id": case_id, "person_id": person_id})
        try:
            return svc.evaluate_document(
                doc=doc,
                raw_bytes=raw_bytes,
                mime_type=mime,
                agency_id=_uploader.organization_id,
                owner_sub=_uploader.subject,
            )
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
        reviewer: StaffPrincipal = Depends(require_document_review_staff),
        svc: PolicyService = Depends(service_provider),
    ) -> dict[str, Any]:
        if req.is_vita_quality_review:
            raise HTTPException(
                status_code=403,
                detail="VITA quality review requires a separately authorized reviewer identity.",
            )
        record = next(
            (item for item in svc.documents.submissions if item.submission_id == req.record_id),
            None,
        ) or next(
            (item for item in svc.documents.fti_extractions if item.fti_extraction_id == req.record_id),
            None,
        )
        if record is not None and not can_publish_policy(reviewer):
            if not reviewer.organization_id or record.agency_id != reviewer.organization_id:
                raise HTTPException(
                    status_code=403,
                    detail="This document belongs to another agency.",
                )
        try:
            authorized_request = req.model_copy(
                update={
                    "reviewer_role": "caseworker",
                    "principal_sub": reviewer.subject,
                }
            )
            return svc.review_document_submission(authorized_request)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/documents/telemetry", response_model=SufficiencyTelemetryReport)
    def api_document_telemetry(
        reviewer: StaffPrincipal = Depends(require_document_review_staff),
        svc: PolicyService = Depends(service_provider),
    ) -> SufficiencyTelemetryReport:
        if can_publish_policy(reviewer):
            return svc.document_telemetry()
        if not reviewer.organization_id:
            raise HTTPException(
                status_code=403,
                detail="An organization-bound account is required to view document telemetry.",
            )
        return svc.document_telemetry(agency_id=reviewer.organization_id)

    return router
