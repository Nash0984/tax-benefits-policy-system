from __future__ import annotations

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.settings import REPO_ROOT_DIR
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def _home() -> str:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    response = TestClient(app).get("/")
    assert response.status_code == 200
    return str(response.text)


def test_home_page_searches_the_rules() -> None:
    page = _home()
    assert 'role="search"' in page and 'action="/navigator"' in page
    assert 'name="q"' in page and 'for="home-rule-search"' in page


def test_home_page_hides_an_empty_audit_record() -> None:
    assert "Audit record" not in _home()


def test_no_host_specific_replit_file_is_kept() -> None:
    assert not (REPO_ROOT_DIR / ".replit").exists()
