from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from policy_system.stored_records.repository import AgencySubmissionRecord
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def submission(**overrides: object) -> AgencySubmissionRecord:
    fields: dict[str, object] = {
        "submission_id": "sub-1",
        "agency_id": "pa_dhs",
        "owner_sub": "worker-1",
        "case_id": "case-1",
        "jurisdiction_code": "pa",
        "portal_id": "portal-1",
        "adapter_protocol": "https_json",
        "idempotency_key": "key-1",
        "payload_sha256": "0" * 64,
        "signature_kid": "kid-1",
        "hmac_signature_sha256": None,
        "ed25519_sig_b64u": "sig",
        "target_endpoint_url": "https://agency.example.gov/submit",
        "status": "accepted",
        "http_status": 202,
        "agency_receipt_id": "receipt-1",
        "contains_fti": False,
        "attempt_count": 1,
        "last_error": None,
        "record_payload": {"receipt": "r-1", "when": date(2026, 12, 19)},
    }
    fields.update(overrides)
    return AgencySubmissionRecord(**fields)  # type: ignore[arg-type]


def test_submission_record_is_immutable_and_complete() -> None:
    record = submission()
    with pytest.raises(ValidationError):
        record.status = "failed"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        AgencySubmissionRecord(submission_id="only-one-field")  # type: ignore[call-arg]


def test_seed_repository_stores_and_replays_a_submission() -> None:
    repo = SeedSqlMemoryRepository()
    repo.upsert_agency_submission(submission())
    stored = repo.get_agency_submission("sub-1", agency_id="pa_dhs")
    assert stored == {"receipt": "r-1", "when": "2026-12-19"}
    assert repo.get_agency_submission_by_idempotency("pa_dhs", "key-1") == stored
    assert repo.get_agency_submission("sub-1", agency_id="other_agency") is None

    repo.upsert_agency_submission(submission(status="failed", attempt_count=2))
    assert repo.agency_submissions["sub-1"]["status"] == "failed"
    assert repo.agency_submissions["sub-1"]["attempt_count"] == 2


def test_seed_repository_refuses_a_cross_agency_overwrite() -> None:
    repo = SeedSqlMemoryRepository()
    repo.upsert_agency_submission(submission())
    with pytest.raises(PermissionError):
        repo.upsert_agency_submission(submission(agency_id="other_agency"))
    assert repo.agency_submissions["sub-1"]["agency_id"] == "pa_dhs"


def test_chapter_lookup_matches_the_chapter_list() -> None:
    repo = SeedSqlMemoryRepository()
    as_of = date(2026, 11, 29)
    chapters = repo.list_chapters(as_of=as_of, jurisdiction="pa")
    assert chapters
    for chapter in chapters[:5]:
        assert repo.get_chapter_by_slug(chapter.slug, as_of, "pa") == chapter
    assert repo.get_chapter_by_slug("no-such-chapter", as_of, "pa") is None
