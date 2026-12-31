from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from policy_system.check_documents.repository_intake_ops import RepositoryIntakeMixin
from policy_system.stored_records.repository_models import (
    GENESIS_AUDIT_HASH,
    AuditChainVerificationReport,
    WorkflowRole,
    segregate_fti_payload,
)


class RepositoryAuditMixin(RepositoryIntakeMixin):
    """Audit event persistence and hash-chain verification for PolicyRepository."""

    _fti_conn: Any
    _allow_single_db_dev: bool

    def record_audit_event(
        self,
        workflow_role: WorkflowRole,
        jurisdiction: str,
        as_of_date: date,
        as_of_recorded: datetime,
        input_payload: dict[str, Any],
        decision_output: dict[str, Any],
        citations_used: list[str],
    ) -> str:
        from psycopg.rows import dict_row

        from policy_system.settings import audit_logging_enabled_from_env

        if not audit_logging_enabled_from_env():
            return ""

        op_payload, fti_payload, has_fti = segregate_fti_payload(input_payload)
        if has_fti and self._fti_conn is None and not self._allow_single_db_dev:
            raise RuntimeError(
                "FTI_DATABASE_URL is required to persist Federal Tax Information audit payloads "
                "(ARCH-04), or pass --single-db-dev explicitly for non-production single-DB runs."
            )

        agency_val = str(
            input_payload.get("agency_id")
            or input_payload.get("partner_agency_id")
            or "pa_dhs"
        )
        sql = """
        INSERT INTO audit_events (
            agency_id,
            workflow_role,
            jurisdiction_code,
            as_of_date,
            as_of_recorded,
            contains_fti,
            operational_payload,
            fti_payload,
            decision_output,
            citations_used
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::text[])
        RETURNING event_id::text AS event_id;
        """
        use_fti = bool(has_fti and self._fti_conn is not None)
        with self._checkout(use_fti=use_fti) as conn, conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_val,
                    owner_sub="audit_writer",
                    role_code="platform_admin",
                    aal_level="AAL3",
                    irc_authority="6103_l_7,6103_l_21,7216_vita",
                )
                cur.execute(
                    sql,
                    (
                        agency_val,
                        workflow_role,
                        jurisdiction,
                        as_of_date,
                        as_of_recorded,
                        has_fti,
                        json.dumps(op_payload, sort_keys=True, default=str),
                        None
                        if fti_payload is None
                        else json.dumps(fti_payload, sort_keys=True, default=str),
                        json.dumps(decision_output, sort_keys=True, default=str),
                        citations_used,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                return str(row["event_id"])

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        from psycopg.rows import dict_row

        sql = """
        SELECT
            sequence_id,
            prev_event_sha256,
            event_sha256,
            contains_fti,
            encode(
                digest(
                    sequence_id::text || '|' ||
                    prev_event_sha256 || '|' ||
                    workflow_role || '|' ||
                    jurisdiction_code || '|' ||
                    as_of_date::text || '|' ||
                    contains_fti::text || '|' ||
                    operational_payload::text || '|' ||
                    coalesce(fti_payload::text, '') || '|' ||
                    decision_output::text,
                    'sha256'
                ),
                'hex'
            ) AS expected_sha256
        FROM audit_events
        ORDER BY sequence_id ASC;
        """
        checked = 0
        fti_count = 0
        fti_flags = [False] + ([True] if self._fti_conn is not None else [])
        for use_fti_flag in fti_flags:
            prev_expected = GENESIS_AUDIT_HASH
            with self._checkout(use_fti=use_fti_flag) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="pa_dhs",
                    owner_sub="audit_verifier",
                    role_code="platform_admin",
                    aal_level="AAL3",
                    irc_authority="6103_l_7,6103_l_21,7216_vita",
                )
                cur.execute(sql)
                for row in cur.fetchall():
                    checked += 1
                    if row["contains_fti"]:
                        fti_count += 1
                    seq_id = int(row["sequence_id"])
                    if row["prev_event_sha256"] != prev_expected or (
                        row["event_sha256"] != row["expected_sha256"]
                    ):
                        return AuditChainVerificationReport(
                            valid=False,
                            checked_events=checked,
                            fti_events_count=fti_count,
                            first_broken_sequence_id=seq_id,
                            detail=f"Hash chain broken at sequence_id={seq_id}.",
                        )
                    prev_expected = str(row["event_sha256"])

        return AuditChainVerificationReport(
            valid=True,
            checked_events=checked,
            fti_events_count=fti_count,
            detail=f"Verified {checked} hash-chained audit events ({fti_count} FTI-segregated).",
        )


__all__ = ["RepositoryAuditMixin"]
