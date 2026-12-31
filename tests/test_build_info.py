"""Public build metadata reports the host-provided revision without exposing configuration."""

from __future__ import annotations

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def build_client() -> TestClient:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def test_build_endpoint_reports_vercel_commit_exactly(monkeypatch) -> None:
    commit = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", commit)

    with build_client() as client:
        response = client.get("/api/build")

    assert response.status_code == 200
    assert response.json() == {"git_commit": commit, "status": "available"}


def test_build_endpoint_reports_railway_commit_exactly(monkeypatch) -> None:
    commit = "fedcba9876543210fedcba9876543210fedcba98"
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA", raising=False)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", commit)

    with build_client() as client:
        response = client.get("/api/build")

    assert response.status_code == 200
    assert response.json() == {"git_commit": commit, "status": "available"}


def test_build_endpoint_prefers_vercel_commit_when_both_are_set(monkeypatch) -> None:
    vercel_commit = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", vercel_commit)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "fedcba9876543210fedcba9876543210fedcba98")

    with build_client() as client:
        response = client.get("/api/build")

    assert response.json() == {"git_commit": vercel_commit, "status": "available"}


def test_build_endpoint_explicitly_reports_missing_commit(monkeypatch) -> None:
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("RAILWAY_GIT_COMMIT_SHA", raising=False)

    with build_client() as client:
        response = client.get("/api/build")

    assert response.status_code == 200
    assert response.json() == {"git_commit": None, "status": "unavailable"}


def test_build_endpoint_ignores_the_retired_render_variable(monkeypatch) -> None:
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("RAILWAY_GIT_COMMIT_SHA", raising=False)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "0123456789abcdef0123456789abcdef01234567")

    with build_client() as client:
        response = client.get("/api/build")

    assert response.json() == {"git_commit": None, "status": "unavailable"}
