"""The staff case workspace: one shared, memory-only session per verified organization.

Documents, intake groups and corrective actions live only in process memory. A session
ends after 30 idle minutes, when a supervisor clears it, or when the server restarts.
Nothing here is written to the database or the audit ledger.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from policy_system.intake.document_evidence_conflicts import (
    DocumentFactConflict,
    DocumentVerificationContext,
    EvidenceCandidate,
    EvidenceScope,
    compare_document_candidates,
)
from policy_system.intake.local_document_reading import (
    PayCandidate,
    assess_extraction_quality,
)
from policy_system.security.staff_access import StaffPrincipal

MAX_SESSION_DOCUMENTS = 25
MAX_SESSION_INTAKES = 25
MAX_ACTIVE_STAFF_SESSIONS = 100
SESSION_IDLE_TIMEOUT_MINUTES = 30
SESSION_IDLE_TIMEOUT = timedelta(minutes=SESSION_IDLE_TIMEOUT_MINUTES)

DocumentType = str
ReviewState = str
ReviewAction = str


class StaffIntakeSummary(BaseModel):
    intake_id: str
    label: str
    created_at: datetime


@dataclass
class ActiveStaffIntake:
    intake_id: str
    label: str
    created_by_subject: str
    created_at: datetime


class DocumentReviewRecord(BaseModel):
    document_id: str
    uploaded_by_subject: str
    evidence_scope: EvidenceScope | None = None
    document_type: DocumentType
    document_types: list[str] = Field(default_factory=list)
    extraction_method: str
    extracted_text: str
    extraction_quality: dict[str, object]
    pay_candidate: PayCandidate
    candidate_fields: dict[str, object] = Field(default_factory=dict)
    verification_context: DocumentVerificationContext | None = None
    verification_assessment: dict[str, object] | None = None
    conflict_status: Literal[
        "NO_CONFLICT", "CONFLICT_REQUIRES_STAFF_REVIEW", "CONFLICT_REVIEWED_BY_STAFF",
    ] = "NO_CONFLICT"
    conflicts: list[DocumentFactConflict] = Field(default_factory=list)
    evidence_revision: str = ""
    conflict_reviewed_revision: str | None = None
    conflict_review_reason: str | None = None
    state: ReviewState
    uploaded_at: datetime
    worker_confirmed_by: str | None = None
    confirmed_pay: PayCandidate | None = None
    pay_conversion: dict[str, object] | None = None
    evaluation: dict[str, object] | None = None
    sampled_for_review: bool = False
    assigned_reviewer: str | None = None
    review_decision: ReviewAction | None = None
    reviewer_subject: str | None = None
    corrective_action: str | None = None


class CorrectiveActionRecord(BaseModel):
    document_id: str
    action: str = Field(min_length=1, max_length=2000)
    status: str = Field(default="open", pattern="^(open|resolved)$")


@dataclass
class ActiveStaffSession:
    session_id: str
    owner_subject: str
    organization_id: str | None
    created_at: datetime
    last_activity: datetime
    documents: dict[str, DocumentReviewRecord] = field(default_factory=dict)
    intakes: dict[str, ActiveStaffIntake] = field(default_factory=dict)
    corrective_actions: list[CorrectiveActionRecord] = field(default_factory=list)
    lock: RLock = field(default_factory=RLock, repr=False)


class EphemeralStaffSessions:
    """Process-memory case workspace with idle expiry and explicit session clearing."""

    def __init__(self) -> None:
        self._sessions: dict[str, ActiveStaffSession] = {}
        self._sessions_by_org: dict[str, str] = {}
        self._lock = RLock()

    def _purge_expired(self, now: datetime) -> None:
        expired = [
            session_id
            for session_id, session in self._sessions.items()
            if now - session.last_activity > SESSION_IDLE_TIMEOUT
        ]
        for session_id in expired:
            session = self._sessions.pop(session_id, None)
            if session and session.organization_id:
                self._sessions_by_org.pop(session.organization_id, None)

    def start(self, principal: StaffPrincipal, session_id: str | None = None) -> ActiveStaffSession:
        now = datetime.now(UTC)
        with self._lock:
            self._purge_expired(now)
            if session_id:
                session = self._sessions.get(session_id)
                if session is not None and (
                    session.organization_id == principal.organization_id
                    if session.organization_id
                    else session.owner_subject == principal.subject
                ):
                    session.last_activity = now
                    return session
            if principal.organization_id:
                organization_session_id = self._sessions_by_org.get(principal.organization_id)
                organization_session = self._sessions.get(organization_session_id or "")
                if organization_session is not None:
                    organization_session.last_activity = now
                    return organization_session
            if len(self._sessions) >= MAX_ACTIVE_STAFF_SESSIONS:
                raise RuntimeError("The active staff session limit has been reached.")
            session = ActiveStaffSession(
                session_id=uuid4().hex,
                owner_subject=principal.subject,
                organization_id=principal.organization_id,
                created_at=now,
                last_activity=now,
            )
            self._sessions[session.session_id] = session
            if session.organization_id:
                self._sessions_by_org[session.organization_id] = session.session_id
            return session

    def purge_expired(self) -> int:
        with self._lock:
            before = len(self._sessions)
            self._purge_expired(datetime.now(UTC))
            return before - len(self._sessions)

    def get(self, session_id: str | None, principal: StaffPrincipal) -> ActiveStaffSession:
        if not session_id or not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise KeyError("An active staff session is required.")
        now = datetime.now(UTC)
        with self._lock:
            self._purge_expired(now)
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError("The staff session has ended or expired.")
            self._authorize(session, principal)
            session.last_activity = now
            return session

    def clear(self, session_id: str | None, principal: StaffPrincipal) -> None:
        session = self.get(session_id, principal)
        with self._lock:
            self._sessions.pop(session.session_id, None)
            if session.organization_id:
                self._sessions_by_org.pop(session.organization_id, None)

    @staticmethod
    def _authorize(session: ActiveStaffSession, principal: StaffPrincipal) -> None:
        if session.organization_id:
            allowed = principal.organization_id == session.organization_id
        else:
            allowed = principal.subject == session.owner_subject
        if not allowed:
            raise PermissionError("This staff session belongs to a different user or organization.")



def add_document(
    session: ActiveStaffSession,
    uploaded_by_subject: str,
    document_type: str,
    extracted_text: str,
    pay_candidate: PayCandidate,
    extraction_method: str,
    document_types: list[str] | None = None,
    verification_context: DocumentVerificationContext | None = None,
    evidence_scope: EvidenceScope | None = None,
) -> DocumentReviewRecord:
    with session.lock:
        if len(session.documents) >= MAX_SESSION_DOCUMENTS:
            raise ValueError(
                f"This session reached its limit of {MAX_SESSION_DOCUMENTS} documents. "
                "End it before starting another."
            )
        record = DocumentReviewRecord(
            document_id=uuid4().hex,
            uploaded_by_subject=uploaded_by_subject,
            evidence_scope=evidence_scope,
            document_type=document_type,
            document_types=document_types or [document_type],
            extraction_method=extraction_method,
            extracted_text=extracted_text,
            extraction_quality=assess_extraction_quality(
                extracted_text
            ).model_dump(),
            pay_candidate=pay_candidate,
            candidate_fields=(
                {"gross_pay_cents": pay_candidate.gross_pay_cents}
                if pay_candidate.gross_pay_cents is not None else {}
            ),
            verification_context=verification_context,
            state="needs_worker_confirmation",
            uploaded_at=datetime.now(UTC),
        )
        session.documents[record.document_id] = record
        refresh_document_conflicts(session)
        return record


def create_intake(
    session: ActiveStaffSession,
    subject: str,
) -> StaffIntakeSummary:
    with session.lock:
        if len(session.intakes) >= MAX_SESSION_INTAKES:
            raise ValueError(
                f"This session reached its limit of {MAX_SESSION_INTAKES} intake groups."
            )
        intake_id = uuid4().hex
        intake = ActiveStaffIntake(
            intake_id=intake_id,
            label=f"Intake {len(session.intakes) + 1}",
            created_by_subject=subject,
            created_at=datetime.now(UTC),
        )
        session.intakes[intake_id] = intake
        return StaffIntakeSummary(
            intake_id=intake.intake_id,
            label=intake.label,
            created_at=intake.created_at,
        )


def visible_intakes(
    session: ActiveStaffSession,
    principal: StaffPrincipal,
) -> list[StaffIntakeSummary]:
    with session.lock:
        intakes = list(session.intakes.values())
    if principal.role == "caseworker":
        intakes = [
            intake for intake in intakes
            if intake.created_by_subject == principal.subject
        ]
    elif principal.role not in {"owner", "supervisor"}:
        return []
    return [
        StaffIntakeSummary(
            intake_id=intake.intake_id,
            label=intake.label,
            created_at=intake.created_at,
        )
        for intake in sorted(intakes, key=lambda item: item.created_at)
    ]


def require_intake_owner(
    session: ActiveStaffSession,
    intake_id: str,
    principal: StaffPrincipal,
) -> None:
    with session.lock:
        intake = session.intakes.get(intake_id)
    if intake is None:
        raise KeyError("The intake group was not found in this active session.")
    if principal.role not in {"owner", "supervisor"} and (
        principal.role != "caseworker"
        or intake.created_by_subject != principal.subject
    ):
        raise PermissionError("This intake group belongs to another staff member.")


def refresh_document_conflicts(session: ActiveStaffSession) -> None:
    """Rebuild exact-scope candidate mismatches from transient session documents."""
    with session.lock:
        candidates = [
            EvidenceCandidate.model_validate({
                "document_id": record.document_id,
                "document_type": record.document_type,
                "evidence_scope": record.evidence_scope,
                "candidate_fields": {
                    key: value for key, value in record.candidate_fields.items()
                    if key != "pay_frequency"
                },
                "pay_frequency": record.pay_candidate.pay_frequency,
            })
            for record in session.documents.values()
            if record.evidence_scope is not None
        ]
        comparison = compare_document_candidates(candidates, staff=True)
        conflicts_by_document: dict[str, list[DocumentFactConflict]] = {
            document_id: [] for document_id in session.documents
        }
        for conflict in comparison.conflicts:
            for source in conflict.sources:
                conflicts_by_document[source.document_id].append(conflict)

        for document_id, record in session.documents.items():
            record.conflicts = conflicts_by_document[document_id]
            related = [
                item.model_dump(mode="json") for item in candidates
                if record.evidence_scope is not None
                and item.evidence_scope == record.evidence_scope
            ]
            revision = hashlib.sha256(
                json.dumps(related, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            changed = record.evidence_revision != revision
            record.evidence_revision = revision
            if changed:
                record.conflict_reviewed_revision = None
                record.conflict_review_reason = None
                if record.review_decision == "accepted":
                    record.review_decision = None
                    record.reviewer_subject = None
                    record.corrective_action = None
                    record.state = "needs_worker_confirmation"
            record.conflict_status = (
                (
                    "CONFLICT_REVIEWED_BY_STAFF"
                    if record.conflict_reviewed_revision == revision
                    else "CONFLICT_REQUIRES_STAFF_REVIEW"
                )
                if record.conflicts
                else "NO_CONFLICT"
            )
            if changed or (
                record.conflicts and record.conflict_reviewed_revision != revision
            ):
                record.worker_confirmed_by = None
                record.confirmed_pay = None
                record.pay_conversion = None
                record.evaluation = None
                if not record.sampled_for_review and record.review_decision is None:
                    record.state = "needs_worker_confirmation"


def visible_documents(
    session: ActiveStaffSession,
    principal: StaffPrincipal,
) -> list[DocumentReviewRecord]:
    with session.lock:
        refresh_document_conflicts(session)
        records = [item.model_copy(deep=True) for item in session.documents.values()]
    if principal.role == "reviewer":
        visible = [
            item
            for item in records
            if item.sampled_for_review
            and (item.assigned_reviewer is None or item.assigned_reviewer == principal.subject)
        ]
    elif principal.role == "caseworker":
        visible = [item for item in records if item.uploaded_by_subject == principal.subject]
    elif principal.role in {"owner", "supervisor"}:
        visible = records
    else:
        raise PermissionError("This role cannot view staff documents.")
    visible_ids = {record.document_id for record in visible}
    for record in visible:
        for conflict in record.conflicts:
            original_count = len(conflict.sources)
            conflict.sources = [
                source for source in conflict.sources if source.document_id in visible_ids
            ]
            conflict.restricted_source_count = original_count - len(conflict.sources)
    return visible


def require_document_owner(
    record: DocumentReviewRecord,
    principal: StaffPrincipal,
) -> None:
    if principal.role not in {"owner", "supervisor"} and (
        principal.role != "caseworker" or record.uploaded_by_subject != principal.subject
    ):
        raise PermissionError(
            "Only the uploading caseworker, a supervisor, or the Owner may change this document."
        )


def get_document(session: ActiveStaffSession, document_id: str) -> DocumentReviewRecord:
    with session.lock:
        record = session.documents.get(document_id)
        if record is None:
            raise KeyError("Document was not found in this active session.")
        return record


__all__ = [
    "MAX_SESSION_DOCUMENTS",
    "SESSION_IDLE_TIMEOUT_MINUTES",
    "ActiveStaffSession",
    "CorrectiveActionRecord",
    "DocumentReviewRecord",
    "EphemeralStaffSessions",
    "StaffIntakeSummary",
    "add_document",
    "create_intake",
    "get_document",
    "refresh_document_conflicts",
    "require_document_owner",
    "require_intake_owner",
    "visible_documents",
    "visible_intakes",
]
