from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from policy_system.check_documents.repository_intake_ops import RepositoryIntakeMixin

CLAIM_DOCUMENT_INGESTION_JOBS_SQL = """
WITH candidate AS (
    SELECT job_id
    FROM document_ingestion_jobs
    WHERE (
        (status = 'QUEUED' AND next_attempt_at <= %s::timestamptz)
        OR (
            status IN ('EXTRACTING_VLM', 'VERIFYING_CPSAT')
            AND visibility_expires_at <= %s::timestamptz
        )
    )
    ORDER BY priority ASC, created_at ASC
    LIMIT %s
    FOR UPDATE SKIP LOCKED
)
UPDATE document_ingestion_jobs AS job
SET status = 'EXTRACTING_VLM',
    attempt_count = job.attempt_count + 1,
    locked_by_worker = %s,
    visibility_expires_at = %s::timestamptz,
    state_history = job.state_history || '["EXTRACTING_VLM"]'::jsonb,
    updated_at = %s::timestamptz
FROM candidate
WHERE job.job_id = candidate.job_id
RETURNING job.*;
""".strip()


class RepositoryIngestionJobsMixin(RepositoryIntakeMixin):
    """PostgreSQL operations for durable document ingestion jobs."""

    def upsert_document_ingestion_job(self, job_payload: dict[str, Any]) -> None:
        sql = """
        INSERT INTO document_ingestion_jobs (
            job_id, agency_id, case_id, person_id, owner_sub, jurisdiction_code,
            document_type, is_fti, irc_authority_code, storage_bucket, storage_object_key,
            expected_mime_type, expected_sha256, max_bytes, kms_key_arn, kms_encryption_context,
            worm_retain_until, status, priority, attempt_count, max_attempts, next_attempt_at,
            locked_by_worker, visibility_expires_at, target_fields, result_record_id,
            last_error, as_of_date, irc_7216_consent_signed, state_history, document_metadata,
            created_at, updated_at
        ) VALUES (
            %s::uuid, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s::jsonb,
            %s::timestamptz, %s, %s, %s, %s, %s::timestamptz,
            %s, %s::timestamptz, %s::text[], %s,
            %s, %s::date, %s, %s::jsonb, %s::jsonb,
            %s::timestamptz, %s::timestamptz
        )
        ON CONFLICT (job_id) DO UPDATE SET
            status = EXCLUDED.status,
            priority = EXCLUDED.priority,
            attempt_count = EXCLUDED.attempt_count,
            max_attempts = EXCLUDED.max_attempts,
            next_attempt_at = EXCLUDED.next_attempt_at,
            locked_by_worker = EXCLUDED.locked_by_worker,
            visibility_expires_at = EXCLUDED.visibility_expires_at,
            target_fields = EXCLUDED.target_fields,
            result_record_id = EXCLUDED.result_record_id,
            last_error = EXCLUDED.last_error,
            as_of_date = EXCLUDED.as_of_date,
            irc_7216_consent_signed = EXCLUDED.irc_7216_consent_signed,
            state_history = EXCLUDED.state_history,
            document_metadata = EXCLUDED.document_metadata,
            updated_at = EXCLUDED.updated_at;
        """
        agency_id = str(job_payload["agency_id"])
        owner_sub = str(job_payload.get("owner_sub") or "ingestion_worker")
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor() as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub=owner_sub,
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(
                sql,
                (
                    str(job_payload["job_id"]),
                    agency_id,
                    str(job_payload["case_id"]),
                    str(job_payload["person_id"]),
                    owner_sub,
                    str(job_payload["jurisdiction_code"]),
                    str(job_payload["document_type"]),
                    bool(job_payload["is_fti"]),
                    job_payload.get("irc_authority_code"),
                    str(job_payload["storage_bucket"]),
                    str(job_payload["storage_object_key"]),
                    str(job_payload["expected_mime_type"]),
                    str(job_payload["expected_sha256"]),
                    int(job_payload["max_bytes"]),
                    str(job_payload["kms_key_arn"]),
                    json.dumps(job_payload.get("kms_encryption_context") or {}, sort_keys=True),
                    job_payload["worm_retain_until"],
                    str(job_payload["status"]),
                    int(job_payload.get("priority", 100)),
                    int(job_payload.get("attempt_count", 0)),
                    int(job_payload.get("max_attempts", 3)),
                    job_payload["next_attempt_at"],
                    job_payload.get("locked_by_worker"),
                    job_payload.get("visibility_expires_at"),
                    list(job_payload.get("target_fields") or []),
                    job_payload.get("result_record_id"),
                    job_payload.get("last_error"),
                    job_payload.get("as_of_date"),
                    bool(job_payload.get("irc_7216_consent_signed", False)),
                    json.dumps(job_payload.get("state_history") or []),
                    (
                        json.dumps(job_payload["document_metadata"], sort_keys=True)
                        if job_payload.get("document_metadata") is not None
                        else None
                    ),
                    job_payload["created_at"],
                    job_payload["updated_at"],
                ),
            )

    @staticmethod
    def _row_to_ingestion_job_dict(row: dict[str, Any]) -> dict[str, Any]:
        ctx = row.get("kms_encryption_context")
        raw_document_metadata = row.get("document_metadata")
        document_metadata = (
            json.loads(raw_document_metadata)
            if isinstance(raw_document_metadata, str)
            else dict(raw_document_metadata)
            if raw_document_metadata is not None
            else None
        )
        raw_state_history = row.get("state_history")
        state_history = (
            json.loads(raw_state_history)
            if isinstance(raw_state_history, str)
            else list(raw_state_history)
            if raw_state_history is not None
            else []
        )
        created_at = row["created_at"]
        return {
            "job_id": str(row["job_id"]),
            "agency_id": str(row["agency_id"]),
            "case_id": str(row["case_id"]),
            "person_id": str(row["person_id"]),
            "owner_sub": str(row["owner_sub"]),
            "jurisdiction_code": str(row["jurisdiction_code"]),
            "as_of_date": row.get("as_of_date"),
            "document_type": str(row["document_type"]),
            "is_fti": bool(row["is_fti"]),
            "irc_authority_code": row.get("irc_authority_code"),
            "irc_7216_consent_signed": bool(row.get("irc_7216_consent_signed", False)),
            "storage_bucket": str(row["storage_bucket"]),
            "storage_object_key": str(row["storage_object_key"]),
            "expected_mime_type": str(row["expected_mime_type"]),
            "expected_sha256": str(row["expected_sha256"]),
            "max_bytes": int(row["max_bytes"]),
            "kms_key_arn": str(row["kms_key_arn"]),
            "kms_encryption_context": json.loads(ctx) if isinstance(ctx, str) else dict(ctx or {}),
            "worm_retain_until": row["worm_retain_until"],
            "status": str(row["status"]),
            "priority": int(row["priority"]),
            "attempt_count": int(row["attempt_count"]),
            "max_attempts": int(row["max_attempts"]),
            "next_attempt_at": row["next_attempt_at"],
            "locked_by_worker": row.get("locked_by_worker"),
            "visibility_expires_at": row.get("visibility_expires_at"),
            "target_fields": list(row.get("target_fields") or []),
            "result_record_id": row.get("result_record_id"),
            "last_error": row.get("last_error"),
            "state_history": state_history,
            "document_metadata": document_metadata,
            "created_at": created_at,
            "updated_at": row["updated_at"],
        }

    def claim_document_ingestion_jobs(
        self,
        *,
        worker_id: str,
        batch_size: int,
        now_utc: datetime,
        visibility_timeout_seconds: int,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id="aps-policy-core",
                owner_sub="ingestion_worker",
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(
                CLAIM_DOCUMENT_INGESTION_JOBS_SQL,
                (
                    now_utc,
                    now_utc,
                    batch_size,
                    worker_id,
                    now_utc + timedelta(seconds=visibility_timeout_seconds),
                    now_utc,
                ),
            )
            return [self._row_to_ingestion_job_dict(row) for row in cur.fetchall()]

    def get_document_ingestion_job(self, job_id: str) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        sql = "SELECT * FROM document_ingestion_jobs WHERE job_id = %s::uuid;"
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id="aps-policy-core",
                owner_sub="platform_reader",
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(sql, (job_id,))
            row = cur.fetchone()
            if row is None:
                return None
            return self._row_to_ingestion_job_dict(row)

    def list_document_ingestion_jobs(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        sql = (
            "SELECT * FROM document_ingestion_jobs "
            "WHERE (%s::text IS NULL OR agency_id = %s) "
            "ORDER BY priority ASC, created_at ASC;"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id or "aps-policy-core",
                owner_sub="platform_reader",
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(sql, (agency_id, agency_id))
            return [self._row_to_ingestion_job_dict(row) for row in cur.fetchall()]
