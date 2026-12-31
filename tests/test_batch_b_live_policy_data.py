"""Regression tests for Batch B live policy data and corpus accuracy fixes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

from policy_system.decide_eligibility.rules.staleness import (
    _load_pending_publications,
    audit_sql_parameter_windows,
)
from policy_system.screen_a_household.official_next_steps import VERIFIED_REFERRALS
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def test_california_medi_cal_cchip_chapter_reflects_statewide_and_county_limits() -> None:
    repo = SeedSqlMemoryRepository()
    chapter = repo.get_chapter_by_slug("ca-medi-cal-kids", date(2026, 12, 7), "ca")
    assert chapter is not None
    assert "266% FPL statewide" in chapter.title
    assert "322% CCHIP" in chapter.title
    assert "266% FPL statewide" in chapter.public_summary
    assert "322% FPL in San Francisco, San Mateo, and Santa Clara counties" in chapter.public_summary


def test_pfml_and_ui_chapters_match_live_parameters() -> None:
    repo = SeedSqlMemoryRepository()
    ca_pfml = repo.get_chapter_by_slug("ca-paid-family-and-medical-leave-and-tdi", date(2026, 12, 7), "ca")
    assert ca_pfml is not None
    assert "$1,681" in ca_pfml.public_summary
    assert "$1,765" in ca_pfml.public_summary

    dc_pfml = repo.get_chapter_by_slug("dc-paid-family-and-medical-leave-and-tdi", date(2026, 12, 7), "dc")
    assert dc_pfml is not None
    assert "$1,100" in dc_pfml.public_summary

    pa_ui = repo.get_chapter_by_slug("pa-ui-monetary-base-period", date(2026, 12, 7), "pa")
    assert pa_ui is not None
    assert "$2,718" in pa_ui.public_summary
    assert "$3,400" not in pa_ui.public_summary

    me_pfml_bp = repo.get_chapter_by_slug("me-pfml-base-period-monetary", date(2026, 12, 7), "me")
    assert me_pfml_bp is not None
    assert "$7,194" in me_pfml_bp.public_summary
    assert "$6,000" not in me_pfml_bp.public_summary


def test_nyc_general_referral_points_to_access_hra() -> None:
    nyc_refs = [r for r in VERIFIED_REFERRALS if r["jurisdiction"] == "nyc" and r["program"] == "*"]
    assert len(nyc_refs) == 1
    assert nyc_refs[0]["title"] == "NYC ACCESS HRA"
    assert nyc_refs[0]["url"] == "https://a069-access.nyc.gov/"


def test_pending_publications_loader_supports_seed_and_postgres_checkout() -> None:
    repo = SeedSqlMemoryRepository()
    report = audit_sql_parameter_windows(repo, date(2026, 12, 7))
    assert report.pending_agency_publication_count == 2

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str) -> None:
            assert "pending_agency_publications" in sql

        def fetchall(self) -> list[dict[str, Any]]:
            return [
                {
                    "publication_id": "pend-test",
                    "jurisdiction_code": "us",
                    "param_key": "vita_schedule_c_expense_cap",
                    "dimension": "default",
                    "pending_from": "2027-01-01",
                    "expected_release_window": "Early 2027",
                    "governing_citation": "IRS Pub 4012",
                    "agency_source_url": "https://www.irs.gov/pub/irs-pdf/p4012.pdf",
                }
            ]

    class _FakeConn:
        def cursor(self, **kwargs: Any) -> _FakeCursor:
            return _FakeCursor()

    class _FakePgRepo:
        @contextmanager
        def _checkout(self) -> Iterator[_FakeConn]:
            yield _FakeConn()

    loaded = _load_pending_publications(_FakePgRepo())  # type: ignore[arg-type]
    assert len(loaded) == 1
    assert loaded[0]["publication_id"] == "pend-test"
