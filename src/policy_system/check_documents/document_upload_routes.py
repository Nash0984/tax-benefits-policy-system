"""HTTP routes for document upload jobs and worker queue access."""

from collections.abc import Callable

from fastapi import Depends, FastAPI, HTTPException, Query

from policy_system.check_documents.document_models import new_unlinked_upload_identifiers
from policy_system.check_documents.ingestion_worker import (
    DocumentIngestionJob,
    UploadIntentResponse,
)
from policy_system.connect_software.api_models import CreateUploadIntentRequest
from policy_system.web_app.policy_service import PolicyService
from policy_system.work_a_case.staff_access import (
    DocumentUploaderPrincipal,
    StaffPrincipal,
    can_publish_policy,
    require_document_uploader,
    require_staff_principal,
)


def include_document_upload_routes(
    app: FastAPI,
    service_provider: Callable[[], PolicyService],
) -> None:
    """Register upload-intent, upload-complete, and worker-drain routes."""

    @app.post("/api/v1/documents/upload-intent", response_model=UploadIntentResponse)
    def api_create_upload_intent(
        req: CreateUploadIntentRequest,
        uploader: DocumentUploaderPrincipal = Depends(require_document_uploader),
        svc: PolicyService = Depends(service_provider),
    ) -> UploadIntentResponse:
        identifiers = (
            new_unlinked_upload_identifiers()
            if uploader.actor_type == "resident"
            else (req.document.case_id, req.document.person_id)
        )
        doc_metadata = req.document.model_copy(
            update={
                "agency_id": uploader.organization_id,
                "owner_sub": uploader.subject,
                "case_id": identifiers[0],
                "person_id": identifiers[1],
            }
        )
        try:
            return svc.ingestion_queue.create_upload_intent(
                agency_id=uploader.organization_id,
                owner_sub=uploader.subject,
                doc_metadata=doc_metadata,
                expected_mime_type=req.expected_mime_type,
                expected_sha256=req.expected_sha256,
                members=req.members,
                case=req.case,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/documents/upload-complete/{job_id}",
        response_model=DocumentIngestionJob,
    )
    def api_commit_upload_complete(
        job_id: str,
        uploader: DocumentUploaderPrincipal = Depends(require_document_uploader),
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentIngestionJob:
        try:
            job = svc.ingestion_queue.get_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        has_access = (
            job.owner_sub == uploader.subject
            and job.agency_id == uploader.organization_id
            if uploader.actor_type == "resident"
            else uploader.staff_role == "owner"
            or job.agency_id == uploader.organization_id
        )
        if not has_access:
            raise HTTPException(
                status_code=403,
                detail="Cannot commit a document upload outside your access boundary.",
            )
        try:
            return svc.ingestion_queue.commit_upload_and_enqueue(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/documents/worker/drain",
        response_model=list[DocumentIngestionJob],
    )
    def api_drain_ingestion_queue(
        worker_id: str = Query("api-worker-1"),
        oidc_staff: StaffPrincipal = Depends(require_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> list[DocumentIngestionJob]:
        if not can_publish_policy(oidc_staff):
            raise HTTPException(
                status_code=403,
                detail="Owner access in the platform-owner organization is required to drain the ingestion queue.",
            )
        return svc.ingestion_queue.drain_ready(worker_id=worker_id)
