from __future__ import annotations

import json
from datetime import date
from typing import Any

from policy_system.stored_records.repository_models import AgencySubmissionRecord


class SeedIntakeOpsMixin:
    """In-memory intake session, document, FTI, QC, and agency submission helpers for SeedSqlMemoryRepository."""

    intake_sessions: dict[str, dict[str, Any]]
    document_submissions: dict[str, dict[str, Any]]
    fti_extractions: dict[str, dict[str, Any]]
    qc_reviews: dict[str, dict[str, Any]]
    agency_submissions: dict[str, dict[str, Any]]

    def upsert_intake_session(
        self,
        *,
        session_id: str,
        agency_id: str,
        jurisdiction_code: str,
        as_of_date: date,
        turn_count: int,
        session_payload: dict[str, Any],
        owner_sub: str = "anonymous_applicant",
    ) -> None:
        existing = self.intake_sessions.get(session_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError(
                "Cross-agency intake_session mutation denied by agency_id RLS policy."
            )
        self.intake_sessions[session_id] = {
            "session_id": session_id,
            "agency_id": agency_id,
            "owner_sub": owner_sub,
            "jurisdiction_code": jurisdiction_code,
            "as_of_date": as_of_date.isoformat(),
            "turn_count": turn_count,
            "session_state_json": json.loads(json.dumps(session_payload, default=str)),
        }

    def get_intake_session(
        self,
        session_id: str,
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> dict[str, Any] | None:
        row = self.intake_sessions.get(session_id)
        if row is None:
            return None
        if agency_id is not None and row["agency_id"] != agency_id:
            return None
        payload: dict[str, Any] = dict(row["session_state_json"])
        return payload

    def upsert_document_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        existing = self.document_submissions.get(submission_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError("Cross-agency document_submissions mutation denied by agency_id RLS.")
        self.document_submissions[submission_id] = {
            "agency_id": agency_id,
            "owner_sub": owner_sub,
            "jurisdiction_code": jurisdiction_code,
            "record_payload": json.loads(json.dumps(record_payload, default=str)),
        }

    def list_document_submissions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.document_submissions.values()
            if agency_id is None or item["agency_id"] == agency_id
        ]

    def upsert_fti_extraction(
        self,
        *,
        fti_extraction_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        existing = self.fti_extractions.get(fti_extraction_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError("Cross-agency fti_tax_extractions mutation denied by agency_id RLS.")
        self.fti_extractions[fti_extraction_id] = {
            "agency_id": agency_id,
            "owner_sub": owner_sub,
            "jurisdiction_code": jurisdiction_code,
            "record_payload": json.loads(json.dumps(record_payload, default=str)),
        }

    def list_fti_extractions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.fti_extractions.values()
            if agency_id is None or item["agency_id"] == agency_id
        ]

    def upsert_qc_review(
        self,
        *,
        review_id: str,
        agency_id: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        existing = self.qc_reviews.get(review_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError("Cross-agency qc_case_reviews mutation denied by agency_id RLS.")
        self.qc_reviews[review_id] = {
            "agency_id": agency_id,
            "jurisdiction_code": jurisdiction_code,
            "record_payload": json.loads(json.dumps(record_payload, default=str)),
        }

    def list_qc_reviews(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.qc_reviews.values()
            if agency_id is None or item["agency_id"] == agency_id
        ]

    def upsert_agency_submission(self, record: AgencySubmissionRecord) -> None:
        existing = self.agency_submissions.get(record.submission_id)
        if existing is not None and existing["agency_id"] != record.agency_id:
            raise PermissionError("Cross-agency agency_submissions mutation denied by agency_id RLS.")
        self.agency_submissions[record.submission_id] = {
            **record.model_dump(exclude={"record_payload"}),
            "record_payload": json.loads(json.dumps(record.record_payload, default=str)),
        }

    def get_agency_submission(
        self,
        submission_id: str,
        *,
        agency_id: str | None = None,
    ) -> dict[str, Any] | None:
        item = self.agency_submissions.get(submission_id)
        if item is None:
            return None
        if agency_id is not None and item["agency_id"] != agency_id:
            return None
        return dict(item["record_payload"])

    def get_agency_submission_by_idempotency(
        self,
        agency_id: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        for item in self.agency_submissions.values():
            if item["agency_id"] == agency_id and item["idempotency_key"] == idempotency_key:
                return dict(item["record_payload"])
        return None

    def list_agency_submissions(
        self,
        *,
        agency_id: str | None = None,
        jurisdiction_code: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.agency_submissions.values()
            if (agency_id is None or item["agency_id"] == agency_id)
            and (jurisdiction_code is None or item["jurisdiction_code"] == jurisdiction_code)
        ]


__all__ = ["SeedIntakeOpsMixin"]
