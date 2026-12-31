"""Comparison of document facts across documents, and the public comparison route.

GitHub main's staff document workspace tests (staff sessions, intakes, confirmation, review
queue) are not ported here: that workspace depends on staff sign-in, which another part of
the combination brings across.
"""

from __future__ import annotations

from typing import get_args
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from policy_system.check_documents.document_evidence_conflicts import (
    DocumentTypeValue,
    EvidenceCandidate,
    compare_document_candidates,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def scope(intake_id=None, **changes):
    return {
        "intake_id": intake_id or "a" * 32,
        "member_id": "member-1",
        "fact_reference": "job-1",
        "fact_period_start": "2026-11-01",
        "fact_period_end": "2026-11-30",
        **changes,
    }


def candidate(facts, *, evidence_scope=None, document_type="paystub", **changes):
    return EvidenceCandidate.model_validate({
        "document_id": uuid4().hex,
        "document_type": document_type,
        "evidence_scope": evidence_scope or scope(),
        "candidate_fields": facts,
        **changes,
    })


def test_cross_type_conflicts_link_each_fact_to_all_sources_and_keep_types_distinct():
    documents = [
        candidate({"gross_pay_cents": 25000, "is_student": False, "residency": "pa"}),
        candidate(
            {"gross_pay_cents": 30000, "is_student": True, "residency": "ny"},
            document_type="tax_document",
        ),
        candidate({"gross_pay_cents": 25000}, document_type="award_notice"),
    ]
    result = compare_document_candidates(documents)
    assert result.status == "CONFLICT_REQUIRES_STAFF_REVIEW"
    assert {item.fact_key for item in result.conflicts} == {
        "gross_pay_cents", "is_student", "residency",
    }
    pay = next(item for item in result.conflicts if item.fact_key == "gross_pay_cents")
    assert len(pay.sources) == 3
    assert pay.sources[0].href == f"#public-evidence-{documents[0].document_id}"
    assert result.human_review_required and not result.retained
    # Python equality must not conflate False with the number zero.
    distinct = compare_document_candidates([
        candidate({"value": False}), candidate({"value": 0}),
    ])
    assert distinct.conflicts


@pytest.mark.parametrize("different_scope", [
    scope("b" * 32), scope(member_id="member-2"),
    scope(fact_reference="job-2"),
    scope(fact_period_start="2026-10-01", fact_period_end="2026-10-31"),
])
def test_different_intakes_people_jobs_and_periods_are_not_conflicts(different_scope):
    result = compare_document_candidates([
        candidate({"gross_pay_cents": 0}),
        candidate({"gross_pay_cents": 100}, evidence_scope=different_scope),
    ])
    assert result.status == "NO_CONFLICT"


def test_equal_values_missing_facts_and_frequency_only_disagreements():
    assert not compare_document_candidates([
        candidate({"is_student": False, "gross_pay_cents": 0}),
        candidate({"is_student": False, "gross_pay_cents": 0, "other": None}),
    ]).conflicts
    frequency = compare_document_candidates([
        candidate({}, pay_frequency="weekly"),
        candidate({}, pay_frequency="monthly"),
    ])
    assert frequency.conflicts[0].fact_key == "pay_frequency"
    assert not compare_document_candidates([
        candidate({}), candidate({"gross_pay_cents": 100}),
    ]).conflicts


@pytest.fixture
def api():
    repo = SeedSqlMemoryRepository()
    service = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: service)
    with TestClient(app, base_url="https://testserver") as client:
        yield client, repo


def test_public_comparison_returns_no_store_and_rejects_untrusted_sources(api):
    client, repo = api
    documents = [
        candidate({"annual_income_cents": 10000}, document_type="tax_document"),
        candidate({"annual_income_cents": 20000}, document_type="award_notice"),
    ]
    body = {"documents": [item.model_dump(mode="json") for item in documents]}
    response = client.post("/api/v1/document-verification/compare", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "CONFLICT_REQUIRES_STAFF_REVIEW"
    assert response.headers["cache-control"] == "no-store, private"
    assert repo.audit_log == []
    for change in (
        {"document_id": "javascript:alert(1)"},
        {"source_url": "https://example.invalid"},
        {"candidate_fields": {"gross_pay_cents": True}},
        {"candidate_fields": {"gross_pay_cents": -1}},
        {"candidate_fields": {"amount": 1.5}},
        {"evidence_scope": scope(fact_period_end="2026-10-01")},
    ):
        bad = {**body["documents"][0], **change}
        rejected = client.post("/api/v1/document-verification/compare", json={
            "documents": [bad],
        })
        assert rejected.status_code == 422, rejected.text
    assert client.post("/api/v1/document-verification/compare", json={
        "documents": [body["documents"][0]] * 2,
    }).status_code == 422
    assert client.post("/api/v1/document-verification/compare", json={
        "documents": [candidate({}).model_dump(mode="json") for _ in range(26)],
    }).status_code == 422


@pytest.mark.parametrize("document_type", get_args(DocumentTypeValue))
def test_each_document_type_can_contribute_a_conflicting_fact(document_type):
    result = compare_document_candidates([
        candidate({"reviewed_fact": True}, document_type=document_type),
        candidate({"reviewed_fact": False}, document_type="tax_document"),
    ])
    assert result.human_review_required
    assert result.status == "CONFLICT_REQUIRES_STAFF_REVIEW"
