"""Public document check, private pay conversion, ephemeral evaluation and notice drafts.

Ported from GitHub main's tool-access and capability tests. The scan test runs the real local
Tesseract OCR program; nothing is sent to an outside service.
"""

from __future__ import annotations

import io
import shutil
from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from policy_system.check_documents.http_document_check_routes import _scan_slot
from policy_system.connect_software.api_models import EvaluationRequest
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.staff_access import (
    DocumentUploaderPrincipal,
    require_document_uploader,
)


def client(
    repo: SeedSqlMemoryRepository | None = None,
    *,
    authenticated: bool = True,
) -> TestClient:
    service = PolicyService(repo or SeedSqlMemoryRepository(), settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    if authenticated:
        app.dependency_overrides[require_document_uploader] = lambda: DocumentUploaderPrincipal(
            subject="resident-test",
            actor_type="resident",
            organization_id="pa_dhs",
        )
    return TestClient(app)


def household() -> EvaluationRequest:
    return EvaluationRequest(
        members=[
            PersonFact(
                person_id="member-1", age=34, is_primary_applicant=True,
                purchases_and_prepares_together=True, monthly_wages_cents=200_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="child-1", age=8, parent_ids=["member-1"],
                claimed_as_dependent_by="member-1", purchases_and_prepares_together=True,
                monthly_wages_cents=0, monthly_unearned_income_cents=0,
            ),
        ],
        case=DwellingAndCaseFacts(
            jurisdiction="phl", as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=90_000, has_heating_cooling_or_liheap_gt_20=True,
        ),
    )


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract OCR is not installed.")
def test_public_scan_runs_real_local_ocr_and_converts_pay_privately() -> None:
    image = Image.new("RGB", (1600, 500), "white")
    ImageDraw.Draw(image).text(
        (40, 100), "Gross Pay $250.00 Weekly",
        font=ImageFont.load_default(size=80), fill="black",
    )
    data = io.BytesIO()
    image.save(data, format="PNG")
    with client() as http:
        response = http.post(
            "/api/v1/documents/analyze", content=data.getvalue(),
            headers={"Content-Type": "image/png"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["extraction_method"] == "local_ocr"
        assert body["pay_candidate"] == {"gross_pay_cents": 25000, "pay_frequency": "weekly"}
        assert body["confirmation_required"] is True
        assert body["upload_retained"] is False
        assert body["verification_assessment"] is None
        assert not response.cookies
        assert response.headers["Cache-Control"] == "no-store, private"
        conversion = http.post("/api/v1/qc/convert-pay", json={
            "raw_pay_cents": body["pay_candidate"]["gross_pay_cents"],
            "frequency": body["pay_candidate"]["pay_frequency"],
        })
        assert conversion.status_code == 200, conversion.text
        assert conversion.json()["monthly_converted_cents"] == 107500
        assert "raw_pay_cents" not in str(conversion.request.url)
        assert conversion.headers["Cache-Control"] == "no-store, private"
        same = http.get(
            "/api/v1/qc/convert-pay", params={"raw_pay_cents": 25000, "frequency": "weekly"},
        )
        assert same.json()["monthly_converted_cents"] == 107500


def test_public_scan_rejects_invalid_oversized_and_busy_requests_without_caching() -> None:
    with client() as http:
        cases = [
            (b"not an image", {"Content-Type": "image/png"}, 400),
            (b"not a PDF", {"Content-Type": "application/pdf"}, 400),
            (b"arbitrary text", {"Content-Type": "text/plain"}, 415),
            (b"", {"Content-Type": "image/png"}, 400),
            (b"x", {"Content-Type": "image/png", "Content-Length": str(13 * 1024 * 1024)}, 413),
        ]
        for content, headers, status in cases:
            result = http.post("/api/v1/documents/analyze", content=content, headers=headers)
            assert result.status_code == status, (headers, result.text)
            assert result.headers["Cache-Control"] == "no-store, private"
        assert _scan_slot.acquire(blocking=False)
        try:
            busy = http.post(
                "/api/v1/documents/analyze", content=b"x",
                headers={"Content-Type": "image/png"},
            )
            assert busy.status_code == 429
            assert busy.headers["Retry-After"] == "5"
        finally:
            _scan_slot.release()
        for invalid in (
            {"raw_pay_cents": -1, "frequency": "weekly"},
            {"raw_pay_cents": 100, "frequency": "daily"},
        ):
            assert http.post("/api/v1/qc/convert-pay", json=invalid).status_code == 422


def test_public_scan_requires_configured_sign_in() -> None:
    with client(authenticated=False) as http:
        response = http.post(
            "/api/v1/documents/analyze",
            content=b"not read",
            headers={"Content-Type": "image/png"},
        )
        assert response.status_code == 503
        assert response.json()["detail"] == "Sign-in is not configured."


def test_ephemeral_evaluation_and_notice_draft_do_not_add_audit_rows() -> None:
    repo = SeedSqlMemoryRepository()
    before = len(repo.audit_log)
    payload = household().model_dump(mode="json")
    with (
        patch.object(
            repo, "record_audit_event",
            side_effect=AssertionError("Public calculations must not request audit writes"),
        ) as audit_write,
        client(repo) as http,
    ):
        evaluation = http.post("/api/v1/evaluate/ephemeral", json=payload)
        assert evaluation.status_code == 200, evaluation.text
        assert evaluation.json()["audit_event_id"] is None
        assert evaluation.json()["program_cards"]
        assert evaluation.headers["Cache-Control"] == "no-store, private"
        notice = http.post("/api/v1/notices/draft", json={
            "program": "SNAP", "members": payload["members"], "case": payload["case"],
            "language": "bilingual",
        })
        assert notice.status_code == 200, notice.text
        assert notice.json()["notice_status"] == "DRAFT_ONLY_NOT_AN_AGENCY_NOTICE"
        assert notice.json()["citations"]
        assert [version["language"] for version in notice.json()["versions"]] == ["en", "es"]
        unknown = http.post("/api/v1/notices/draft", json={
            "program": "Not a program", "members": payload["members"], "case": payload["case"],
        })
        assert unknown.status_code == 400
        audit_write.assert_not_called()
    assert len(repo.audit_log) == before


def test_audited_evaluation_still_records_its_audit_event(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POLICY_SYSTEM_AUDIT_LOGGING", "1")
    repo = SeedSqlMemoryRepository()
    with client(repo) as http:
        evaluation = http.post("/api/v1/evaluate", json=household().model_dump(mode="json"))
    assert evaluation.status_code == 200, evaluation.text
    assert evaluation.json()["audit_event_id"]
    assert len(repo.audit_log) == 1
