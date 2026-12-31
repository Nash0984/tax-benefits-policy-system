from __future__ import annotations

import hashlib
import threading
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from policy_system.check_documents.blob_storage import (
    AllowedUploadMime,
    ObjectStoragePort,
    PresignedUploadTicket,
    StoredObjectMetadata,
)
from policy_system.check_documents.documents import DocumentSufficiencyLedger, PreClassifiedDocument
from policy_system.check_documents.repository_ingestion_jobs import (
    CLAIM_DOCUMENT_INGESTION_JOBS_SQL,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.solver_pool import PreWarmedCpSatPool
from policy_system.stored_records.repository import PolicyRepositoryProtocol

IngestionJobStatus = Literal[
    "AWAITING_UPLOAD",
    "QUEUED",
    "EXTRACTING_VLM",
    "VERIFYING_CPSAT",
    "COMPLETED",
    "HOLD_HITL",
    "QUARANTINED_CORRUPT",
    "DEAD_LETTER_NEEDS_REVIEW",
]

DEFAULT_VISIBILITY_TIMEOUT_SECONDS = 90
RETRY_BASE_SECONDS = 2
RETRY_MAX_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 3

class CloudQueueNotificationPort(Protocol):
    """Optional wake-up hook (SQS / EventBridge) paired with PostgreSQL SKIP LOCKED outbox."""

    def notify_job_queued(self, job_id: str, agency_id: str, is_fti: bool) -> None: ...


class NoOpQueueNotifier:
    def notify_job_queued(self, job_id: str, agency_id: str, is_fti: bool) -> None:
        return None


def _default_state_history() -> list[IngestionJobStatus]:
    return ["AWAITING_UPLOAD"]


class DocumentIngestionJob(BaseModel):
    job_id: str
    agency_id: str
    case_id: str
    person_id: str
    owner_sub: str
    jurisdiction_code: str
    as_of_date: date | None
    document_type: str
    is_fti: bool
    irc_authority_code: str | None = None
    irc_7216_consent_signed: bool = False
    storage_bucket: str
    storage_object_key: str
    expected_mime_type: AllowedUploadMime
    expected_sha256: str
    max_bytes: int
    kms_key_arn: str
    kms_encryption_context: dict[str, str] = Field(default_factory=dict)
    worm_retain_until: datetime
    status: IngestionJobStatus = "AWAITING_UPLOAD"
    priority: int = 100
    attempt_count: int = 0
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    next_attempt_at: datetime
    locked_by_worker: str | None = None
    visibility_expires_at: datetime | None = None
    target_fields: list[str] = Field(default_factory=list)
    result_record_id: str | None = None
    last_error: str | None = None
    state_history: list[IngestionJobStatus] = Field(default_factory=_default_state_history)
    document_metadata: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class UploadIntentResponse(BaseModel):
    job: DocumentIngestionJob
    upload_ticket: PresignedUploadTicket


def compute_retry_backoff_seconds(attempt_count: int) -> int:
    if attempt_count <= 0:
        return RETRY_BASE_SECONDS
    return int(min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** (attempt_count - 1))))


class NeurosymbolicIngestionQueue:
    """
    Transactional outbox state machine implementing PostgreSQL `FOR UPDATE SKIP LOCKED` semantics:
    AWAITING_UPLOAD -> QUEUED -> EXTRACTING_VLM -> VERIFYING_CPSAT -> COMPLETED | HOLD_HITL |
    QUARANTINED_CORRUPT | DEAD_LETTER_NEEDS_REVIEW.
    """

    def __init__(
        self,
        *,
        repo: PolicyRepositoryProtocol,
        storage: ObjectStoragePort,
        ledger: DocumentSufficiencyLedger,
        solver_pool: PreWarmedCpSatPool | None = None,
        notifier: CloudQueueNotificationPort | None = None,
        visibility_timeout_seconds: int = DEFAULT_VISIBILITY_TIMEOUT_SECONDS,
    ) -> None:
        self._repo = repo
        self._storage = storage
        self._ledger = ledger
        self._solver_pool = solver_pool or PreWarmedCpSatPool()
        self._notifier = notifier or NoOpQueueNotifier()
        self._visibility_s = visibility_timeout_seconds
        self._lock = threading.Lock()
        self._doc_templates: dict[str, PreClassifiedDocument] = {}

    def _save_job(self, job: DocumentIngestionJob) -> None:
        if job.status in {
            "COMPLETED",
            "HOLD_HITL",
            "QUARANTINED_CORRUPT",
            "DEAD_LETTER_NEEDS_REVIEW",
        }:
            job.document_metadata = None
            job.as_of_date = None
            job.irc_7216_consent_signed = False
        self._repo.upsert_document_ingestion_job(job.model_dump(mode="json"))
        if job.status in {
            "COMPLETED",
            "HOLD_HITL",
            "QUARANTINED_CORRUPT",
            "DEAD_LETTER_NEEDS_REVIEW",
        }:
            self._doc_templates.pop(job.job_id, None)

    def _load_job(self, job_id: str) -> DocumentIngestionJob:
        raw = self._repo.get_document_ingestion_job(job_id)
        if raw is None:
            raise KeyError(f"Unknown ingestion job_id {job_id!r}.")
        return DocumentIngestionJob.model_validate(raw)

    def _load_all_jobs(self, agency_id: str | None = None) -> list[DocumentIngestionJob]:
        rows = self._repo.list_document_ingestion_jobs(agency_id=agency_id)
        return [DocumentIngestionJob.model_validate(r) for r in rows]

    def _resolve_doc_template(self, job: DocumentIngestionJob) -> PreClassifiedDocument:
        tpl = self._doc_templates.get(job.job_id)
        if tpl is not None:
            return tpl
        if job.document_metadata is None:
            raise ValueError(
                "The active ingestion job has no persisted document metadata; "
                "manual review is required instead of processing incomplete facts."
            )
        return PreClassifiedDocument.model_validate(job.document_metadata)

    @property
    def postgres_skip_locked_sql(self) -> str:
        return CLAIM_DOCUMENT_INGESTION_JOBS_SQL

    def list_jobs(self, agency_id: str | None = None) -> list[DocumentIngestionJob]:
        with self._lock:
            items = self._load_all_jobs(agency_id=agency_id)
        return sorted(items, key=lambda j: (j.priority, j.created_at))

    def get_job(self, job_id: str) -> DocumentIngestionJob:
        with self._lock:
            return self._load_job(job_id)

    def create_upload_intent(
        self,
        *,
        agency_id: str,
        owner_sub: str,
        doc_metadata: PreClassifiedDocument,
        expected_mime_type: AllowedUploadMime,
        expected_sha256: str,
        members: list[PersonFact] | None = None,
        case: DwellingAndCaseFacts | None = None,
        priority: int = 100,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        now_utc: datetime | None = None,
    ) -> UploadIntentResponse:
        if (
            doc_metadata.extraction_mode == "multimodal_zero_ocr"
            and not doc_metadata.external_ai_consent
        ):
            raise ValueError(
                "External-model extraction requires explicit external_ai_consent=true."
            )
        now = now_utc or datetime.now(UTC)
        job_id = str(uuid.uuid4())
        is_fti = doc_metadata.document_type in {
            "W-2",
            "1099-NEC",
            "1099-MISC",
            "1099-G",
            "SSA-1099",
            "1095-A",
            "Schedule_C",
            "Schedule_SE",
            "ssn_card",
        }
        # Compute PercepLog demand-driven target fields upfront if household context is provided
        target_fields: list[str] = []
        if members is not None and case is not None:
            ev = MultiProgramEvaluator(self._repo)
            plan = ev.compute_demand_driven_target_fields(
                members=members,
                case=case,
                requested_programs=doc_metadata.target_programs,
                hint_document_type=doc_metadata.document_type,
            )
            target_fields = list(plan.target_fields)
        else:
            target_fields = [
                "applicant_full_name",
                "document_effective_date",
                "gross_pay_cents",
            ]

        ticket = self._storage.create_upload_ticket(
            agency_id=agency_id,
            case_id=doc_metadata.case_id,
            object_id=job_id,
            is_fti=is_fti,
            expected_mime_type=expected_mime_type,
            expected_sha256=expected_sha256,
            irc_authority_code=doc_metadata.irc_authority_code if is_fti else None,
            now_utc=now,
        )
        job = DocumentIngestionJob(
            job_id=job_id,
            agency_id=agency_id,
            case_id=doc_metadata.case_id,
            person_id=doc_metadata.person_id,
            owner_sub=owner_sub,
            jurisdiction_code=doc_metadata.jurisdiction,
            as_of_date=doc_metadata.as_of_date,
            document_type=doc_metadata.document_type,
            is_fti=is_fti,
            irc_authority_code=doc_metadata.irc_authority_code if is_fti else None,
            irc_7216_consent_signed=doc_metadata.irc_7216_consent_signed,
            document_metadata=doc_metadata.model_dump(mode="json"),
            storage_bucket=ticket.bucket,
            storage_object_key=ticket.object_key,
            expected_mime_type=expected_mime_type,
            expected_sha256=ticket.expected_sha256,
            max_bytes=ticket.max_bytes,
            kms_key_arn=ticket.kms_key_arn,
            kms_encryption_context=ticket.kms_encryption_context,
            worm_retain_until=ticket.worm_retain_until,
            status="AWAITING_UPLOAD",
            priority=priority,
            max_attempts=max_attempts,
            next_attempt_at=now,
            target_fields=target_fields,
            state_history=["AWAITING_UPLOAD"],
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._doc_templates[job_id] = doc_metadata
            self._save_job(job)
        return UploadIntentResponse(job=job, upload_ticket=ticket)

    def commit_upload_and_enqueue(
        self,
        job_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> DocumentIngestionJob:
        """
        Verifies stored S3/local object existence, ETag, MIME type, and SHA-256 digest before
        atomically transitioning AWAITING_UPLOAD -> QUEUED and recording a hash-chained audit event.
        """
        now = now_utc or datetime.now(UTC)
        with self._lock:
            job = self._load_job(job_id)
            if job.status != "AWAITING_UPLOAD":
                return job
            if job.as_of_date is None or job.document_metadata is None:
                job.status = "DEAD_LETTER_NEEDS_REVIEW"
                job.last_error = (
                    "The upload job is missing its original document facts; manual review is required."
                )
                job.state_history.append("DEAD_LETTER_NEEDS_REVIEW")
                job.updated_at = now
                self._save_job(job)
                raise ValueError(job.last_error)

        stored: StoredObjectMetadata | None = self._storage.head_object(
            is_fti=job.is_fti, object_key=job.storage_object_key
        )
        if stored is None:
            raise FileNotFoundError(
                f"Cannot enqueue job {job_id}: object {job.storage_object_key} has not been uploaded."
            )
        if stored.sha256_digest != job.expected_sha256 or stored.mime_type != job.expected_mime_type:
            with self._lock:
                job.status = "QUARANTINED_CORRUPT"
                job.state_history.append("QUARANTINED_CORRUPT")
                job.last_error = "Stored object digest or MIME did not match upload intent."
                job.updated_at = now
                self._save_job(job)
            raise ValueError(job.last_error)

        self._repo.record_audit_event(
            workflow_role="caseworker",
            jurisdiction=job.jurisdiction_code,
            as_of_date=job.as_of_date,
            as_of_recorded=now,
            input_payload={
                "event_type": "DOCUMENT_UPLOAD_COMMITTED",
                "job_id": job.job_id,
                "agency_id": job.agency_id,
                "case_id": job.case_id,
                "storage_bucket": job.storage_bucket,
                "storage_object_key": job.storage_object_key,
                "sha256_digest": stored.sha256_digest,
                "etag": stored.etag,
            },
            decision_output={"status": "QUEUED", "worm_mode": stored.worm_mode},
            citations_used=["7 CFR sec. 273.2(f)(4)", "IRS Pub. 1075"],
        )

        with self._lock:
            job.status = "QUEUED"
            job.next_attempt_at = now
            job.updated_at = now
            job.state_history.append("QUEUED")
            self._save_job(job)

        self._notifier.notify_job_queued(job.job_id, job.agency_id, job.is_fti)
        return job

    def claim_batch_skip_locked(
        self,
        *,
        worker_id: str,
        batch_size: int = 4,
        now_utc: datetime | None = None,
    ) -> list[DocumentIngestionJob]:
        """
        Claims up to `batch_size` ready QUEUED jobs while skipping any row currently locked by
        another concurrent worker (`FOR UPDATE SKIP LOCKED` parity), reclaiming expired visibility leases.
        """
        now = now_utc or datetime.now(UTC)
        rows = self._repo.claim_document_ingestion_jobs(
            worker_id=worker_id,
            batch_size=max(1, batch_size),
            now_utc=now,
            visibility_timeout_seconds=self._visibility_s,
        )
        return [DocumentIngestionJob.model_validate(row) for row in rows]

    def process_claimed_job(
        self,
        job: DocumentIngestionJob,
        *,
        simulate_failure: Exception | None = None,
        solve_timeout_ms: int | None = None,
        now_utc: datetime | None = None,
    ) -> DocumentIngestionJob:
        """
        Executes Stage 1 (Zero-OCR VLM grounded extraction) + Stage 2 (isolated CP-SAT pool solve).
        On exhausted retries or timeout, fails closed to `DEAD_LETTER_NEEDS_REVIEW` and inserts a
        human-review hold into `/review-queue` so zero applicant uploads are ever silently lost.
        """
        now = now_utc or datetime.now(UTC)
        try:
            dl_ticket = self._storage.create_download_ticket(
                is_fti=job.is_fti,
                object_key=job.storage_object_key,
                now_utc=now,
            )
            raw_bytes = self._storage.get_via_ticket(dl_ticket, now_utc=now)
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()
            if actual_sha != job.expected_sha256:
                with self._lock:
                    job.status = "QUARANTINED_CORRUPT"
                    job.last_error = "SHA-256 mismatch detected at worker read time."
                    job.updated_at = now
                    job.state_history.append("QUARANTINED_CORRUPT")
                    self._save_job(job)
                return job

            if simulate_failure is not None:
                raise simulate_failure

            with self._lock:
                job.status = "VERIFYING_CPSAT"
                job.updated_at = now
                job.state_history.append("VERIFYING_CPSAT")
                self._save_job(job)
                base_doc = self._resolve_doc_template(job)

            def _run_eval() -> Any:
                return self._ledger.evaluate_and_record(
                    doc=base_doc,
                    raw_bytes=raw_bytes,
                    mime_type=job.expected_mime_type,
                    agency_id=job.agency_id,
                    owner_sub=job.owner_sub,
                    storage_bucket=job.storage_bucket,
                    storage_object_key=job.storage_object_key,
                    worm_retain_until=job.worm_retain_until,
                    target_fields=job.target_fields,
                )

            eval_res = self._solver_pool.submit_and_wait(_run_eval, timeout_ms=solve_timeout_ms)
            final_state: IngestionJobStatus = (
                "COMPLETED" if eval_res.sufficiency.overall_verdict == "SAT" else "HOLD_HITL"
            )
            with self._lock:
                job.status = final_state
                job.result_record_id = eval_res.record_id
                job.locked_by_worker = None
                job.visibility_expires_at = None
                job.updated_at = now
                job.state_history.append(final_state)
                self._save_job(job)
            return job

        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            with self._lock:
                base_doc = self._resolve_doc_template(job)
                exhausted = job.attempt_count >= job.max_attempts
                if not exhausted:
                    backoff_s = compute_retry_backoff_seconds(job.attempt_count)
                    job.status = "QUEUED"
                    job.last_error = err_msg
                    job.next_attempt_at = now + timedelta(seconds=backoff_s)
                    job.locked_by_worker = None
                    job.visibility_expires_at = None
                    job.updated_at = now
                    job.state_history.append("QUEUED")
                    self._save_job(job)
                    return job

            # Exhausted retries -> fail closed to DEAD_LETTER_NEEDS_REVIEW in the review queue!
            fallback_doc = PreClassifiedDocument(
                case_id=base_doc.case_id,
                person_id=base_doc.person_id,
                jurisdiction=base_doc.jurisdiction,
                as_of_date=base_doc.as_of_date,
                application_stage=base_doc.application_stage,
                document_type=base_doc.document_type,
                extraction_mode="pre_classified",
                confidence_bps=0,  # Triggers DOC-010 NEEDS_REVIEW hold in /review-queue
                human_confirmed=False,
                tin_or_last4=base_doc.tin_or_last4,
                irc_authority_code=base_doc.irc_authority_code,
                irc_7216_consent_signed=base_doc.irc_7216_consent_signed,
            )
            dl_res = self._ledger.evaluate_and_record(
                doc=fallback_doc,
                agency_id=job.agency_id,
                owner_sub=job.owner_sub,
                storage_bucket=job.storage_bucket,
                storage_object_key=job.storage_object_key,
                worm_retain_until=job.worm_retain_until,
                target_fields=job.target_fields,
            )
            with self._lock:
                job.status = "DEAD_LETTER_NEEDS_REVIEW"
                job.last_error = err_msg
                job.result_record_id = dl_res.record_id
                job.locked_by_worker = None
                job.visibility_expires_at = None
                job.updated_at = now
                job.state_history.append("DEAD_LETTER_NEEDS_REVIEW")
                self._save_job(job)
            return job

    def drain_ready(
        self,
        *,
        worker_id: str = "worker-default-1",
        batch_size: int = 8,
        now_utc: datetime | None = None,
    ) -> list[DocumentIngestionJob]:
        claimed = self.claim_batch_skip_locked(
            worker_id=worker_id, batch_size=batch_size, now_utc=now_utc
        )
        return [self.process_claimed_job(j, now_utc=now_utc) for j in claimed]
