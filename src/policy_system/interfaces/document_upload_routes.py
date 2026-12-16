"""HTTP routes for document upload jobs and worker queue access."""

from collections.abc import Callable

from fastapi import Depends, FastAPI, HTTPException, Query, Request

from policy_system.intake.ingestion_worker import (
    DocumentIngestionJob,
    UploadIntentResponse,
)
from policy_system.interfaces.api_models import CreateUploadIntentRequest
from policy_system.interfaces.policy_service import PolicyService
from policy_system.security.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    optional_auth0_staff_principal,
)


def include_document_upload_routes(
    app: FastAPI,
    service_provider: Callable[[], PolicyService],
) -> None:
    """Register upload-intent, upload-complete, and worker-drain routes."""

    @app.post("/api/v1/documents/upload-intent", response_model=UploadIntentResponse)
    def api_create_upload_intent(
        req: CreateUploadIntentRequest,
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> UploadIntentResponse:
        if auth0_principal is not None:
            eff_agency = auth0_principal.organization_id or req.agency_id
            eff_owner = auth0_principal.subject
        else:
            principal = svc.authorize_optional_request(request, required_aal="AAL1")
            eff_agency = principal.agency_id if principal else req.agency_id
            eff_owner = principal.sub if principal else req.owner_sub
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
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentIngestionJob:
        oidc_principal = (
            None
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL1")
        )
        if auth0_principal is None and oidc_principal is None:
            raise HTTPException(
                status_code=401,
                detail="Authentication is required to commit a document upload.",
            )
        try:
            job = svc.ingestion_queue.get_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if auth0_principal is not None:
            if (
                auth0_principal.role != "owner"
                and auth0_principal.organization_id
                and job.agency_id != auth0_principal.organization_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot commit a document upload belonging to another agency.",
                )
        elif (
            oidc_principal is not None
            and oidc_principal.role_code != "platform_admin"
            and job.agency_id != oidc_principal.agency_id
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
        request: Request,
        worker_id: str = Query("api-worker-1"),
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> list[DocumentIngestionJob]:
        if auth0_principal is not None:
            if not can_publish_policy(auth0_principal):
                raise HTTPException(
                    status_code=403,
                    detail="Owner access in the platform-owner organization is required to drain the ingestion queue.",
                )
            return svc.ingestion_queue.drain_ready(worker_id=worker_id)
        oidc_principal = svc.authorize_optional_request(
            request,
            required_aal="AAL3",
            forbid_applicant=True,
            allowed_roles={"platform_admin"},
        )
        if oidc_principal is None:
            raise HTTPException(
                status_code=401,
                detail=(
                    "A verified AAL3 platform administrator sign-in is required "
                    "to drain the ingestion queue."
                ),
            )
        return svc.ingestion_queue.drain_ready(worker_id=worker_id)
