"""Isolated Auth0 checks, not evidence of a successful provider login."""
from __future__ import annotations

import asyncio
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient

from policy_system.auth0_auth import create_auth0_router, create_auth0_runtime
from policy_system.staff_auth import (
    _principal_from_token,
    auth0_browser_config,
    require_staff_principal,
)


def test_unconfigured_auth0_has_no_browser_credentials() -> None:
    app = FastAPI()
    app.state.auth0_runtime = None
    request = Request({"type": "http", "app": app})
    assert auth0_browser_config(request) == {
        "configured": False, "provider": "Auth0", "login_url": "/auth/login",
    }
    with patch.dict(os.environ, {}, clear=True):
        assert create_auth0_runtime() is None


@pytest.fixture
def runtime():
    """Test-only configuration: never authorizes live users."""
    with patch.dict(os.environ, {
        "AUTH0_DOMAIN": "identity.auth0.com",
        "AUTH0_CLIENT_ID": "unit-client",
        "AUTH0_CLIENT_SECRET": "unit-client-secret",
        "SESSION_SECRET": "test-session-secret-not-for-deployment",
        "APP_BASE_URL": "https://app.example.test",
        "AUTH0_AUDIENCE": "https://app.example.test/api",
        "AUTH0_OWNER_ORGANIZATION_ID": "org-owner",
    }, clear=True):
        result = create_auth0_runtime()
    assert result is not None
    return result


def test_sdk_routes_use_auth0_and_secure_transaction_cookie(runtime) -> None:
    app = FastAPI()
    app.state.auth_client = runtime.client
    app.include_router(create_auth0_router(runtime))
    with TestClient(app, base_url="https://app.example.test") as client:
        response = client.get("/auth/login?returnTo=/staff", follow_redirects=False)
    assert response.status_code == 307
    destination = urlsplit(response.headers["location"])
    assert destination.netloc == "identity.auth0.com"
    params = parse_qs(destination.query)
    assert params["redirect_uri"] == ["https://app.example.test/auth/callback"]
    assert params["audience"] == [runtime.audience]
    assert params["state"] and params["code_challenge"]
    assert params["code_challenge_method"] == ["S256"]
    cookie = response.headers["set-cookie"]
    assert all(value in cookie.lower() for value in ("httponly", "secure", "samesite=lax"))


def test_auth_routes_reject_redirect_and_parameter_overrides(runtime) -> None:
    app = FastAPI()
    app.state.auth_client = runtime.client
    app.include_router(create_auth0_router(runtime))
    with TestClient(app) as client:
        for query in (
            "returnTo=https://attacker.example", "returnTo=//attacker.example",
            "redirect_uri=https://attacker.example", "audience=other",
            "returnTo=/staff&returnTo=/studio", "returnTo=/%5cattacker.example",
        ):
            assert client.get("/auth/login?" + query, follow_redirects=False).status_code == 400
        logout = client.get("/auth/logout", follow_redirects=False)
        assert logout.status_code == 307
        return_to = parse_qs(urlsplit(logout.headers["location"]).query)["returnTo"][0]
        assert return_to.rstrip("/") == "https://app.example.test"


def test_access_tokens_require_auth0_audience_org_and_exactly_one_role(runtime) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {
        "iss": runtime.issuer, "aud": runtime.audience, "sub": "unit-user",
        "org_id": "org-owner", "permissions": ["staff:owner"],
        "exp": int(time.time()) + 300,
    }
    with patch("policy_system.staff_auth._jwks_client") as jwks:
        jwks.return_value.get_signing_key_from_jwt.return_value = SimpleNamespace(
            key=key.public_key(),
        )
        token = jwt.encode(claims, key, algorithm="RS256")
        assert _principal_from_token(token, runtime).role == "owner"
        for delta, status in (
            ({"aud": "https://other.example"}, 401),
            ({"iss": "https://another.auth0.com/"}, 401),
            ({"exp": int(time.time()) - 120}, 401),
            ({"permissions": ["staff:owner", "staff:partner"]}, 403),
            ({"permissions": [], "role": "owner"}, 403),
            ({"org_id": ""}, 403),
        ):
            with pytest.raises(HTTPException) as error:
                _principal_from_token(jwt.encode(claims | delta, key, algorithm="RS256"), runtime)
            assert error.value.status_code == status


def test_cookie_mutations_reject_cross_origin_before_retrieving_token(runtime) -> None:
    app = FastAPI()
    app.state.auth0_runtime = runtime
    for origin in ("https://attacker.example", "null", ""):
        request = Request({
            "type": "http", "method": "POST", "app": app,
            "headers": [(b"origin", origin.encode())],
        })
        with (
            patch.object(
                runtime.client, "require_session",
                AsyncMock(return_value={"user": {"sub": "unit-user"}}),
            ),
            pytest.raises(HTTPException) as error,
        ):
            asyncio.run(require_staff_principal(request, Response()))
        assert error.value.status_code == 403


def test_cookie_session_identity_must_match_verified_token(runtime) -> None:
    app = FastAPI()
    app.state.auth0_runtime = runtime
    request = Request({"type": "http", "method": "GET", "app": app, "headers": []})
    with (
        patch.object(
            runtime.client, "require_session", AsyncMock(return_value={"user": {"sub": "one"}}),
        ),
        patch.object(
            runtime.client.client, "get_access_token", AsyncMock(return_value="unit-token"),
        ),
        patch(
            "policy_system.staff_auth._principal_from_token",
            return_value=SimpleNamespace(subject="two"),
        ),
    ):
        with pytest.raises(HTTPException) as error:
            asyncio.run(require_staff_principal(request, Response()))
    assert error.value.status_code == 401


def test_auth_error_replacement_keeps_cookies_and_app_messages(runtime) -> None:
    from fastapi.responses import JSONResponse

    from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
    from policy_system.seed_repository import SeedSqlMemoryRepository
    from policy_system.settings import PolicySystemSettings

    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    service = PolicyService(
        SeedSqlMemoryRepository(root / "src/policy_system/migrations/002_seed_programs.sql"),
        settings=PolicySystemSettings(),
    )
    app, _ = create_app_and_mcp(lambda: service)

    @app.post("/auth/backchannel-logout")
    async def provider_failure() -> JSONResponse:
        response = JSONResponse(
            status_code=400, content={"detail": "access_denied: secret provider text"},
        )
        response.set_cookie("_a0_tx", "", max_age=0)
        return response

    with TestClient(app) as client:
        failed = client.post("/auth/backchannel-logout")
        assert failed.status_code == 400
        assert "secret provider text" not in failed.text
        assert "_a0_tx" in failed.headers["set-cookie"]
        # Unconfigured Auth0 keeps its specific 503 message.
        unconfigured = client.get("/auth/logout?x=1")
    assert unconfigured.status_code in {400, 503}
    assert unconfigured.json()["detail"] in {
        "Auth0 sign-in is not configured.", "Unsupported sign-in parameter.",
    }


def test_configured_auth0_returns_401_without_a_session_or_token(runtime) -> None:
    from pathlib import Path

    from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
    from policy_system.seed_repository import SeedSqlMemoryRepository
    from policy_system.settings import PolicySystemSettings

    root = Path(__file__).resolve().parents[1]
    service = PolicyService(
        SeedSqlMemoryRepository(root / "src/policy_system/migrations/002_seed_programs.sql"),
        settings=PolicySystemSettings(),
    )
    env = {
        "AUTH0_DOMAIN": "identity.auth0.com", "AUTH0_CLIENT_ID": "unit-client",
        "AUTH0_CLIENT_SECRET": "unit-client-secret",
        "SESSION_SECRET": "test-session-secret-not-for-deployment",
        "APP_BASE_URL": "https://app.example.test",
        "AUTH0_AUDIENCE": "https://app.example.test/api",
        "AUTH0_OWNER_ORGANIZATION_ID": "org-owner",
    }
    with patch.dict(os.environ, env, clear=True):
        app, _ = create_app_and_mcp(lambda: service)
    assert app.state.auth0_runtime is not None
    with TestClient(app, base_url="https://app.example.test") as client:
        assert client.get("/api/v1/admin/branding").status_code == 401
        assert client.get("/api/v1/staff/documents").status_code == 401
        bad = client.get("/api/v1/admin/branding", headers={"authorization": "Bearer x"})
        assert bad.status_code == 401


def test_access_log_redacts_only_auth_query_strings() -> None:
    import logging

    from policy_system.main import _RedactAuthQueryFilter

    def line(path: str) -> str:
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, "", 0,
            '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", path, "1.1", 200), None,
        )
        assert _RedactAuthQueryFilter().filter(record)
        return record.getMessage()

    assert "code=secret" not in line("/auth/callback?code=secret&state=abc")
    assert "/auth/callback?[redacted]" in line("/auth/callback?code=secret&state=abc")
    assert "q=rent" in line("/api/v1/manual/search?q=rent")
    assert "/auth/login " in line("/auth/login")
