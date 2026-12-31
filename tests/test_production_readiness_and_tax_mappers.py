from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from policy_system.check_documents.documents import (
    PreClassifiedDocument,
    map_confirmed_documents_to_case,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def _base_case(consent: bool) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    members = [
        PersonFact(
            person_id="p1",
            age=28,
            is_primary_applicant=True,
            monthly_wages_cents=180_000,
            has_valid_ssn_or_itin_for_tax="ssn",
        )
    ]
    case = DwellingAndCaseFacts(
        jurisdiction="phl",
        as_of_date=date(2026, 11, 29),
        monthly_rent_or_mortgage_cents=95_000,
        irc_7216_consent_signed=consent,
    )
    return members, case


def test_1095a_mapper_respects_irc_7216_consent() -> None:
    repo = SeedSqlMemoryRepository()
    doc = PreClassifiedDocument(
        jurisdiction="phl",
        as_of_date=date(2026, 11, 29),
        document_type="1095-A",
        confidence_bps=9500,
        human_confirmed=True,
        document_effective_date=date(2026, 11, 15),
        f1095a_slcsp_annual_cents=600_000,
        f1095a_aptc_annual_cents=360_000,
    )

    m_no, c_no = _base_case(consent=False)
    res_no = map_confirmed_documents_to_case(repo, m_no, c_no, [doc])
    assert res_no.fti_blocked_from_benefits is True
    assert any("1095-A" in s for s in res_no.applied_record_ids)

    m_yes, c_yes = _base_case(consent=True)
    res_yes = map_confirmed_documents_to_case(repo, m_yes, c_yes, [doc])
    assert res_yes.fti_blocked_from_benefits is False
    assert any("1095-A SLCSP" in n for n in res_yes.pay_conversion_notes)


def test_1098t_mapper_sets_higher_ed_half_time_when_consented() -> None:
    repo = SeedSqlMemoryRepository()
    doc = PreClassifiedDocument(
        jurisdiction="phl",
        as_of_date=date(2026, 11, 29),
        document_type="1098-T",
        confidence_bps=9400,
        human_confirmed=True,
        document_effective_date=date(2026, 11, 15),
        f1098t_half_time_student=True,
        f1098t_payments_received_cents=420_000,
    )

    m_no, c_no = _base_case(consent=False)
    res_no = map_confirmed_documents_to_case(repo, m_no, c_no, [doc])
    assert res_no.fti_blocked_from_benefits is True

    m_yes, c_yes = _base_case(consent=True)
    res_yes = map_confirmed_documents_to_case(repo, m_yes, c_yes, [doc])
    assert res_yes.fti_blocked_from_benefits is False
    assert any("1098-T tuition=$4200.00, half_time=True" in n for n in res_yes.pay_conversion_notes)


def test_13614c_mapper_propagates_intake_cues_when_consented() -> None:
    repo = SeedSqlMemoryRepository()
    doc = PreClassifiedDocument(
        jurisdiction="phl",
        as_of_date=date(2026, 11, 29),
        document_type="13614-C",
        confidence_bps=9700,
        human_confirmed=True,
        document_effective_date=date(2026, 11, 15),
        f13614c_is_student=False,
        f13614c_is_disabled=True,
        f13614c_dependent_care_annual_cents=360_000,
        f13614c_retirement_contribution_cents=120_000,
    )

    m_no, c_no = _base_case(consent=False)
    res_no = map_confirmed_documents_to_case(repo, m_no, c_no, [doc])
    assert res_no.fti_blocked_from_benefits is True

    m_yes, c_yes = _base_case(consent=True)
    res_yes = map_confirmed_documents_to_case(repo, m_yes, c_yes, [doc])
    assert res_yes.fti_blocked_from_benefits is False
    assert any("13614-C intake mapped" in n for n in res_yes.pay_conversion_notes)


def test_documents_ui_submits_1095a_1098t_and_13614c() -> None:
    svc = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: svc)
    client = TestClient(app)

    for doc_type in ("1095-A", "1098-T", "13614-C"):
        resp = client.post(
            "/documents?jurisdiction=phl&as_of=2026-11-29&audience=caseworker",
            data={
                "scenario": "phl_w2_wage_tax_refund",
                "document_type": doc_type,
                "application_stage": "initial",
                "document_effective_date": "2026-11-15",
                "f1095a_slcsp_annual_dollars": "6000.00",
                "f13614c_dependent_care_annual_dollars": "3600.00",
                "f1098t_half_time_student": "1",
                "confidence_bps": "9600",
                "human_confirmed": "1",
                "irc_7216_consent_signed": "1",
            },
        )
        assert resp.status_code == 200
        assert doc_type in resp.text


def test_production_readiness_endpoints_and_deployment_configs() -> None:
    svc = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: svc)
    client = TestClient(app)

    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json()["status"] == "ok"

    rz = client.get("/readyz")
    assert rz.status_code == 200
    assert rz.json()["status"] == "ready"

    for path in ("/screener", "/documents", "/tax-consent", "/api/v1/intake/submission-adapters"):
        r = client.get(path)
        assert r.status_code == 200
        assert r.headers.get("cache-control") == "no-store"

    staff_r = client.get("/staff")
    assert staff_r.status_code in (200, 503)
    assert staff_r.headers.get("cache-control") == "no-store"

    root = Path(__file__).resolve().parent.parent
    assert not (root / "render.yaml").exists()
    cli_txt = (root / "src" / "policy_system" / "web_app" / "cli.py").read_text(encoding="utf-8")
    assert "proxy_headers=True" in cli_txt

    docker_txt = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "HEALTHCHECK" in docker_txt
    assert "/healthz" in docker_txt

    schema_txt = (root / "migrations" / "001_schema.sql").read_text(encoding="utf-8")
    assert "'1098-T'" in schema_txt
    assert "'13614-C'" in schema_txt
