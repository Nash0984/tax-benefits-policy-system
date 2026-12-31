"""Check that visitor-facing coverage describes dated records, not blanket completeness."""

from __future__ import annotations

from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient

from policy_system.check_documents.service_coverage import build_service_coverage
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.repository_models import compute_sha256_hex
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


@pytest.fixture
def repository() -> SeedSqlMemoryRepository:
    return SeedSqlMemoryRepository()


def test_coverage_inventories_active_program_and_location_pairs(repository):
    as_of = date(2026, 12, 3)
    report = build_service_coverage(repository, as_of)
    expected = {}
    for chapter in repository.list_chapter_versions():
        if chapter.effective_from <= as_of and (
            chapter.effective_to is None or as_of < chapter.effective_to
        ):
            key = (chapter.program, chapter.jurisdiction_code)
            expected[key] = expected.get(key, 0) + 1
    actual = {
        (program.program, location.code): location.active_chapter_count
        for program in report.programs for location in program.locations
    }
    assert actual == expected
    names = {item.code: item.name for item in repository.list_jurisdictions()}
    for program in report.programs:
        for location in program.locations:
            assert location.name == names[location.code]
            rules = repository.list_document_verification_rules(
                program.program, location.code, as_of,
            )
            assert location.verified_evidence_rule_count == len(rules)
            assert location.unverified_evidence_rule_count == 0
            assert all(
                rule.quote_sha256 == compute_sha256_hex(rule.source_quote) for rule in rules
            )


def test_coverage_preserves_limits_instead_of_claiming_complete_verification(repository):
    report = build_service_coverage(repository, date(2026, 12, 3))
    limitations = {
        (program.program, location.code): location.evidence_scope_notes
        for program in report.programs for location in program.locations
    }
    assert any("not encoded" in note for note in limitations[("Medicaid", "us")])
    assert any(
        "scope warning" in note for note in limitations[("Cross Program", "pr")]
    )
    assert any(
        "partial document-category" in note
        for note in limitations[("Pennsylvania Property Tax Rent Rebate Program", "pa")]
    )
    assert "complete" not in report.model_dump()


def test_coverage_uses_start_inclusive_and_end_exclusive_dates(repository, monkeypatch):
    chapter = repository.list_chapter_versions()[0].model_copy(update={
        "effective_from": date(2026, 1, 1),
        "effective_to": date(2026, 2, 1),
    })
    monkeypatch.setattr(repository, "list_chapter_versions", lambda: [chapter])
    assert not build_service_coverage(repository, date(2025, 12, 31)).programs
    assert build_service_coverage(repository, date(2026, 1, 1)).programs
    assert not build_service_coverage(repository, date(2026, 2, 1)).programs


def test_invalid_rule_quotes_are_reported_as_unverified(repository, monkeypatch):
    original = repository.list_active_document_verification_rules

    def corrupt_first_rule(*args, **kwargs):
        rules = original(*args, **kwargs)
        if rules:
            return [rules[0].model_copy(update={"quote_sha256": "invalid"}), *rules[1:]]
        return rules

    monkeypatch.setattr(repository, "list_active_document_verification_rules", corrupt_first_rule)
    report = build_service_coverage(repository, date(2026, 12, 3))
    assert any(
        location.unverified_evidence_rule_count == 1
        for program in report.programs for location in program.locations
    )


def test_coverage_loads_rules_once_instead_of_querying_every_location(repository, monkeypatch):
    original = repository.list_active_document_verification_rules
    calls = []

    def inventory(as_of):
        calls.append(as_of)
        return original(as_of)

    def unexpected_query(*args, **kwargs):
        pytest.fail("Coverage must not query individual location rule lists.")

    monkeypatch.setattr(repository, "list_active_document_verification_rules", inventory)
    monkeypatch.setattr(repository, "list_document_verification_rules", unexpected_query)
    report = build_service_coverage(repository, date(2026, 12, 3))
    assert report.programs
    assert calls == [date(2026, 12, 3)]


def test_live_route_requires_valid_date_and_does_not_hide_missing_locations(
    repository, monkeypatch,
):
    app, _ = create_app_and_mcp(lambda: PolicyService(repository))
    with TestClient(app) as client:
        assert client.get("/api/v1/service-coverage").status_code == 422
        assert client.get("/api/v1/service-coverage?as_of=not-a-date").status_code == 422
        result = client.get("/api/v1/service-coverage?as_of=2026-12-03")
        assert result.status_code == 200
        assert result.json()["as_of_date"] == "2026-12-03"
        assert result.json()["programs"]
        monkeypatch.setattr(repository, "list_jurisdictions", lambda: [])
        missing = client.get("/api/v1/service-coverage?as_of=2026-12-03")
        assert missing.status_code == 503
        assert "Coverage could not be established" in missing.json()["detail"]


def test_coverage_database_errors_do_not_expose_internal_details(repository, monkeypatch, caplog):
    def unavailable():
        raise psycopg.OperationalError("PRIVATE_DATABASE_ERROR_DETAILS")

    monkeypatch.setattr(repository, "list_jurisdictions", unavailable)
    app, _ = create_app_and_mcp(lambda: PolicyService(repository))
    with TestClient(app) as client:
        response = client.get("/api/v1/service-coverage?as_of=2026-12-03")
    assert response.status_code == 503
    assert "PRIVATE_DATABASE_ERROR_DETAILS" not in response.text
    assert "PRIVATE_DATABASE_ERROR_DETAILS" not in caplog.text
    assert "service_coverage_unavailable" in caplog.text
