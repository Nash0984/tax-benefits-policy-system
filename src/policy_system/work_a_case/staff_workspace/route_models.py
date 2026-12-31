from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, Field

from policy_system.check_documents.document_evidence_conflicts import DocumentVerificationContext
from policy_system.check_documents.local_document_reading import ExtractionStatus
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.work_a_case.quality_control.pre_issuance import PayFrequency
from policy_system.work_a_case.staff_access import (
    StaffPrincipal,
    require_roles,
    require_staff_principal,
)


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
