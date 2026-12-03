"""Public build metadata reports the host-provided revision without exposing configuration."""

from __future__ import annotations

from fastapi.testclient import TestClient

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.seed_repository import SeedSqlMemoryRepository


def build_client() -> TestClient:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def test_build_endpoint_reports_render_commit_exactly(monkeypatch) -> None:
    commit = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("RENDER_GIT_COMMIT", commit)

    with build_client() as client:
        response = client.get("/api/build")

    assert response.status_code == 200
    assert response.json() == {"git_commit": commit, "status": "available"}


def test_build_endpoint_explicitly_reports_missing_render_commit(monkeypatch) -> None:
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)

    with build_client() as client:
        response = client.get("/api/build")

    assert response.status_code == 200
    assert response.json() == {"git_commit": None, "status": "unavailable"}
