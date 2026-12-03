"""Candidate comparison and isolated API gates; not proof of a real staff sign-in."""

from __future__ import annotations

import json
from typing import get_args
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.document_intelligence import PayCandidate
from policy_system.document_verification import (
    DocumentTypeValue,
    EvidenceCandidate,
    compare_document_candidates,
)
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.staff_auth import StaffPrincipal, require_staff_principal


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
def api(monkeypatch):
    repo = SeedSqlMemoryRepository()
    service = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: service)
    identity = {
        "principal": StaffPrincipal(
            subject="worker-a", role="caseworker", organization_id="org-a",
        ),
    }
    app.dependency_overrides[require_staff_principal] = lambda: identity["principal"]

    def extraction(body, content_type):
        amount = int(body)
        return (
            "paystub", "Pay statement reviewed in the isolated API test",
            PayCandidate(gross_pay_cents=amount, pay_frequency="weekly"),
            "local_ocr", ["paystub"],
        )

    monkeypatch.setattr("policy_system.api_and_mcp.extract_document", extraction)
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post("/api/v1/staff/session").status_code == 200
        yield client, repo, identity


def upload(client, intake_id, amount, **changes):
    response = client.post(
        "/api/v1/staff/documents",
        params={
            "program": "SNAP", "jurisdiction": "pa",
            "as_of_date": "2026-12-03", "verification_purpose": "gross_nonexempt_income",
            "case_stage": "initial_application",
        },
        content=str(amount).encode(), headers={
            "Content-Type": "image/png",
            "X-Evidence-Scope": json.dumps(scope(intake_id, **changes)),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def records(client):
    response = client.get("/api/v1/staff/documents")
    assert response.status_code == 200
    return {item["document_id"]: item for item in response.json()}


def confirm(client, record, **changes):
    return client.post(f"/api/v1/staff/documents/{record['document_id']}/confirm", json={
        "confirmed": True,
        "gross_pay_cents": record["pay_candidate"]["gross_pay_cents"],
        "pay_frequency": record["pay_candidate"]["pay_frequency"],
        "evidence_revision": record["evidence_revision"],
        **changes,
    })


def recheck(client, record, facts, **changes):
    return client.post(f"/api/v1/staff/documents/{record['document_id']}/reassess", json={
        **(record["verification_context"] or {}),
        "document_type": record["document_type"], "candidate_fields": facts,
        "pay_frequency": record["pay_candidate"]["pay_frequency"],
        "evidence_scope": record["evidence_scope"], **changes,
    })


def test_staff_conflict_lifecycle_invalidates_confirmation_and_requires_fresh_review(api):
    client, repo, _ = api
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    first = upload(client, intake, 25000)
    assert confirm(client, first).status_code == 200
    second = upload(client, intake, 30000)
    first_after = records(client)[first["document_id"]]
    assert first_after["conflict_status"] == "CONFLICT_REQUIRES_STAFF_REVIEW"
    assert first_after["worker_confirmed_by"] is None
    assert first_after["confirmed_pay"] is None
    assert first_after["conflicts"][0]["sources"][1]["href"].startswith("/staff#document-")
    # An old page cannot acknowledge evidence added after it was displayed.
    stale = confirm(client, first, conflict_review_reason="Reviewed both documents.")
    assert stale.status_code == 409
    assert confirm(client, first_after).status_code == 409
    resolved = confirm(
        client, first_after,
        conflict_review_reason="Employer corrected a duplicate; reviewed both originals.",
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["conflict_status"] == "CONFLICT_REVIEWED_BY_STAFF"
    assert resolved.json()["conflicts"]  # Resolution never rewrites evidence.
    assert resolved.json()["worker_confirmed_by"] == "worker-a"
    evaluated = client.post(
        f"/api/v1/staff/documents/{first['document_id']}/evaluate",
        json={
            "members": [{"person_id": "member-1", "age": 30, "is_primary_applicant": True}],
            "case": {"jurisdiction": "pa", "as_of_date": "2026-12-03"},
            "member_id": "member-1", "confirm_replace_monthly_wages": True,
        },
    )
    assert evaluated.status_code == 200, evaluated.text
    corrected = recheck(client, second, {"gross_pay_cents": 25000})
    assert corrected.status_code == 200, corrected.text
    updated = records(client)[first["document_id"]]
    assert updated["conflict_status"] == "NO_CONFLICT"
    assert updated["confirmed_pay"] is None  # Even removal of a conflict needs fresh confirmation.
    assert confirm(client, updated).status_code == 200
    assert repo.audit_log == []


def test_conflicting_nonpay_facts_work_across_tax_and_benefit_program_rechecks(api):
    client, repo, _ = api
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    first = upload(client, intake, 25000)
    second = upload(client, intake, 25000)
    assert recheck(client, first, {"is_student": False}, pay_frequency=None).status_code == 200
    tax = recheck(
        client, second, {"is_student": True}, program="VITA",
        document_type="school_enrollment_record",
        verification_purpose="federal_tax_credit_due_diligence",
        case_stage="tax_return_preparation", pay_frequency=None,
    )
    assert tax.status_code == 200, tax.text
    assert tax.json()["conflicts"][0]["fact_key"] == "is_student"
    # Calculation cannot bypass unresolved nonpay evidence.
    response = client.post(f"/api/v1/staff/documents/{first['document_id']}/evaluate", json={
        "members": [{"person_id": "member-1", "age": 30, "is_primary_applicant": True}],
        "case": {"jurisdiction": "pa", "as_of_date": "2026-12-03"},
        "member_id": "member-1", "confirm_replace_monthly_wages": True,
    })
    assert response.status_code == 409, response.text
    assert repo.audit_log == []


def test_intakes_are_private_bounded_and_cleared_with_the_workspace(api):
    client, _, identity = api
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    first = upload(client, intake, 25000)
    identity["principal"] = StaffPrincipal(
        subject="worker-b", role="caseworker", organization_id="org-a",
    )
    assert client.get("/api/v1/staff/intakes").json() == []
    assert client.get("/api/v1/staff/documents").json() == []
    response = client.post(
        "/api/v1/staff/documents",
        content=b"30000", headers={
            "Content-Type": "image/png", "X-Evidence-Scope": json.dumps(scope(intake)),
        },
    )
    assert response.status_code == 403
    assert confirm(client, first).status_code == 403
    identity["principal"] = StaffPrincipal(
        subject="supervisor", role="supervisor", organization_id="org-a",
    )
    assert client.post("/api/v1/staff/workspace/clear").status_code == 200
    assert client.post("/api/v1/staff/session").status_code == 200
    assert client.get("/api/v1/staff/intakes").json() == []
    assert client.get("/api/v1/staff/documents").json() == []

def test_unrelated_evidence_does_not_invalidate_confirmation_and_pay_edits_need_recheck(api):
    client, _, _ = api
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    first = upload(client, intake, 25000)
    assert confirm(client, first, gross_pay_cents=30000).status_code == 409
    assert confirm(client, first).status_code == 200
    upload(client, intake, 30000, fact_reference="job-2")
    after = records(client)[first["document_id"]]
    assert after["worker_confirmed_by"] == "worker-a"
    assert after["conflict_status"] == "NO_CONFLICT"
    assert after["evidence_revision"] == first["evidence_revision"]

def test_upload_scope_is_validated_outside_the_url_and_unassociated_evidence_cannot_confirm(api):
    client, _, _ = api
    bad = client.post(
        "/api/v1/staff/documents", content=b"25000",
        headers={"Content-Type": "image/png", "X-Evidence-Scope": "{}"},
    )
    assert bad.status_code == 422
    unassociated = client.post(
        "/api/v1/staff/documents", content=b"25000", headers={"Content-Type": "image/png"},
    ).json()
    assert confirm(client, unassociated).status_code == 409
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    associated = recheck(
        client, unassociated, {"gross_pay_cents": 25000},
        program="SNAP", jurisdiction="pa", as_of_date="2026-12-03",
        verification_purpose="gross_nonexempt_income", case_stage="initial_application",
        evidence_scope=scope(intake),
    )
    assert associated.status_code == 200, associated.text
    assert confirm(client, associated.json()).status_code == 200


def test_hidden_conflict_sources_require_a_supervisor_without_leaking_their_values(api):
    client, _, identity = api
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    first = upload(client, intake, 25000)
    identity["principal"] = StaffPrincipal(
        subject="supervisor", role="supervisor", organization_id="org-a",
    )
    private = upload(client, intake, 30000)
    identity["principal"] = StaffPrincipal(
        subject="worker-a", role="caseworker", organization_id="org-a",
    )
    visible = records(client)[first["document_id"]]
    assert visible["conflict_status"] == "CONFLICT_REQUIRES_STAFF_REVIEW"
    assert len(visible["conflicts"][0]["sources"]) == 1
    assert visible["conflicts"][0]["restricted_source_count"] == 1
    assert private["document_id"] not in str(visible)
    assert confirm(client, visible, conflict_review_reason="Reviewed.").status_code == 403
    identity["principal"] = StaffPrincipal(
        subject="supervisor", role="supervisor", organization_id="org-a",
    )
    full = records(client)[first["document_id"]]
    result = confirm(client, full, conflict_review_reason="Reviewed both originals.")
    assert result.status_code == 200
    assert len(result.json()["conflicts"][0]["sources"]) == 2
    assert client.post(
        "/api/v1/staff/review-queue/sample", json={"sample_size": 1},
    ).json()["sampled_count"] == 1
    identity["principal"] = StaffPrincipal(
        subject="reviewer", role="reviewer", organization_id="org-a",
    )
    rejected = client.post(
        f"/api/v1/staff/review-queue/{first['document_id']}/decision",
        json={"decision": "accepted"},
    )
    assert rejected.status_code == 403


def test_new_evidence_reopens_independent_review_and_returned_items_can_be_corrected(api):
    client, _, identity = api
    intake = client.post("/api/v1/staff/intakes").json()["intake_id"]
    first = upload(client, intake, 25000)
    assert confirm(client, first).status_code == 200
    identity["principal"] = StaffPrincipal(
        subject="supervisor", role="supervisor", organization_id="org-a",
    )
    sampled = client.post("/api/v1/staff/review-queue/sample", json={"sample_size": 1})
    assert sampled.status_code == 200, sampled.text
    identity["principal"] = StaffPrincipal(
        subject="reviewer", role="reviewer", organization_id="org-a",
    )
    route = f"/api/v1/staff/review-queue/{first['document_id']}/decision"
    assert client.post(route, json={"decision": "accepted"}).status_code == 200
    identity["principal"] = StaffPrincipal(
        subject="worker-a", role="caseworker", organization_id="org-a",
    )
    second = upload(client, intake, 30000)
    identity["principal"] = StaffPrincipal(
        subject="reviewer", role="reviewer", organization_id="org-a",
    )
    item = records(client)[first["document_id"]]
    assert item["review_decision"] is None
    assert item["worker_confirmed_by"] is None
    assert client.post(route, json={"decision": "accepted"}).status_code == 409
    returned = client.post(route, json={"decision": "correction_required"})
    assert returned.status_code == 200
    identity["principal"] = StaffPrincipal(
        subject="worker-a", role="caseworker", organization_id="org-a",
    )
    corrected = recheck(client, second, {"gross_pay_cents": 25000})
    assert corrected.status_code == 200
    # The returned document is editable again; it must be confirmed and sampled anew.
    returned_record = records(client)[first["document_id"]]
    updated = recheck(client, returned_record, {"gross_pay_cents": 25000})
    assert updated.status_code == 200, updated.text
    assert not updated.json()["sampled_for_review"]
    assert updated.json()["review_decision"] is None
    assert confirm(client, updated.json()).status_code == 200


def test_public_comparison_returns_no_store_and_rejects_untrusted_sources(api):
    client, repo, _ = api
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
