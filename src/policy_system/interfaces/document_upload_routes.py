"""HTTP routes for document upload jobs and worker queue access."""

from collections.abc import Callable

from fastapi import Depends, FastAPI, HTTPException, Query

from policy_system.intake.ingestion_worker import (
    DocumentIngestionJob,
    UploadIntentResponse,
)
from policy_system.interfaces.api_models import CreateUploadIntentRequest
from policy_system.interfaces.policy_service import PolicyService
from policy_system.security.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    optional_oidc_staff_principal,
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
        oidc_staff: StaffPrincipal | None = Depends(optional_oidc_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> UploadIntentResponse:
        if oidc_staff is not None:
            eff_agency = oidc_staff.organization_id or req.agency_id
            eff_owner = oidc_staff.subject
        else:
            eff_agency = req.agency_id
            eff_owner = req.owner_sub
        try:
            return svc.ingestion_queue.create_upload_intent(
                agency_id=eff_agency,
                owner_sub=eff_owner,
                doc_metadata=req.document,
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
        oidc_staff: StaffPrincipal = Depends(require_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentIngestionJob:
        try:
            job = svc.ingestion_queue.get_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if (
            oidc_staff.role != "owner"
            and oidc_staff.organization_id
            and job.agency_id != oidc_staff.organization_id
        ):
            raise HTTPException(
                status_code=403,
                detail="Cannot commit a document upload belonging to another agency.",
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
