from __future__ import annotations

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.settings import REPO_ROOT_DIR
from policy_system.stored_records.repository_models import AuditChainVerificationReport
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


class _FixedAuditRepo(SeedSqlMemoryRepository):
    def __init__(self, report: AuditChainVerificationReport) -> None:
        super().__init__()
        self._report = report

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        return self._report


def _home(repo: SeedSqlMemoryRepository | None = None) -> str:
    service = PolicyService(repo if repo is not None else SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    response = TestClient(app).get("/")
    assert response.status_code == 200
    return str(response.text)


def test_home_page_searches_the_rules() -> None:
    page = _home()
    assert 'role="search"' in page and 'action="/navigator"' in page
    assert page.count('action="/navigator"') == 1
    assert 'name="q"' in page and 'for="home-rule-search"' in page


def test_home_page_workspace_buttons_name_each_workspace() -> None:
    repo = SeedSqlMemoryRepository()
    page = _home(repo)
    assert "Open this workspace" not in page
    journeys = repo.read_site_navigation().product_journeys
    assert len(journeys) == 4
    for journey in journeys:
        assert f'href="{journey["path"]}">Open {journey["nav_label"]}</a>' in page


def test_home_page_hides_an_empty_audit_record() -> None:
    assert "Audit record" not in _home()


def test_home_page_hides_audit_record_when_zero_events_even_if_invalid() -> None:
    repo = _FixedAuditRepo(
        AuditChainVerificationReport(
            valid=False,
            checked_events=0,
            fti_events_count=0,
            detail="No audit events.",
        )
    )
    assert "Audit record" not in _home(repo)


def test_home_page_shows_audit_record_when_events_exist() -> None:
    repo = _FixedAuditRepo(
        AuditChainVerificationReport(
            valid=True,
            checked_events=2,
            fti_events_count=0,
            detail="Verified 2 hash-chained audit events.",
        )
    )
    page = _home(repo)
    assert "Audit record" in page
    assert "2 events" in page


def test_no_host_specific_replit_file_is_kept() -> None:
    assert not (REPO_ROOT_DIR / ".replit").exists()
