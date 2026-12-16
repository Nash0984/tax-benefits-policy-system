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

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.security.auth0_sign_in import create_auth0_router, create_auth0_runtime
from policy_system.security.staff_access import (
    StaffPrincipal,
    _principal_from_token,
    auth0_browser_config,
    can_publish_policy,
    issuer_for_routing_only,
    require_staff_principal,
)
from policy_system.settings import PolicySystemSettings

_SERVICE = PolicyService(SeedSqlMemoryRepository(), settings=PolicySystemSettings())


def test_unconfigured_auth0_has_no_browser_credentials() -> None:
    app = FastAPI()
    app.state.auth0_runtime = None
    request = Request({"type": "http", "app": app})
    assert auth0_browser_config(request) == {
        "configured": False, "provider": "Auth0", "login_url": "/auth/login",
    }
    with patch.dict(os.environ, {}, clear=True):
        assert create_auth0_runtime() is None


def test_owner_organization_is_not_required_for_login_and_must_be_an_auth0_id() -> None:
    env = {
        "AUTH0_DOMAIN": "identity.auth0.com",
        "AUTH0_CLIENT_ID": "unit-client",
        "AUTH0_CLIENT_SECRET": "unit-client-secret",
        "SESSION_SECRET": "test-session-secret-not-for-deployment",
        "APP_BASE_URL": "https://app.example.test",
        "AUTH0_AUDIENCE": "https://app.example.test/api",
    }
    with patch.dict(os.environ, env, clear=True):
        assert create_auth0_runtime() is not None
        principal = StaffPrincipal("owner-user", "owner", "org_owner")
        assert not can_publish_policy(principal)
    with patch.dict(os.environ, {"AUTH0_OWNER_ORGANIZATION_ID": "org_owner"}, clear=False):
        assert can_publish_policy(principal)
    with patch.dict(os.environ, {"AUTH0_OWNER_ORGANIZATION_ID": "https://tenant.example/me/"}, clear=False):
        assert not can_publish_policy(principal)


def test_unconfigured_sign_in_explains_setup_without_legacy_token_login() -> None:
    with patch.dict(os.environ, {}, clear=True):
        app, _ = create_app_and_mcp(lambda: _SERVICE)

    with TestClient(app) as client:
        response = client.get("/sign-in")

    assert response.status_code == 200
    assert "Organization sign-in is not set up for this environment." in response.text
    assert 'href="/developer#staff-setup-heading"' in response.text
    assert "Choose where and when" not in response.text
    assert "/sign-in/token" not in response.text
    assert "/sign-in/walkthrough" not in response.text
    assert "Continue to sign in" not in response.text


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
    # Stand in for Auth0's published OIDC discovery document so the test needs no network.
    metadata = {
        "issuer": runtime.issuer,
        "authorization_endpoint": f"{runtime.issuer}authorize",
        "token_endpoint": f"{runtime.issuer}oauth/token",
        "jwks_uri": f"{runtime.issuer}.well-known/jwks.json",
    }
    with (
        patch.object(
            runtime.client.client, "_get_oidc_metadata_cached",
            AsyncMock(return_value=metadata),
        ),
        TestClient(app, base_url="https://app.example.test") as client,
    ):
        response = client.get("/auth/login?returnTo=/staff", follow_redirects=False)
    assert response.status_code == 307
    destination = urlsplit(response.headers["location"])
    assert destination.netloc == "identity.auth0.com"
    params = parse_qs(destination.query)
    assert params["redirect_uri"] == ["https://app.example.test/auth/callback"]
    assert params["audience"] == [runtime.audience]
    assert params["response_type"] == ["code"]
    assert "openid" in params["scope"][0].split()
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
    with patch("policy_system.security.staff_access._jwks_client") as jwks:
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
            "policy_system.security.staff_access._principal_from_token",
            return_value=SimpleNamespace(subject="two"),
        ),
    ):
        with pytest.raises(HTTPException) as error:
            asyncio.run(require_staff_principal(request, Response()))
    assert error.value.status_code == 401


def test_auth_error_replacement_keeps_cookies_and_app_messages(runtime) -> None:
    from fastapi.responses import JSONResponse

    app, _ = create_app_and_mcp(lambda: _SERVICE)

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
    env = {
        "AUTH0_DOMAIN": "identity.auth0.com", "AUTH0_CLIENT_ID": "unit-client",
        "AUTH0_CLIENT_SECRET": "unit-client-secret",
        "SESSION_SECRET": "test-session-secret-not-for-deployment",
        "APP_BASE_URL": "https://app.example.test",
        "AUTH0_AUDIENCE": "https://app.example.test/api",
        "AUTH0_OWNER_ORGANIZATION_ID": "org-owner",
    }
    with patch.dict(os.environ, env, clear=True):
        app, _ = create_app_and_mcp(lambda: _SERVICE)
    assert app.state.auth0_runtime is not None
    with TestClient(app, base_url="https://app.example.test") as client:
        assert client.get("/api/v1/staff/me").status_code == 401
        assert client.get("/api/v1/staff/documents").status_code == 401
        bad = client.get("/api/v1/staff/me", headers={"authorization": "Bearer x"})
        assert bad.status_code == 401


def test_configured_sign_in_and_staff_pages_use_supported_auth0_return_to() -> None:
    env = {
        "AUTH0_DOMAIN": "identity.auth0.com",
        "AUTH0_CLIENT_ID": "unit-client",
        "AUTH0_CLIENT_SECRET": "unit-client-secret",
        "SESSION_SECRET": "test-session-secret-not-for-deployment",
        "APP_BASE_URL": "https://app.example.test",
        "AUTH0_AUDIENCE": "https://app.example.test/api",
        "AUTH0_OWNER_ORGANIZATION_ID": "org-owner",
    }
    with patch.dict(os.environ, env, clear=True):
        app, _ = create_app_and_mcp(lambda: _SERVICE)

    with TestClient(app, base_url="https://app.example.test") as client:
        sign_in = client.get("/sign-in?next=/partners")
        client.cookies.set("policy_oidc_session", "ignored-legacy-cookie")
        staff = client.get("/staff", follow_redirects=False)
        partners = client.get("/partners", follow_redirects=False)

    assert sign_in.status_code == 200
    assert 'href="/auth/login?returnTo=/partners"' in sign_in.text
    assert staff.status_code == 303
    assert staff.headers["location"] == "/auth/login?returnTo=/staff"
    assert partners.status_code == 303
    assert partners.headers["location"] == "/auth/login?returnTo=/partners"


def test_access_log_redacts_only_auth_query_strings() -> None:
    import logging

    from policy_system.security.auth0_sign_in import RedactAuthQueryFilter

    def line(path: str) -> str:
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, "", 0,
            '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", path, "1.1", 200), None,
        )
        assert RedactAuthQueryFilter().filter(record)
        return record.getMessage()

    assert "code=secret" not in line("/auth/callback?code=secret&state=abc")
    assert "/auth/callback?[redacted]" in line("/auth/callback?code=secret&state=abc")
    assert "q=rent" in line("/api/v1/manual/search?q=rent")
    assert "/auth/login " in line("/auth/login")


def test_issuer_for_routing_only_matches_unverified_pyjwt_read() -> None:
    """The routing read gives the same issuer PyJWT read before, without trusting the token."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signed = jwt.encode({"iss": "https://agency.example.auth0.com/", "sub": "a"}, key, algorithm="RS256")
    assert issuer_for_routing_only(signed) == "https://agency.example.auth0.com/"
    assert issuer_for_routing_only(signed) == jwt.decode(signed, options={"verify_signature": False})["iss"]
    no_issuer = jwt.encode({"sub": "a"}, key, algorithm="RS256")
    assert issuer_for_routing_only(no_issuer) is None
    for broken in ("", "abc", "a.b", "a.b.c.d", "!!!.###.$$$", signed.split(".", 1)[1] + ".x"):
        assert issuer_for_routing_only(broken) is None


def test_auth0_role_mapping_and_protected_api_routes() -> None:
    from policy_system.security.staff_access import optional_auth0_staff_principal
    from policy_system.security.staff_principal import oidc_principal_from_staff

    with patch.dict(os.environ, {"AUTH0_OWNER_ORGANIZATION_ID": "org_owner"}, clear=False):
        owner = oidc_principal_from_staff(StaffPrincipal("u1", "owner", "org_owner"))
        assert (owner.role_code, owner.aal_level) == ("platform_admin", "AAL3")
        other_owner = oidc_principal_from_staff(StaffPrincipal("u2", "owner", "org_other"))
        assert (other_owner.role_code, other_owner.aal_level) == ("supervisor", "AAL2")
        assert oidc_principal_from_staff(StaffPrincipal("u3", "caseworker", "org_a")).role_code == "eligibility_worker"
        assert oidc_principal_from_staff(StaffPrincipal("u4", "reviewer", "org_a")).role_code == "qc_reviewer"
        assert oidc_principal_from_staff(StaffPrincipal("u5", "supervisor", "org_a")).role_code == "supervisor"
        assert oidc_principal_from_staff(StaffPrincipal("u6", "partner", "org_a")).role_code == "community_navigator"

        app, _ = create_app_and_mcp(lambda: _SERVICE)
        app.dependency_overrides[optional_auth0_staff_principal] = lambda: StaffPrincipal(
            "rev-1", "reviewer", "org_a"
        )
        with TestClient(app) as client:
            assert client.get("/api/v1/qc/fns380/reviews").status_code == 200
            assert client.post("/api/v1/documents/worker/drain").status_code == 403
            assert client.get("/api/v1/fti/extractions?raw_export=true").status_code == 403

        app.dependency_overrides[optional_auth0_staff_principal] = lambda: StaffPrincipal(
            "own-1", "owner", "org_owner"
        )
        with TestClient(app) as client:
            assert client.post("/api/v1/documents/worker/drain").status_code == 200
            assert client.get("/api/v1/fti/extractions?raw_export=true").status_code == 200
