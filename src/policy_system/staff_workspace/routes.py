"""HTTP routes for the staff workspace under /api/v1/staff, signed in through OIDC.

Paths and methods match GitHub main so existing pages and clients keep working.
Every route needs an approved staff role. Responses are never cached.
"""

from __future__ import annotations

import contextlib
import secrets
from collections.abc import Awaitable, Callable, Iterator
from datetime import date, datetime
from typing import Annotated, Any, Literal, Protocol, cast
from urllib.parse import urlencode
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError
from starlette.responses import Response as StarletteResponse

from policy_system.intake.document_evidence_conflicts import (
    DocumentVerificationContext,
    EvidenceScope,
)
from policy_system.intake.local_document_reading import (
    MAX_DOCUMENT_BYTES,
    ExtractionStatus,
    PayCandidate,
    extract_document,
)
from policy_system.interfaces.api_models import EvaluationRequest, HumanCenteredEvaluationResponse
from policy_system.interfaces.policy_service import PolicyService
from policy_system.persistence.resident_invitations import ResidentInvitationStore
from policy_system.quality_control.pre_issuance import PayFrequency
from policy_system.quality_control.snap_qcs_upload_file import (
    MAX_EXPORT_REQUEST_BYTES,
    QCExportRequest,
    QCExportValidationError,
    build_snap_qcs_export,
    snap_qcs_schema,
)
from policy_system.rules.evaluator import DwellingAndCaseFacts
from policy_system.rules.household_units import PersonFact
from policy_system.security.oidc_sign_in import install_oidc_sign_in
from policy_system.security.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    oidc_browser_config,
    require_roles,
    require_staff_principal,
)
from policy_system.staff_workspace.case_sessions import (
    SESSION_IDLE_TIMEOUT_MINUTES,
    ActiveStaffSession,
    CorrectiveActionRecord,
    DocumentReviewRecord,
    StaffIntakeSummary,
    StaffWorkspaceStore,
    add_document,
    create_intake,
    get_document,
    refresh_document_conflicts,
    require_document_owner,
    require_intake_owner,
    visible_documents,
    visible_intakes,
)

STAFF_API_PREFIX = "/api/v1/staff"


class StaffDocumentAssessor(Protocol):
    """Checks one scanned document against stored document-verification rules.

    GitHub main's ``document_verification.assess_document_context`` has this shape. When
    no assessor is set on ``app.state.staff_document_assessor``, uploads keep
    ``verification_assessment`` empty and every other step works the same.
    """

    def __call__(
        self,
        repo: Any,
        context: DocumentVerificationContext,
        document_type: str,
        candidate_fields: dict[str, object],
        extraction_quality_status: ExtractionStatus | None = None,
        document_types: list[str] | None = None,
    ) -> object: ...


class ConfirmDocumentRequest(BaseModel):
    confirmed: bool
    gross_pay_cents: int | None = Field(default=None, ge=0)
    pay_frequency: PayFrequency | None = None
    evidence_revision: str = Field(default="", max_length=64)
    conflict_review_reason: str | None = Field(default=None, min_length=1, max_length=1000)


class DocumentEvaluationRequest(BaseModel):
    members: list[PersonFact] = Field(min_length=1)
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


class ResidentUploadInvitationCreateRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ResidentUploadInvitationSummary(BaseModel):
    invitation_id: UUID
    created_at: datetime
    expires_at: datetime


class ResidentUploadInvitationCreated(ResidentUploadInvitationSummary):
    invitation_url: str = Field(min_length=1, max_length=2048)


StaffAny = Annotated[StaffPrincipal, Depends(require_staff_principal)]
CaseworkerOrSupervisor = Annotated[
    StaffPrincipal, Depends(require_roles("caseworker", "supervisor"))
]
ReviewerOrSupervisor = Annotated[StaffPrincipal, Depends(require_roles("reviewer", "supervisor"))]
SupervisorOnly = Annotated[StaffPrincipal, Depends(require_roles("supervisor"))]
DocumentViewer = Annotated[
    StaffPrincipal, Depends(require_roles("caseworker", "reviewer", "supervisor"))
]
QCExporter = Annotated[
    StaffPrincipal, Depends(require_roles("caseworker", "reviewer", "supervisor", "owner"))
]


def _visible_record(
    session: ActiveStaffSession,
    principal: StaffPrincipal,
    document_id: str,
) -> DocumentReviewRecord:
    return next(
        item for item in visible_documents(session, principal)
        if item.document_id == document_id
    )


def create_staff_workspace_router(
    service_provider: Callable[[], PolicyService],
    staff_store: StaffWorkspaceStore | None = None,
    invitation_store: ResidentInvitationStore | None = None,
) -> APIRouter:
    """Builds the /api/v1/staff routes backed by PostgreSQL workspace persistence."""
    store = staff_store or StaffWorkspaceStore()
    router = APIRouter()

    def require_invitation_store() -> ResidentInvitationStore:
        if invitation_store is None:
            raise HTTPException(
                status_code=503,
                detail="Resident invitations are not configured for this environment.",
            )
        return invitation_store

    def invitation_agency(principal: StaffPrincipal) -> str:
        if not principal.organization_id:
            raise HTTPException(
                status_code=403,
                detail="An agency-bound staff account is required to issue invitations.",
            )
        return principal.organization_id

    @router.get(
        f"{STAFF_API_PREFIX}/resident-upload-invitations",
        response_model=list[ResidentUploadInvitationSummary],
    )
    def api_list_resident_upload_invitations(
        principal: SupervisorOnly,
        invite_store: ResidentInvitationStore = Depends(require_invitation_store),
    ) -> list[dict[str, object]]:
        try:
            return invite_store.list_active(
                agency_id=invitation_agency(principal),
                role=principal.role,
                aal_level=principal.aal_level,
                subject=principal.subject,
            )
        except psycopg.Error as exc:
            raise HTTPException(
                status_code=503,
                detail="Resident invitations are temporarily unavailable.",
            ) from exc

    @router.post(
        f"{STAFF_API_PREFIX}/resident-upload-invitations",
        response_model=ResidentUploadInvitationCreated,
        status_code=201,
    )
    def api_create_resident_upload_invitation(
        body: ResidentUploadInvitationCreateRequest,
        request: Request,
        principal: SupervisorOnly,
        invite_store: ResidentInvitationStore = Depends(require_invitation_store),
    ) -> dict[str, object]:
        runtime = getattr(request.app.state, "oidc_runtime", None)
        if runtime is None:
            raise HTTPException(status_code=503, detail="Sign-in is not configured.")
        try:
            invitation = invite_store.create(
                email=body.email,
                agency_id=invitation_agency(principal),
                created_by_subject=principal.subject,
                created_by_role=principal.role,
                aal_level=principal.aal_level,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except psycopg.Error as exc:
            raise HTTPException(
                status_code=503,
                detail="Resident invitations are temporarily unavailable.",
            ) from exc

        invitation_url = (
            f"{runtime.app_base_url}/auth/login?"
            f"{urlencode({'invite': invitation['token'], 'returnTo': '/documents'})}"
        )
        return {
            "invitation_id": invitation["invitation_id"],
            "created_at": invitation["created_at"],
            "expires_at": invitation["expires_at"],
            "invitation_url": invitation_url,
        }

    @router.delete(
        f"{STAFF_API_PREFIX}/resident-upload-invitations/{{invitation_id}}",
        status_code=204,
    )
    def api_revoke_resident_upload_invitation(
        invitation_id: UUID,
        principal: SupervisorOnly,
        invite_store: ResidentInvitationStore = Depends(require_invitation_store),
    ) -> Response:
        try:
            revoked = invite_store.revoke(
                invitation_id=invitation_id,
                agency_id=invitation_agency(principal),
                role=principal.role,
                aal_level=principal.aal_level,
                subject=principal.subject,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except psycopg.Error as exc:
            raise HTTPException(
                status_code=503,
                detail="Resident invitations are temporarily unavailable.",
            ) from exc
        if not revoked:
            raise HTTPException(status_code=404, detail="The active invitation was not found.")
        return Response(status_code=204)

    @contextlib.contextmanager
    def open_workspace(
        principal: StaffPrincipal,
        *,
        write: bool = False,
    ) -> Iterator[ActiveStaffSession]:
        try:
            with store.open(service_provider()._repo, principal, write=write) as session:
                yield session
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc).strip("'\"")) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @contextlib.contextmanager
    def open_document_tx(
        principal: StaffPrincipal,
        document_id: str,
        *,
        write: bool = False,
    ) -> Iterator[tuple[ActiveStaffSession, DocumentReviewRecord]]:
        try:
            with store.open(service_provider()._repo, principal, write=write) as session:
                yield session, get_document(session, document_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    def require_owner_of(record: DocumentReviewRecord, principal: StaffPrincipal) -> None:
        try:
            require_document_owner(record, principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.get(f"{STAFF_API_PREFIX}/config")
    def api_staff_browser_config(request: Request) -> dict[str, str | bool]:
        return oidc_browser_config(request)

    @router.get(f"{STAFF_API_PREFIX}/me")
    def api_staff_identity(principal: StaffAny) -> dict[str, str | bool | None]:
        return {
            "subject": principal.subject,
            "role": principal.role,
            "organization_id": principal.organization_id,
            "can_publish_policy": can_publish_policy(principal),
        }

    @router.get(f"{STAFF_API_PREFIX}/qc-exports/schema")
    def api_snap_qcs_export_schema(
        case_type: Annotated[Literal["Active", "Negative"], Query()],
        principal: QCExporter,
    ) -> dict[str, Any]:
        return snap_qcs_schema(case_type)

    @router.post(
        f"{STAFF_API_PREFIX}/qc-exports/download",
        response_class=Response,
        responses={
            200: {
                "description": "Validated SNAP-QCS text file; the response is not stored.",
                "content": {"text/plain": {"schema": {"type": "string", "format": "binary"}}},
            },
            413: {"description": "Export input exceeds the request size limit."},
            415: {"description": "Request must use application/json."},
            422: {"description": "Export fields or official QC rules are not satisfied."},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/json": {"schema": QCExportRequest.model_json_schema()}},
            },
        },
    )
    async def api_download_snap_qcs_export(request: Request, principal: QCExporter) -> Response:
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
                {"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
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

    @router.post(f"{STAFF_API_PREFIX}/session")
    def api_start_staff_session(
        principal: StaffAny,
    ) -> dict[str, Any]:
        if principal.role not in {"owner", "caseworker", "reviewer", "supervisor"}:
            raise HTTPException(
                status_code=403,
                detail="This role cannot open a staff case session.",
            )
        try:
            session = store.start(service_provider()._repo, principal)
        except RuntimeError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {
            "started": True,
            "created_at": session.created_at,
            "idle_timeout_minutes": SESSION_IDLE_TIMEOUT_MINUTES,
            "document_count": len(session.documents),
        }

    @router.get(f"{STAFF_API_PREFIX}/session")
    def api_read_staff_session(principal: StaffAny) -> dict[str, Any]:
        with open_workspace(principal, write=False) as session:
            return {
                "created_at": session.created_at,
                "idle_timeout_minutes": SESSION_IDLE_TIMEOUT_MINUTES,
                "document_count": len(session.documents),
            }

    @router.delete(f"{STAFF_API_PREFIX}/session")
    def api_end_staff_session(
        principal: StaffAny,
    ) -> dict[str, bool]:
        """Leaves the shared workspace view in this browser; the organization's work stays."""
        return {"left": True}

    @router.post(f"{STAFF_API_PREFIX}/workspace/clear")
    def api_clear_staff_workspace(
        principal: SupervisorOnly,
    ) -> dict[str, bool]:
        try:
            store.clear(service_provider()._repo, principal)
        except KeyError as exc:
            raise HTTPException(status_code=401, detail=str(exc).strip("'\"")) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"cleared": True}

    @router.get(f"{STAFF_API_PREFIX}/intakes", response_model=list[StaffIntakeSummary])
    def api_list_staff_intakes(
        principal: CaseworkerOrSupervisor,
    ) -> list[StaffIntakeSummary]:
        with open_workspace(principal, write=False) as session:
            return visible_intakes(session, principal)

    @router.post(f"{STAFF_API_PREFIX}/intakes", response_model=StaffIntakeSummary)
    def api_create_staff_intake(
        principal: CaseworkerOrSupervisor,
    ) -> StaffIntakeSummary:
        with open_workspace(principal, write=True) as session:
            try:
                return create_intake(session, principal.subject)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @router.post(f"{STAFF_API_PREFIX}/documents", response_model=DocumentReviewRecord)
    async def api_upload_staff_document(
        request: Request,
        principal: CaseworkerOrSupervisor,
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
        evidence_scope = None
        if evidence_scope_header is not None:
            with open_workspace(principal, write=False) as session:
                try:
                    evidence_scope = EvidenceScope.model_validate_json(evidence_scope_header)
                    require_intake_owner(session, evidence_scope.intake_id, principal)
                except ValidationError as exc:
                    raise HTTPException(
                        422, "Enter a valid intake, member, fact reference, and ordered date range.",
                    ) from exc
                except KeyError as exc:
                    raise HTTPException(404, str(exc).strip("'\"")) from exc
                except PermissionError as exc:
                    raise HTTPException(403, str(exc)) from exc
        else:
            with open_workspace(principal, write=False):
                pass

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
            document_type, extracted_text, candidate, method, document_types = (
                await run_in_threadpool(extract_document, bytes(body), content_type)
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            body.clear()
        assessor = cast(
            StaffDocumentAssessor | None,
            getattr(request.app.state, "staff_document_assessor", None),
        )
        # Re-open inside a write transaction in case the session expired or was cleared during OCR.
        with open_workspace(principal, write=True) as session:
            try:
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
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if verification_context is not None and assessor is not None:
                assessment = assessor(
                    service_provider()._repo,
                    verification_context,
                    document_type,
                    candidate.model_dump(exclude_none=True),
                    cast(ExtractionStatus, record.extraction_quality["status"]),
                    document_types=document_types,
                )
                record.verification_assessment = cast(
                    dict[str, object], jsonable_encoder(assessment)
                )
            return _visible_record(session, principal, record.document_id)

    @router.get(f"{STAFF_API_PREFIX}/documents", response_model=list[DocumentReviewRecord])
    def api_list_staff_documents(
        principal: DocumentViewer,
    ) -> list[DocumentReviewRecord]:
        with open_workspace(principal, write=False) as session:
            return visible_documents(session, principal)

    @router.post(
        f"{STAFF_API_PREFIX}/documents/{{document_id}}/confirm",
        response_model=DocumentReviewRecord,
    )
    def api_confirm_document_extraction(
        document_id: str,
        req: ConfirmDocumentRequest,
        principal: CaseworkerOrSupervisor,
    ) -> DocumentReviewRecord:
        with open_document_tx(principal, document_id, write=True) as (session, record):
            require_owner_of(record, principal)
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
                    PayCandidate(gross_pay_cents=req.gross_pay_cents, pay_frequency=req.pay_frequency)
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
            return _visible_record(session, principal, record.document_id)

    @router.post(
        f"{STAFF_API_PREFIX}/documents/{{document_id}}/evaluate",
        response_model=HumanCenteredEvaluationResponse,
    )
    def api_evaluate_confirmed_document(
        document_id: str,
        req: DocumentEvaluationRequest,
        principal: CaseworkerOrSupervisor,
    ) -> HumanCenteredEvaluationResponse:
        svc = service_provider()
        with open_document_tx(principal, document_id, write=True) as (session, record):
            require_owner_of(record, principal)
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
                person_ids = [member.person_id for member in req.members]
                if len(person_ids) != len(set(person_ids)):
                    raise HTTPException(status_code=422, detail="Household member IDs must be unique.")
                if req.member_id not in person_ids:
                    raise HTTPException(
                        status_code=422,
                        detail="member_id must identify a submitted member.",
                    )
                try:
                    converted = svc.convert_pay(
                        record.confirmed_pay.gross_pay_cents,
                        record.confirmed_pay.pay_frequency,
                        jurisdiction=req.case.jurisdiction,
                        as_of_date=req.case.as_of_date,
                        conversion_mode="federal_273_10_default",
                    )
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail="Confirmed pay could not be converted.",
                    ) from exc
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

    @router.post(f"{STAFF_API_PREFIX}/review-queue/sample")
    def api_sample_review_queue(
        req: ReviewSampleRequest,
        principal: SupervisorOnly,
    ) -> dict[str, Any]:
        with open_workspace(principal, write=True) as session:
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

    @router.post(
        f"{STAFF_API_PREFIX}/review-queue/{{document_id}}/decision",
        response_model=DocumentReviewRecord,
    )
    def api_review_sampled_document(
        document_id: str,
        req: ReviewDecisionRequest,
        principal: ReviewerOrSupervisor,
    ) -> DocumentReviewRecord:
        with open_document_tx(principal, document_id, write=True) as (session, record):
            with session.lock:
                refresh_document_conflicts(session)
                if (
                    record.conflict_status == "CONFLICT_REQUIRES_STAFF_REVIEW"
                    or record.worker_confirmed_by is None
                ) and req.decision == "accepted":
                    raise HTTPException(
                        409, "Unconfirmed or conflicting evidence cannot be accepted. "
                        "Request correction or another review.",
                    )
                if not record.sampled_for_review:
                    raise HTTPException(
                        status_code=409,
                        detail="Only supervisor-selected review samples can be decided.",
                    )
                if (
                    record.assigned_reviewer
                    and principal.role == "reviewer"
                    and record.assigned_reviewer != principal.subject
                ):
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
            return _visible_record(session, principal, record.document_id)

    @router.get(f"{STAFF_API_PREFIX}/reports")
    def api_staff_review_report(principal: SupervisorOnly) -> dict[str, Any]:
        with open_workspace(principal, write=False) as session:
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

    @router.post(f"{STAFF_API_PREFIX}/corrective-actions", response_model=CorrectiveActionRecord)
    def api_add_corrective_action(
        req: NewCorrectiveActionRequest,
        principal: SupervisorOnly,
    ) -> CorrectiveActionRecord:
        with open_document_tx(principal, req.document_id, write=True) as (session, record):
            with session.lock:
                action = CorrectiveActionRecord(document_id=record.document_id, action=req.action)
                session.corrective_actions.append(action)
                record.state = "corrective_action"
                record.corrective_action = action.action
            return action

    @router.post(f"{STAFF_API_PREFIX}/corrective-actions/{{document_id}}/resolve")
    def api_resolve_corrective_action(
        document_id: str,
        req: CorrectiveActionUpdateRequest,
        principal: SupervisorOnly,
    ) -> dict[str, str]:
        with open_document_tx(principal, document_id, write=True) as (session, record):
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

    return router


async def keep_staff_responses_private(
    request: Request,
    call_next: Callable[[Request], Awaitable[StarletteResponse]],
) -> StarletteResponse:
    """Stops browsers and proxies from storing staff workspace responses."""
    response = await call_next(request)
    if request.url.path.startswith(STAFF_API_PREFIX):
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
    return response


def install_staff_workspace(
    app: FastAPI,
    service_provider: Callable[[], PolicyService],
) -> StaffWorkspaceStore:
    """Adds OIDC sign-in and PostgreSQL-backed /api/v1/staff routes to the app."""
    invitation_store = ResidentInvitationStore.from_environment()
    app.state.resident_invitation_store = invitation_store
    install_oidc_sign_in(app, invitation_store)
    store = StaffWorkspaceStore()
    app.state.staff_workspace_store = store
    app.include_router(
        create_staff_workspace_router(service_provider, store, invitation_store),
    )
    app.middleware("http")(keep_staff_responses_private)
    return store


__all__ = [
    "ConfirmDocumentRequest",
    "CorrectiveActionUpdateRequest",
    "DocumentEvaluationRequest",
    "NewCorrectiveActionRequest",
    "ReviewDecisionRequest",
    "ReviewSampleRequest",
    "ResidentUploadInvitationCreateRequest",
    "ResidentUploadInvitationCreated",
    "ResidentUploadInvitationSummary",
    "StaffDocumentAssessor",
    "create_staff_workspace_router",
    "install_staff_workspace",
    "keep_staff_responses_private",
]
