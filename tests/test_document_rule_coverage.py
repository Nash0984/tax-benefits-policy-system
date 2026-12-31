"""Executable reconciliation of supported scopes and recovered policy evidence."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from policy_system.check_documents.document_verification_rules import assess_document_evidence
from policy_system.check_documents.repository_document_rules import DocumentVerificationRuleRecord
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.repository_models import compute_sha256_hex
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

AS_OF = date(2026, 12, 3)
EXPECTED_JURISDICTIONS = {
    "SNAP": {
        "ak", "az", "ca", "co", "ct", "dc", "de", "fl", "hi", "ia", "il", "ky", "la",
        "ma", "md", "me", "mi", "mn", "mt", "nc", "nd", "ne", "nh", "nj", "nm", "nv",
        "ny", "nyc", "or", "pa", "ri", "tx", "us", "va", "vt", "wa", "wi", "wv",
    },
    "Medicaid": {"us", "dc", "me", "tx"},
    "CHIP": {"us", "ca", "dc", "me", "nm", "ny", "pa"},
    "LIHEAP": {"us"},
    "EITC": {"us"},
    "Child Tax Credit": {"us"},
    "Additional Child Tax Credit": {"us"},
    "VITA": {"us"},
    "State Earned Income Tax Credit": {"dc", "me", "nm", "ny", "nyc", "pa", "va"},
    "Pennsylvania Property Tax Rent Rebate Program": {"pa"},
    "Philadelphia Homestead Exemption": {"phl"},
    "Philadelphia Longtime Owner Occupants Program": {"phl"},
    "Philadelphia Wage Tax Refund": {"phl"},
    "Cross Program": {"us", "pr"},
}
HEALTH_PURPOSES = {
    "health_coverage_income", "health_coverage_citizenship", "health_coverage_immigration",
    "health_coverage_residency", "health_coverage_household",
}
INITIAL_PURPOSES = {
    "SNAP": {
        "gross_nonexempt_income", "residency", "identity", "utility_expense",
        "medical_expense", "disability", "verification_response_period",
    },
    "Medicaid": HEALTH_PURPOSES,
    "CHIP": HEALTH_PURPOSES,
    "LIHEAP": {"liheap_state_plan"},
    "Pennsylvania Property Tax Rent Rebate Program": {
        "ptrr_age", "ptrr_disability", "ptrr_rent_paid",
        "ptrr_real_estate_tax_paid", "ptrr_income",
    },
    "Philadelphia Homestead Exemption": {"homestead_application_support"},
    "Philadelphia Longtime Owner Occupants Program": {"loop_income"},
    "Philadelphia Wage Tax Refund": {
        "wage_tax_refund_documentation", "philly_wage_tax_income_based",
    },
    "Cross Program": {"tax_refund_exclusion"},
}
TAX_PURPOSES = {
    "EITC": {"federal_tax_credit_due_diligence"},
    "Child Tax Credit": {"federal_tax_credit_due_diligence"},
    "Additional Child Tax Credit": {"federal_tax_credit_due_diligence"},
    "VITA": {"tax_preparation_documents"},
    "State Earned Income Tax Credit": {"state_tax_credit_documentation"},
}


@pytest.fixture(scope="module")
def repository() -> SeedSqlMemoryRepository:
    return SeedSqlMemoryRepository()


def test_supported_scope_inventory_is_reconciled_not_merely_nonempty(
    repository: SeedSqlMemoryRepository,
) -> None:
    actual = {
        (chapter.program, chapter.jurisdiction_code)
        for chapter in repository.list_chapter_versions()
        if chapter.effective_from <= AS_OF
        and (chapter.effective_to is None or AS_OF < chapter.effective_to)
    }
    expected = {
        (program, jurisdiction)
        for program, jurisdictions in EXPECTED_JURISDICTIONS.items()
        for jurisdiction in jurisdictions
    }
    assert len(expected) == 67
    # GitHub main stored exactly these 67 scopes. 4.4.0 stores more programs and jurisdictions;
    # every one of main's scopes must still be present and still have its document rules.
    assert expected <= actual
    assert set(INITIAL_PURPOSES) | set(TAX_PURPOSES) == set(EXPECTED_JURISDICTIONS)
    for program, jurisdiction in sorted(expected):
        purposes = INITIAL_PURPOSES.get(program, TAX_PURPOSES.get(program, set()))
        stage = "tax_return_preparation" if program in TAX_PURPOSES else "initial_application"
        for purpose in purposes:
            rules = repository.list_document_verification_rules(
                program, jurisdiction, AS_OF, purpose, stage
            )
            assert rules, (program, jurisdiction, purpose, stage)
            assert all(
                rule.quote_sha256 == compute_sha256_hex(rule.source_quote)
                and rule.source_url.startswith("https://")
                for rule in rules
            )
        if program in {"SNAP", "Medicaid", "CHIP"}:
            renewal_purposes = (
                {"gross_nonexempt_income", "medical_expense", "utility_expense"}
                if program == "SNAP"
                else HEALTH_PURPOSES | {"renewal_available_information"}
            )
            for purpose in renewal_purposes | {"verification_response_period"}:
                assert repository.list_document_verification_rules(
                    program, jurisdiction, AS_OF, purpose, "recertification"
                ), (program, jurisdiction, purpose, "recertification")


def test_every_stored_rule_obeys_both_effective_date_boundaries(
    repository: SeedSqlMemoryRepository,
) -> None:
    def matching_ids(rule: DocumentVerificationRuleRecord, on: date) -> set[str]:
        return {
            found.rule_id
            for found in repository.list_document_verification_rules(
                rule.program, rule.jurisdiction_code, on,
                rule.verification_purpose, rule.case_stage,
            )
        }

    for rule, _, _ in repository.document_verification_rules:
        assert rule.rule_id not in matching_ids(rule, rule.effective_from - timedelta(days=1))
        assert rule.rule_id in matching_ids(rule, rule.effective_from)
        if rule.effective_to:
            assert rule.rule_id in matching_ids(rule, rule.effective_to - timedelta(days=1))
            assert rule.rule_id not in matching_ids(rule, rule.effective_to)


def recovered_rules(repository: SeedSqlMemoryRepository) -> list[DocumentVerificationRuleRecord]:
    return [
        rule for rule, _, _ in repository.document_verification_rules
        if rule.rule_id.startswith("90000000-")
    ]


def test_recovered_records_retain_exact_project_provenance_and_parameters(
    repository: SeedSqlMemoryRepository,
) -> None:
    rules = recovered_rules(repository)
    assert len(rules) == 13
    for rule in rules:
        reference = rule.rule_definition["project_reference"]
        assert reference["repository"] == "Nash0984/qc_platform"
        assert reference["revision"] == "ac9b975e07e9293f039276e93d41f3503158d44d"
        assert reference["path"].startswith("settings/rules/")
        assert reference["rule_id"].startswith(("snap.", "medicaid.", "chip."))
        assert rule.checked_date in {date(2026, 10, 12), date(2026, 11, 29)}
        assert rule.rule_definition["source_scope"]

    by_key = {rule.rule_key: rule for rule in rules}
    assert by_key["snap-recertification-income-change"].rule_definition[
        "policy_parameters"
    ] == {"income_change_threshold_cents": 5000}
    assert by_key["snap-recertification-medical-expense-change"].rule_definition[
        "policy_parameters"
    ] == {"expense_change_threshold_cents": 2500}
    assert by_key["pa-snap-recertification-verification-response-period"].rule_definition[
        "policy_parameters"
    ] == {"response_days": 30}
    california = by_key["ca-snap-standard-medical-expense-evidence-2025"]
    assert california.effective_to == date(2029, 10, 1)


def test_state_rules_do_not_leak_and_california_periods_do_not_overlap(
    repository: SeedSqlMemoryRepository,
) -> None:
    for on, expected in (
        (date(2025, 9, 30), "ca-snap-standard-medical-expense-evidence-2024"),
        (date(2025, 10, 1), "ca-snap-standard-medical-expense-evidence-2025"),
        (date(2029, 9, 30), "ca-snap-standard-medical-expense-evidence-2025"),
        (date(2029, 10, 1), None),
    ):
        local = [
            rule.rule_key
            for rule in repository.list_document_verification_rules(
                "SNAP", "ca", on, "medical_expense", "initial_application"
            )
            if rule.jurisdiction_code == "ca"
        ]
        assert local == ([expected] if expected else [])
    for jurisdiction in {"pa", "ny", "nyc", "nm", "dc", "us"}:
        rules = repository.list_document_verification_rules(
            "SNAP", jurisdiction, AS_OF, "medical_expense", "initial_application"
        )
        assert not any(rule.jurisdiction_code in {"ca", "va"} for rule in rules)
    nyc = repository.list_document_verification_rules(
        "SNAP", "nyc", AS_OF, "verification_response_period", "initial_application"
    )
    assert {rule.jurisdiction_code for rule in nyc} == {"ny", "us"}


def test_procedural_protections_never_claim_that_a_scan_satisfies_them(
    repository: SeedSqlMemoryRepository,
) -> None:
    rules = repository.list_document_verification_rules(
        "Medicaid", "tx", AS_OF, "renewal_available_information", "recertification"
    )
    result = assess_document_evidence(
        program="Medicaid", jurisdiction="tx", as_of_date=AS_OF,
        verification_purpose="renewal_available_information", case_stage="recertification",
        document_type="paystub", candidate_fields={"gross_pay_cents": 100_000}, rules=rules,
    )
    assert result.status == "NO_CANDIDATE_FOUND"
    assert result.candidate_fields == []
    assert result.human_review_required
    assert "Before requesting" in result.summary
    assert "not the first date" in (result.source_scope_note or "")


def test_all_applicable_source_limits_survive_combined_state_and_federal_checks(
    repository: SeedSqlMemoryRepository,
) -> None:
    rules = repository.list_document_verification_rules(
        "SNAP", "ca", AS_OF, "medical_expense", "initial_application"
    )
    result = assess_document_evidence(
        program="SNAP", jurisdiction="ca", as_of_date=AS_OF,
        verification_purpose="medical_expense", case_stage="initial_application",
        document_type="medical_expense", candidate_fields={}, rules=rules,
    )
    assert len(result.requirements) == 2
    for rule in rules:
        scope = rule.rule_definition.get(
            "source_scope", rule.rule_definition.get("source_boundary")
        )
        assert scope and scope in (result.source_scope_note or "")


def test_public_and_staff_catalog_exposes_recovered_purposes_and_source_limits(
    repository: SeedSqlMemoryRepository,
) -> None:
    service = PolicyService(repository, settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    with TestClient(app) as client:
        response = client.get("/api/v1/document-verification/catalog")
        assert response.status_code == 200
        purposes = {entry["value"] for entry in response.json()["verification_purposes"]}
        assert {"renewal_available_information", "verification_response_period"} <= purposes
        response = client.get("/api/v1/document-verification/rules", params={
            "program": "SNAP", "jurisdiction": "nyc", "as_of_date": AS_OF.isoformat(),
            "verification_purpose": "verification_response_period",
            "case_stage": "initial_application",
        })
        assert response.status_code == 200
        local = next(rule for rule in response.json() if rule["jurisdiction_code"] == "ny")
        assert "unresolved" in local["rule_definition"]["source_scope"]
        response = client.post("/api/v1/document-verification/assess", json={
            "program": "SNAP", "jurisdiction": "pa", "as_of_date": AS_OF.isoformat(),
            "verification_purpose": "verification_response_period",
            "case_stage": "recertification", "document_type": "unknown", "candidate_fields": {},
        })
        assert response.status_code == 200, response.text
        assessment = response.json()
        assert assessment["extraction_quality_status"] == "LIMITED_TEXT"
        assert "30 calendar days" in assessment["source_quote"]
        assert len(assessment["requirements"]) == 2
        assert "Pennsylvania recertification" in assessment["source_scope_note"]
