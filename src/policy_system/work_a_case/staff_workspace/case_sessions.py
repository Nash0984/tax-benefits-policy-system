"""The staff case workspace: one shared, PostgreSQL-backed workspace per verified organization.

Documents, intake groups, and corrective actions are persisted in PostgreSQL
(staff_workspace_sessions) so workflows survive restarts and horizontal scaling with no
in-process case storage and no separate workspace cookie.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from policy_system.check_documents.document_evidence_conflicts import (
    DocumentFactConflict,
    DocumentVerificationContext,
    EvidenceCandidate,
    EvidenceScope,
    compare_document_candidates,
)
from policy_system.check_documents.local_document_reading import (
    PayCandidate,
    assess_extraction_quality,
)
from policy_system.work_a_case.staff_access import StaffPrincipal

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


def workspace_key_for_principal(principal: StaffPrincipal) -> str:
    if principal.organization_id:
        return f"org:{principal.organization_id}"
    return f"user:{principal.subject}"


def serialize_workspace_state(session: ActiveStaffSession) -> dict[str, Any]:
    return {
        "intakes": {
            intake_id: {
                "intake_id": item.intake_id,
                "label": item.label,
                "created_by_subject": item.created_by_subject,
                "created_at": item.created_at.isoformat(),
            }
            for intake_id, item in session.intakes.items()
        },
        "documents": {
            doc_id: record.model_dump(mode="json")
            for doc_id, record in session.documents.items()
        },
        "corrective_actions": [
            action.model_dump(mode="json")
            for action in session.corrective_actions
        ],
    }


def deserialize_workspace_state(
    *,
    session_id: str,
    owner_subject: str,
    organization_id: str | None,
    created_at: datetime,
    last_activity: datetime,
    raw_state: dict[str, Any],
) -> ActiveStaffSession:
    intakes: dict[str, ActiveStaffIntake] = {}
    for intake_id, item in (raw_state.get("intakes") or {}).items():
        if not isinstance(item, dict):
            continue
        intakes[str(intake_id)] = ActiveStaffIntake(
            intake_id=str(item["intake_id"]),
            label=str(item["label"]),
            created_by_subject=str(item["created_by_subject"]),
            created_at=datetime.fromisoformat(str(item["created_at"])),
        )
    documents = {
        str(doc_id): DocumentReviewRecord.model_validate(item)
        for doc_id, item in (raw_state.get("documents") or {}).items()
        if isinstance(item, dict)
    }
    actions = [
        CorrectiveActionRecord.model_validate(item)
        for item in (raw_state.get("corrective_actions") or [])
        if isinstance(item, dict)
    ]
    return ActiveStaffSession(
        session_id=session_id,
        owner_subject=owner_subject,
        organization_id=organization_id,
        created_at=created_at,
        last_activity=last_activity,
        documents=documents,
        intakes=intakes,
        corrective_actions=actions,
    )


def _set_row_context(cur: Any, principal: StaffPrincipal) -> None:
    """Names the signed-in organization and user for the table's row rules, for this
    transaction only."""
    for name, value in (
        ("app.agency_id", principal.organization_id or ""),
        ("app.principal_sub", principal.subject),
        ("app.role_code", principal.role),
    ):
        cur.execute("SELECT set_config(%s, %s, true);", (name, value))


class StaffWorkspaceStore:
    """PostgreSQL-backed staff case workspace store (with seed-repo adapter for unit tests)."""

    @staticmethod
    def _is_postgres(repo: Any) -> bool:
        return callable(getattr(repo, "_checkout", None))

    @staticmethod
    def _seed_bucket(repo: Any) -> tuple[dict[str, ActiveStaffSession], RLock]:
        store = getattr(repo, "_staff_workspace_sessions", None)
        lock = getattr(repo, "_staff_workspace_lock", None)
        if store is None or lock is None:
            store = {}
            lock = RLock()
            repo._staff_workspace_sessions = store
            repo._staff_workspace_lock = lock
        return store, lock

    @staticmethod
    def _authorize(session: ActiveStaffSession, principal: StaffPrincipal) -> None:
        if session.organization_id:
            allowed = principal.organization_id == session.organization_id
        else:
            allowed = principal.subject == session.owner_subject
        if not allowed:
            raise PermissionError("This staff session belongs to a different user or organization.")

    def start(self, repo: Any, principal: StaffPrincipal) -> ActiveStaffSession:
        now = datetime.now(UTC)
        key = workspace_key_for_principal(principal)
        cutoff = now - SESSION_IDLE_TIMEOUT

        if self._is_postgres(repo):
            with repo._checkout() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        _set_row_context(cur, principal)
                        # Row rules keep each session to its own organization or user, so
                        # removing every idle session and counting them all goes through two
                        # database functions that do only that (migration 048).
                        cur.execute("SELECT delete_idle_staff_workspace_sessions(%s);", (cutoff,))
                        cur.execute(
                            """
                            SELECT session_id, owner_subject, organization_id,
                                   created_at, last_activity, workspace_state
                            FROM staff_workspace_sessions
                            WHERE workspace_key = %s
                            FOR UPDATE;
                            """,
                            (key,),
                        )
                        row = cur.fetchone()
                        if row is not None:
                            raw_state = row[5] if isinstance(row[5], dict) else json.loads(row[5])
                            session = deserialize_workspace_state(
                                session_id=str(row[0]),
                                owner_subject=str(row[1]),
                                organization_id=str(row[2]) if row[2] is not None else None,
                                created_at=row[3],
                                last_activity=now,
                                raw_state=raw_state,
                            )
                            self._authorize(session, principal)
                            cur.execute(
                                """
                                UPDATE staff_workspace_sessions
                                SET last_activity = %s
                                WHERE workspace_key = %s;
                                """,
                                (now, key),
                            )
                            return session

                        cur.execute("SELECT count_staff_workspace_sessions();")
                        active_count = int(cur.fetchone()[0])
                        if active_count >= MAX_ACTIVE_STAFF_SESSIONS:
                            raise RuntimeError("The active staff session limit has been reached.")

                        session = ActiveStaffSession(
                            session_id=uuid4().hex,
                            owner_subject=principal.subject,
                            organization_id=principal.organization_id,
                            created_at=now,
                            last_activity=now,
                        )
                        cur.execute(
                            """
                            INSERT INTO staff_workspace_sessions (
                                workspace_key, session_id, organization_id, owner_subject,
                                created_at, last_activity, workspace_state
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb);
                            """,
                            (
                                key,
                                session.session_id,
                                session.organization_id,
                                session.owner_subject,
                                session.created_at,
                                session.last_activity,
                                json.dumps(serialize_workspace_state(session)),
                            ),
                        )
                        return session

        store, lock = self._seed_bucket(repo)
        with lock:
            expired = [k for k, s in store.items() if now - s.last_activity > SESSION_IDLE_TIMEOUT]
            for k in expired:
                store.pop(k, None)
            existing = store.get(key)
            if existing is not None:
                self._authorize(existing, principal)
                existing.last_activity = now
                return existing
            if len(store) >= MAX_ACTIVE_STAFF_SESSIONS:
                raise RuntimeError("The active staff session limit has been reached.")
            session = ActiveStaffSession(
                session_id=uuid4().hex,
                owner_subject=principal.subject,
                organization_id=principal.organization_id,
                created_at=now,
                last_activity=now,
            )
            store[key] = session
            return session

    @contextlib.contextmanager
    def open(
        self,
        repo: Any,
        principal: StaffPrincipal,
        *,
        write: bool = False,
    ) -> Iterator[ActiveStaffSession]:
        now = datetime.now(UTC)
        key = workspace_key_for_principal(principal)
        cutoff = now - SESSION_IDLE_TIMEOUT

        if self._is_postgres(repo):
            with repo._checkout() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        _set_row_context(cur, principal)
                        cur.execute(
                            """
                            DELETE FROM staff_workspace_sessions
                            WHERE workspace_key = %s AND last_activity < %s;
                            """,
                            (key, cutoff),
                        )
                        lock_clause = "FOR UPDATE" if write else ""
                        cur.execute(
                            f"""
                            SELECT session_id, owner_subject, organization_id,
                                   created_at, last_activity, workspace_state
                            FROM staff_workspace_sessions
                            WHERE workspace_key = %s
                            {lock_clause};
                            """,
                            (key,),
                        )
                        row = cur.fetchone()
                        if row is None:
                            raise KeyError("An active staff session is required.")
                        raw_state = row[5] if isinstance(row[5], dict) else json.loads(row[5])
                        session = deserialize_workspace_state(
                            session_id=str(row[0]),
                            owner_subject=str(row[1]),
                            organization_id=str(row[2]) if row[2] is not None else None,
                            created_at=row[3],
                            last_activity=now,
                            raw_state=raw_state,
                        )
                        self._authorize(session, principal)
                        yield session
                        if write:
                            cur.execute(
                                """
                                UPDATE staff_workspace_sessions
                                SET last_activity = %s,
                                    workspace_state = %s::jsonb
                                WHERE workspace_key = %s;
                                """,
                                (now, json.dumps(serialize_workspace_state(session)), key),
                            )
                        else:
                            cur.execute(
                                """
                                UPDATE staff_workspace_sessions
                                SET last_activity = %s
                                WHERE workspace_key = %s;
                                """,
                                (now, key),
                            )
            return

        store, lock = self._seed_bucket(repo)
        with lock:
            expired = [k for k, s in store.items() if now - s.last_activity > SESSION_IDLE_TIMEOUT]
            for k in expired:
                store.pop(k, None)
            seed_session = store.get(key)
            if seed_session is None:
                raise KeyError("An active staff session is required.")
            self._authorize(seed_session, principal)
            seed_session.last_activity = now
            yield seed_session

    def clear(self, repo: Any, principal: StaffPrincipal) -> None:
        now = datetime.now(UTC)
        key = workspace_key_for_principal(principal)
        cutoff = now - SESSION_IDLE_TIMEOUT

        if self._is_postgres(repo):
            with repo._checkout() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        _set_row_context(cur, principal)
                        cur.execute(
                            """
                            DELETE FROM staff_workspace_sessions
                            WHERE workspace_key = %s AND last_activity < %s;
                            """,
                            (key, cutoff),
                        )
                        cur.execute(
                            """
                            DELETE FROM staff_workspace_sessions
                            WHERE workspace_key = %s
                            RETURNING session_id;
                            """,
                            (key,),
                        )
                        if cur.fetchone() is None:
                            raise KeyError("An active staff session is required.")
            return

        store, lock = self._seed_bucket(repo)
        with lock:
            expired = [k for k, s in store.items() if now - s.last_activity > SESSION_IDLE_TIMEOUT]
            for k in expired:
                store.pop(k, None)
            session = store.get(key)
            if session is None:
                raise KeyError("An active staff session is required.")
            self._authorize(session, principal)
            store.pop(key, None)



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
    "StaffIntakeSummary",
    "StaffWorkspaceStore",
    "add_document",
    "create_intake",
    "deserialize_workspace_state",
    "get_document",
    "refresh_document_conflicts",
    "require_document_owner",
    "require_intake_owner",
    "serialize_workspace_state",
    "visible_documents",
    "visible_intakes",
    "workspace_key_for_principal",
]
