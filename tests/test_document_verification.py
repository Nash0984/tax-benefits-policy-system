from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.document_intelligence import (
    PayCandidate,
    _classify_document,
    assess_extraction_quality,
)
from policy_system.document_verification import (
    DocumentEvidenceRequest,
    DocumentVerificationRuleQuery,
    assess_document_evidence,
)
from policy_system.repository import compute_sha256_hex
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings


def service_and_client() -> tuple[PolicyService, TestClient]:
    repository = SeedSqlMemoryRepository()
    service = PolicyService(repository, settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    return service, TestClient(app)


def test_source_rules_are_versioned_cited_and_inherited_from_federal_scope() -> None:
    repository = SeedSqlMemoryRepository()
    rules = repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="nyc",
        as_of=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    )

    assert len(rules) == 1
    rule = rules[0]
    assert rule.jurisdiction_code == "us"
    assert rule.effective_from == date(2020, 7, 14)
    assert rule.citation == "7 CFR § 273.2(f)(1)(i)"
    assert rule.quote_sha256 == compute_sha256_hex(rule.source_quote)
    assert repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="nyc",
        as_of=date(2020, 7, 13),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    ) == []


def test_assessment_finds_relevant_candidate_but_never_marks_it_verified() -> None:
    repository = SeedSqlMemoryRepository()
    rules = repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="pa",
        as_of=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    )

    result = assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
        document_type="paystub",
        candidate_fields={"gross_pay_cents": 25_000},
        rules=rules,
    )

    assert result.status == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert result.candidate_fields == ["gross_pay_cents"]
    assert result.human_review_required is True
    assert result.source_scope_note == (
        "Federal baseline only; state and local document procedures are not encoded."
    )
    assert result.source_url == (
        "https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(i)"
    )


def test_other_document_types_and_uncovered_scopes_return_explicit_statuses() -> None:
    repository = SeedSqlMemoryRepository()
    utility_rules = repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="pa",
        as_of=date(2026, 12, 3),
        verification_purpose="utility_expense",
        case_stage="initial_application",
    )
    utility = assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=date(2026, 12, 3),
        verification_purpose="utility_expense",
        case_stage="initial_application",
        document_type="utility_bill",
        candidate_fields={},
        rules=utility_rules,
    )
    assert utility.status == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert utility.candidate_fields == []

    no_rules = assess_document_evidence(
        program="Medicaid",
        jurisdiction="tx",
        as_of_date=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
        document_type="paystub",
        candidate_fields={"gross_pay_cents": 25_000},
        rules=[],
    )
    assert no_rules.status == "NO_VERIFIED_AUTHORITY"
    assert no_rules.citation is None


def test_untrusted_source_url_fails_closed() -> None:
    repository = SeedSqlMemoryRepository()
    rule = repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="pa",
        as_of=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    )[0]
    result = assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
        document_type="paystub",
        candidate_fields={"gross_pay_cents": 25_000},
        rules=[rule.model_copy(update={"source_url": "javascript:alert(1)"})],
    )
    assert result.status == "NO_VERIFIED_AUTHORITY"
    assert result.source_url is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Gross Pay $250.00 Weekly", "paystub"),
        ("Utility Bill Electric Service", "utility_bill"),
        ("Lease Agreement Rent Receipt", "lease_or_rent_receipt"),
        ("Hospital Bill Patient Responsibility", "medical_expense"),
        ("Birth Certificate", "relationship_document"),
        ("Driver License", "identity_document"),
        ("Benefit Award Notice", "award_notice"),
    ],
)
def test_common_document_types_are_classified_for_rule_review(
    text: str, expected: str
) -> None:
    assert _classify_document(text) == expected


def test_extraction_quality_reports_text_volume_without_claiming_correctness() -> None:
    assert assess_extraction_quality("").status == "NO_TEXT"
    assert assess_extraction_quality("Gross pay $250").status == "LIMITED_TEXT"
    readable = assess_extraction_quality("A longer sample of recognized text for review.")
    assert readable.status == "TEXT_FOUND"
    assert "OCR can misread" in readable.guidance


def test_public_scan_returns_rule_assessment_without_retaining_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, client = service_and_client()

    def fake_extract(*_args: object) -> tuple[str, str, PayCandidate, str]:
        return (
            "paystub",
            "Gross Pay $250.00 Weekly",
            PayCandidate(gross_pay_cents=25_000, pay_frequency="weekly"),
            "local_ocr",
        )

    monkeypatch.setattr(
        "policy_system.public_documents.extract_document",
        fake_extract,
    )
    response = client.post(
        "/api/v1/documents/analyze",
        params={
            "program": "SNAP",
            "jurisdiction": "nyc",
            "as_of_date": "2026-12-03",
            "verification_purpose": "gross_nonexempt_income",
            "case_stage": "initial_application",
        },
        content=b"test image",
        headers={"Content-Type": "image/png"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification_assessment"]["status"] == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert body["extraction_quality"]["status"] == "LIMITED_TEXT"
    assert body["upload_retained"] is False
    assert response.headers["Cache-Control"] == "no-store, private"
    params = {
        "program": "SNAP",
        "jurisdiction": "nyc",
        "as_of_date": "2026-12-03",
        "verification_purpose": "gross_nonexempt_income",
        "case_stage": "initial_application",
    }
    rules_response = client.get(
        "/api/v1/document-verification/rules", params=params
    )
    assert rules_response.status_code == 200
    assert len(rules_response.json()) == 1
    unsafe_rule = service._repo.list_document_verification_rules(
        program="SNAP",
        jurisdiction="nyc",
        as_of=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    )[0].model_copy(update={"source_url": "javascript:alert(1)"})
    monkeypatch.setattr(
        service._repo,
        "list_document_verification_rules",
        lambda **_kwargs: [unsafe_rule],
    )
    unsafe_rules_response = client.get(
        "/api/v1/document-verification/rules", params=params
    )
    assert unsafe_rules_response.status_code == 200
    assert unsafe_rules_response.json() == []
    client.close()


def test_mcp_candidate_contract_rejects_raw_document_content() -> None:
    request = DocumentEvidenceRequest(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
        document_type="paystub",
        gross_pay_cents=25_000,
    )
    assert request.gross_pay_cents == 25_000
    rule_query = DocumentVerificationRuleQuery(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    )
    assert rule_query.program == "SNAP"
    with pytest.raises(ValidationError):
        DocumentEvidenceRequest.model_validate(
            {
                "program": "SNAP",
                "jurisdiction": "pa",
                "as_of_date": "2026-12-03",
                "verification_purpose": "gross_nonexempt_income",
                "case_stage": "initial_application",
                "document_type": "paystub",
                "extracted_text": "Name: private",
            }
        )

    repository = SeedSqlMemoryRepository()
    service = PolicyService(repository, settings=PolicySystemSettings())
    _, mcp = create_app_and_mcp(lambda: service)
    assert {
        "assess_document_evidence_candidate",
        "get_document_verification_rules",
    }.issubset(mcp.registered_tool_names)
