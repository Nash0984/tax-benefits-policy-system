from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.check_documents.document_verification_rules import (
    DocumentEvidenceRequest,
    DocumentVerificationRuleQuery,
    assess_document_evidence,
)
from policy_system.check_documents.local_document_reading import (
    PayCandidate,
    assess_extraction_quality,
    classify_document,
    classify_document_types,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.repository_models import compute_sha256_hex
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.staff_access import (
    DocumentUploaderPrincipal,
    require_document_uploader,
)


def service_and_client() -> tuple[PolicyService, TestClient]:
    repository = SeedSqlMemoryRepository()
    service = PolicyService(repository, settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    app.dependency_overrides[require_document_uploader] = lambda: DocumentUploaderPrincipal(
        subject="resident-test",
        actor_type="resident",
        organization_id="pa_dhs",
    )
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
    assert rule.citation == "7 CFR sec. 273.2(f)(1)(i)"
    assert rule.quote_sha256 == compute_sha256_hex(rule.source_quote)
    assert repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="nyc",
        as_of=date(2020, 7, 13),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    ) == []


def test_expanded_program_rules_are_dated_and_keep_state_limits_explicit() -> None:
    repository = SeedSqlMemoryRepository()

    for program, jurisdiction, purpose, stage in (
        ("Medicaid", "tx", "health_coverage_income", "initial_application"),
        ("CHIP", "ny", "health_coverage_citizenship", "initial_application"),
        ("VITA", "us", "tax_preparation_documents", "tax_return_preparation"),
        (
            "Pennsylvania Property Tax Rent Rebate Program",
            "pa",
            "ptrr_rent_paid",
            "initial_application",
        ),
        (
            "Philadelphia Wage Tax Refund",
            "phl",
            "wage_tax_refund_documentation",
            "initial_application",
        ),
    ):
        rules = repository.list_document_verification_rules(
            program=program,
            jurisdiction=jurisdiction,
            as_of=date(2026, 12, 3),
            verification_purpose=purpose,
            case_stage=stage,
        )
        assert rules
        assert all(rule.quote_sha256 == compute_sha256_hex(rule.source_quote) for rule in rules)

    before = repository.list_document_verification_rules(
        "Medicaid", "us", date(2026, 12, 31), "community_engagement", "initial_application"
    )
    first_year = repository.list_document_verification_rules(
        "Medicaid", "us", date(2027, 1, 1), "community_engagement", "initial_application"
    )
    second_year = repository.list_document_verification_rules(
        "Medicaid", "us", date(2028, 1, 1), "community_engagement", "initial_application"
    )
    assert before == []
    assert first_year[0].rule_key == "medicaid-community-engagement-2027"
    assert second_year[0].rule_key == "medicaid-community-engagement-2028"

    candidate = assess_document_evidence(
        program="Medicaid",
        jurisdiction="us",
        as_of_date=date(2027, 1, 1),
        verification_purpose="community_engagement",
        case_stage="initial_application",
        document_type="unknown",
        document_types=["community_engagement_record"],
        candidate_fields={},
        rules=first_year,
    )
    assert candidate.status == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert candidate.human_review_required is True
    assert "applicable individual" in candidate.summary
    assert candidate.source_scope_note and "State procedures" in candidate.source_scope_note

    liheap_rules = repository.list_document_verification_rules(
        "LIHEAP", "us", date(2026, 12, 3), "liheap_state_plan", "initial_application"
    )
    liheap = assess_document_evidence(
        program="LIHEAP",
        jurisdiction="us",
        as_of_date=date(2026, 12, 3),
        verification_purpose="liheap_state_plan",
        case_stage="initial_application",
        document_type="paystub",
        document_types=["paystub"],
        candidate_fields={},
        rules=liheap_rules,
    )
    assert liheap.status == "NO_CANDIDATE_FOUND"
    assert liheap.citation == "42 U.S.C. sec. 8624(j)"
    assert "state or territory plan" in liheap.summary


# The programs GitHub main covered with document rules. 4.4.0 stores chapters for more
# programs (for example WIC, TANF, SSI and Lifeline); those have no document rules yet, and
# the service coverage report shows them with a rule count of 0 instead of claiming coverage.
PROGRAMS_WITH_DOCUMENT_RULES = frozenset({
    "SNAP", "Medicaid", "CHIP", "LIHEAP", "EITC", "Child Tax Credit",
    "Additional Child Tax Credit", "VITA", "State Earned Income Tax Credit",
    "Pennsylvania Property Tax Rent Rebate Program", "Philadelphia Homestead Exemption",
    "Philadelphia Longtime Owner Occupants Program", "Philadelphia Wage Tax Refund",
    "Cross Program",
})


def test_every_active_program_scope_has_an_explicit_document_rule_response() -> None:
    repository = SeedSqlMemoryRepository()
    as_of = date(2026, 12, 3)
    active_scopes = {
        (chapter.program, chapter.jurisdiction_code)
        for chapter in repository.list_chapter_versions()
        if chapter.effective_from <= as_of
        and (chapter.effective_to is None or as_of < chapter.effective_to)
    }
    covered_scopes = {
        scope for scope in active_scopes if scope[0] in PROGRAMS_WITH_DOCUMENT_RULES
    }
    assert len(covered_scopes) >= 67
    missing_scopes = [
        (program, jurisdiction)
        for program, jurisdiction in covered_scopes
        if not repository.list_document_verification_rules(
            program, jurisdiction, as_of
        )
    ]
    # Known gaps, listed so a new rule shrinks them: state earned income credit rules exist for
    # seven jurisdictions only, and American Samoa, the Northern Mariana Islands and Puerto Rico
    # have no parent jurisdiction, so federal rules do not reach them.
    state_eitc_rule_jurisdictions = {"dc", "me", "nm", "ny", "nyc", "pa", "va"}
    unparented_territories = {"as", "mp", "pr"}
    unexplained = [
        (program, jurisdiction)
        for program, jurisdiction in missing_scopes
        if not (
            program == "State Earned Income Tax Credit"
            and jurisdiction not in state_eitc_rule_jurisdictions
        )
        and jurisdiction not in unparented_territories
    ]
    assert unexplained == []
    rule_programs = {rule.program for rule, _, _ in repository.document_verification_rules}
    assert rule_programs == PROGRAMS_WITH_DOCUMENT_RULES

    puerto_rico_nap = repository.list_document_verification_rules(
        "Cross Program", "pr", as_of, "nap_program_scope", "initial_application"
    )
    assessment = assess_document_evidence(
        program="Cross Program",
        jurisdiction="pr",
        as_of_date=as_of,
        verification_purpose="nap_program_scope",
        case_stage="initial_application",
        document_type="tax_document",
        document_types=["tax_document"],
        candidate_fields={},
        rules=puerto_rico_nap,
    )
    assert assessment.status == "NO_CANDIDATE_FOUND"
    assert "Do not apply SNAP" in assessment.summary
    assert assessment.source_scope_note and "scope warning only" in assessment.source_scope_note


def test_rule_endpoint_exposes_a_future_document_rule_without_a_future_chapter() -> None:
    service, client = service_and_client()
    effective_date = date(2028, 1, 1)
    assert service._repo.list_chapters(
        as_of=effective_date, jurisdiction="us", program="Medicaid"
    ) == []

    response = client.get(
        "/api/v1/document-verification/rules",
        params={
            "program": "Medicaid",
            "jurisdiction": "us",
            "as_of_date": effective_date.isoformat(),
            "verification_purpose": "community_engagement",
            "case_stage": "initial_application",
        },
    )

    assert response.status_code == 200
    assert [item["rule_key"] for item in response.json()] == [
        "medicaid-community-engagement-2028"
    ]


def test_public_scan_applies_future_document_rule_without_active_chapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, client = service_and_client()

    def fake_extract(*_args: object) -> tuple[str, str, PayCandidate, str, list[str]]:
        return (
            "unknown",
            "Volunteer hours and monthly timesheet",
            PayCandidate(),
            "local_ocr",
            ["community_engagement_record"],
        )

    monkeypatch.setattr("policy_system.check_documents.local_document_reading.extract_document", fake_extract)
    response = client.post(
        "/api/v1/documents/analyze",
        params={
            "program": "Medicaid",
            "jurisdiction": "us",
            "as_of_date": "2028-02-01",
            "verification_purpose": "community_engagement",
            "case_stage": "initial_application",
        },
        content=b"test image",
        headers={"Content-Type": "image/png"},
    )

    assert response.status_code == 200, response.text
    assessment = response.json()["verification_assessment"]
    assert assessment["citation"] == "42 CFR sec. 435.557(b)(2)(ii)-(iii)"
    assert assessment["effective_from"] == "2028-01-01"
    assert assessment["status"] == "CANDIDATE_FOUND_REQUIRES_REVIEW"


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
        document_types=["paystub"],
        candidate_fields={"gross_pay_cents": 25_000},
        rules=rules,
    )

    assert result.status == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert result.candidate_fields == ["gross_pay_cents"]
    assert result.human_review_required is True
    assert result.source_scope_note == (
        "A paystub is a software-supported evidence example, not an exclusive document requirement."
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
        document_types=["utility_bill"],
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
        document_types=["paystub"],
        candidate_fields={"gross_pay_cents": 25_000},
        rules=[],
    )
    assert no_rules.status == "NO_VERIFIED_AUTHORITY"
    assert no_rules.citation is None


def test_assessment_reports_each_rule_and_preserves_extraction_uncertainty() -> None:
    repository = SeedSqlMemoryRepository()
    rule = repository.list_document_verification_rules(
        program="SNAP",
        jurisdiction="pa",
        as_of=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
    )[0]
    second_rule = rule.model_copy(
        update={
            "rule_id": "60000000-0000-4000-8000-000000000007",
            "rule_key": "snap-another-income-check",
        }
    )

    result = assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=date(2026, 12, 3),
        verification_purpose="gross_nonexempt_income",
        case_stage="initial_application",
        document_type="paystub",
        candidate_fields={"gross_pay_cents": 25_000},
        rules=[rule, second_rule],
        extraction_quality_status="LIMITED_TEXT",
    )

    assert len(result.requirements) == 2
    assert {finding.rule_key for finding in result.requirements} == {
        rule.rule_key,
        second_rule.rule_key,
    }
    assert all(finding.status == "UNCERTAIN_EXTRACTION" for finding in result.requirements)
    assert all(finding.human_review_required for finding in result.requirements)
    assert all(finding.citation and finding.source_url for finding in result.requirements)
    assert "uncertain" in result.summary.lower()


def test_public_recheck_assesses_corrected_nonidentifying_candidates_without_upload() -> None:
    _, client = service_and_client()

    payload = {
        "program": "SNAP",
        "jurisdiction": "nyc",
        "as_of_date": "2026-12-03",
        "verification_purpose": "gross_nonexempt_income",
        "case_stage": "initial_application",
        "document_type": "paystub",
        "candidate_fields": {"gross_pay_cents": 45_500},
        "pay_frequency": "weekly",
    }
    response = client.post("/api/v1/document-verification/assess", json=payload)

    assert response.status_code == 200, response.text
    assessment = response.json()
    assert assessment["status"] == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert assessment["extraction_quality_status"] == "LIMITED_TEXT"
    assert assessment["requirements"][0]["status"] == "UNCERTAIN_EXTRACTION"
    assert assessment["human_review_required"] is True
    assert response.headers["Cache-Control"] == "no-store, private"
    assert not response.cookies
    raw_text_response = client.post(
        "/api/v1/document-verification/assess",
        json={**payload, "extracted_text": "Private household text"},
    )
    assert raw_text_response.status_code == 422
    client.close()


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
    assert classify_document(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Birth Certificate", {"relationship_document", "age_record", "identity_document"}),
        (
            "Philadelphia employer statement and date and location worksheet",
            {"employer_work_location_record"},
        ),
        ("Volunteer hours and monthly timesheet", {"community_engagement_record"}),
        ("Pennsylvania property tax bill and canceled check", {"property_tax_record"}),
        ("PA-1000 RC Rent Certificate Landlord's Oath", {"rent_certificate"}),
        ("IRS Form W-2 and 1099", {"tax_document"}),
        ("Daily business ledger and cash register receipts", {"business_income_record"}),
    ],
)
def test_scanner_finds_multiple_program_relevant_document_categories(
    text: str, expected: set[str]
) -> None:
    assert expected.issubset(set(classify_document_types(text)))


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

    def fake_extract(*_args: object) -> tuple[str, str, PayCandidate, str, list[str]]:
        return (
            "paystub",
            "Gross Pay $250.00 Weekly",
            PayCandidate(gross_pay_cents=25_000, pay_frequency="weekly"),
            "local_ocr",
            ["paystub"],
        )

    monkeypatch.setattr(
        "policy_system.check_documents.local_document_reading.extract_document",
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
    assert body["document_types"] == ["paystub"]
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
    tool_names = (
        {tool.name for tool in mcp._tool_manager.list_tools()}
        if hasattr(mcp, "_tool_manager")
        else {tool["name"] for tool in mcp.list_tools_payload()}
    )
    assert {
        "assess_document_evidence_candidate",
        "get_document_verification_rules",
        "generate_notice_draft",
    }.issubset(tool_names)
