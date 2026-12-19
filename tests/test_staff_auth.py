"""Isolated provider-neutral OIDC checks; these are not evidence of live sign-in."""

from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.security.authentication import OIDCPrincipal
from policy_system.security.oidc_sign_in import (
    OIDCSessionMiddleware,
    create_oidc_runtime,
    install_oidc_sign_in,
    oidc_browser_config,
)
from policy_system.security.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    issuer_for_routing_only,
)
from policy_system.settings import PolicySystemSettings

_SERVICE = PolicyService(SeedSqlMemoryRepository(), settings=PolicySystemSettings())
_ENV = {
    "OIDC_ISSUER_URL": "https://login.example.test/realms/staff",
    "OIDC_CLIENT_ID": "unit-client",
    "OIDC_CLIENT_SECRET": "unit-client-secret",
    "OIDC_AUDIENCE": "https://app.example.test/api",
    "PLATFORM_OWNER_ORGANIZATION_ID": "owner-org",
    "SESSION_SECRET": "test-session-secret-not-for-deployment",
    "APP_BASE_URL": "https://app.example.test",
}


def _metadata() -> dict[str, object]:
    return {
        "issuer": _ENV["OIDC_ISSUER_URL"],
        "authorization_endpoint": "https://login.example.test/authorize",
        "token_endpoint": "https://login.example.test/token",
        "jwks_uri": "https://keys.example.test/jwks",
        "id_token_signing_alg_values_supported": ["RS256", "none"],
    }


def _session_middleware(app: FastAPI) -> OIDCSessionMiddleware:
    stack = app.middleware_stack
    while stack is not None and not isinstance(stack, OIDCSessionMiddleware):
        stack = getattr(stack, "app", None)
    assert isinstance(stack, OIDCSessionMiddleware)
    return stack


def test_unconfigured_oidc_keeps_staff_sign_in_closed() -> None:
    app = FastAPI()
    app.state.oidc_runtime = None
    request = Request({"type": "http", "app": app})
    assert oidc_browser_config(request) == {
        "configured": False,
        "provider": "Organization identity provider",
        "login_url": "/auth/login",
    }
    with patch.dict(os.environ, {}, clear=True):
        assert create_oidc_runtime() is None


def test_oidc_runtime_accepts_issuer_paths_and_does_not_require_owner_org() -> None:
    env = dict(_ENV)
    env.pop("PLATFORM_OWNER_ORGANIZATION_ID")
    with patch.dict(os.environ, env, clear=True):
        runtime = create_oidc_runtime()
    assert runtime is not None
    assert runtime.issuer == "https://login.example.test/realms/staff"
    assert runtime.owner_organization_id == ""


def test_oidc_login_uses_discovery_pkce_and_encrypted_state_cookie() -> None:
    with patch.dict(os.environ, _ENV, clear=True):
        app = FastAPI()
        runtime = install_oidc_sign_in(app)
    assert runtime is not None
    metadata = _metadata()
    runtime.provider.server_metadata.update(metadata)
    with (
        patch.object(runtime.provider, "load_server_metadata", AsyncMock(return_value=metadata)),
        TestClient(app, base_url="https://app.example.test") as client,
    ):
        response = client.get("/auth/login?returnTo=/staff", follow_redirects=False)

        assert response.status_code == 302
        destination = urlsplit(response.headers["location"])
        assert destination.netloc == "login.example.test"
        params = parse_qs(destination.query)
        assert params["redirect_uri"] == ["https://app.example.test/auth/callback"]
        assert params["response_type"] == ["code"]
        assert params["scope"] == ["openid email"]
        assert params["resource"] == ["https://app.example.test/api"]
        assert json.loads(params["claims"][0]) == {
            "id_token": {
                "amr": {"essential": True},
                "auth_time": {"essential": True},
            },
        }
        assert params["code_challenge_method"] == ["S256"]
        assert params["code_challenge"]
        assert params["nonce"] and params["state"]
        cookie = client.cookies.get("policy_oidc_auth_session")
        assert cookie
        assert params["state"][0] not in cookie
        assert "code_verifier" not in cookie
        assert "httponly" in response.headers["set-cookie"].lower()
        assert "secure" in response.headers["set-cookie"].lower()

        middleware = _session_middleware(app)
        session = json.loads(middleware.fernet.decrypt(cookie.encode()))
        transaction = next(
            value["data"]
            for key, value in session.items()
            if key.startswith("_state_provider_")
        )
        assert transaction["code_verifier"]
        assert session["return_to"] == "/staff"


def test_oidc_auth_input_rejects_external_or_ambiguous_return_paths() -> None:
    with patch.dict(os.environ, _ENV, clear=True):
        app = FastAPI()
        install_oidc_sign_in(app)
    with TestClient(app) as client:
        for query in (
            "returnTo=https://attacker.example",
            "returnTo=//attacker.example",
            "returnTo=/%5cattacker.example",
            "returnTo=/staff&returnTo=/partners",
            "audience=another-provider",
        ):
            assert client.get("/auth/login?" + query).status_code == 400


def test_oidc_callback_stores_only_minimized_verified_staff_claims(monkeypatch) -> None:
    with patch.dict(os.environ, _ENV, clear=True):
        app = FastAPI()
        runtime = install_oidc_sign_in(app)
    assert runtime is not None
    metadata = _metadata()
    runtime.provider.server_metadata.update(metadata)
    now = int(time.time())
    fake_principal = OIDCPrincipal(
        iss=str(_ENV["OIDC_ISSUER_URL"]),
        sub="owner-user",
        aud=str(_ENV["OIDC_CLIENT_ID"]),
        agency_id="owner-org",
        role_code="owner",
        aal_level="AAL3",
        amr=["fido2_hw"],
        auth_time=now - 60,
        iat=now - 60,
        exp=now + 300,
        nonce="nonce",
    )

    async def verified_token(audience: str):
        assert audience == _ENV["OIDC_CLIENT_ID"]
        return SimpleNamespace(
            verify_token=lambda _token, **_kwargs: fake_principal,
        )

    monkeypatch.setattr(runtime, "token_verifier", verified_token)
    with (
        patch.object(runtime.provider, "load_server_metadata", AsyncMock(return_value=metadata)),
        patch.object(
            runtime.provider, "authorize_access_token",
            AsyncMock(return_value={"id_token": "verified-by-authlib"}),
        ),
        TestClient(app, base_url="https://app.example.test") as client,
    ):
        start = client.get("/auth/login?returnTo=/staff", follow_redirects=False)
        assert start.status_code == 302
        callback = client.get(
            "/auth/callback?code=one-time-code&state=one-time-state",
            follow_redirects=False,
        )

        assert callback.status_code == 303
        assert callback.headers["location"] == "/staff"
        cookie = client.cookies.get("policy_oidc_auth_session")
        assert cookie
        session = json.loads(_session_middleware(app).fernet.decrypt(cookie.encode()))
        staff = session["staff"]
        assert {k: v for k, v in staff.items() if k != "expires_at"} == {
            "subject": "owner-user",
            "role": "owner",
            "organization_id": "owner-org",
            "aal_level": "AAL3",
            "amr": ["fido2_hw"],
            "auth_time": now - 60,
        }
        assert now < staff["expires_at"] <= now + 8 * 60 * 60 + 5
        assert "id_token" not in staff
        assert "email" not in staff


def test_oidc_owner_gate_requires_configured_org_and_aal2_or_higher() -> None:
    owner_aal3 = StaffPrincipal("owner", "owner", "owner-org", aal_level="AAL3")
    owner_aal2 = StaffPrincipal("owner", "owner", "owner-org", aal_level="AAL2")
    with patch.dict(os.environ, {"PLATFORM_OWNER_ORGANIZATION_ID": "owner-org"}, clear=False):
        assert can_publish_policy(owner_aal3)
        assert can_publish_policy(owner_aal2)
        assert not can_publish_policy(
            StaffPrincipal("owner", "owner", "owner-org", aal_level="AAL1")
        )
        assert not can_publish_policy(StaffPrincipal("owner", "owner", "agency-org", aal_level="AAL3"))


def test_unverified_bearer_tokens_and_missing_sessions_fail_closed() -> None:
    with patch.dict(os.environ, _ENV, clear=True):
        app, _ = create_app_and_mcp(lambda: _SERVICE)
    assert app.state.oidc_runtime is not None
    with TestClient(app, base_url="https://app.example.test") as client:
        assert client.get("/api/v1/staff/me").status_code == 401
        assert client.get("/api/v1/staff/documents").status_code == 401
        assert client.get(
            "/api/v1/staff/me",
            headers={"authorization": "Bearer not-a-jwt"},
        ).status_code == 401


def test_issuer_routing_only_never_trusts_malformed_tokens() -> None:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signed = jwt.encode(
        {"iss": "https://agency.example.test/oidc", "sub": "a"},
        key,
        algorithm="RS256",
    )
    assert issuer_for_routing_only(signed) == "https://agency.example.test/oidc"
    assert issuer_for_routing_only("") is None
    assert issuer_for_routing_only("a.b.c.d") is None


def test_protected_routes_keep_role_and_owner_gates() -> None:
    from policy_system.security.staff_access import require_staff_principal

    with patch.dict(os.environ, {"PLATFORM_OWNER_ORGANIZATION_ID": "owner-org"}, clear=False):
        app, _ = create_app_and_mcp(lambda: _SERVICE)
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "reviewer-1", "reviewer", "agency-a", aal_level="AAL2",
        )
        with TestClient(app) as client:
            assert client.get("/api/v1/qc/fns380/reviews").status_code == 200
            assert client.post("/api/v1/documents/worker/drain").status_code == 403
            assert client.get("/api/v1/fti/extractions?raw_export=true").status_code == 403

        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "owner-1", "owner", "owner-org", aal_level="AAL3",
        )
        with TestClient(app) as client:
            assert client.post("/api/v1/documents/worker/drain").status_code == 200
            assert client.get("/api/v1/fti/extractions?raw_export=true").status_code == 200


def test_workspace_owner_and_staff_bindings_resolve_google_style_id_tokens() -> None:
    import pytest
    from cryptography.hazmat.primitives.asymmetric import ec
    from fastapi import HTTPException

    from policy_system.security.authentication import (
        OIDCTokenVerifier,
        export_ec_p256_public_jwk,
        sign_oidc_jwt,
    )
    from policy_system.security.staff_principal import staff_principal_from_oidc

    private_key = ec.generate_private_key(ec.SECP256R1())
    issuer = "https://accounts.google.com"
    client_id = "google-web-client-id.apps.googleusercontent.com"
    verifier = OIDCTokenVerifier(
        expected_issuer=issuer,
        expected_audience=client_id,
        jwks_keys=[export_ec_p256_public_jwk(private_key.public_key(), "g-key")],
    )
    now = int(time.time())

    def mint(**extra: object) -> str:
        claims: dict[str, object] = {
            "iss": issuer,
            "sub": "110169484474386276334",
            "aud": client_id,
            "iat": now - 10,
            "exp": now + 600,
            "nonce": f"n-{time.time_ns()}",
        }
        claims.update(extra)
        return sign_oidc_jwt(claims, private_key, kid="g-key", alg="ES256")

    env = {
        "PLATFORM_OWNER_ORGANIZATION_ID": "example.org",
        "PLATFORM_OWNER_EMAIL": "owner@example.org",
        "OIDC_STAFF_ROLE_BINDINGS": json.dumps({
            "reviewer@example.org": {"agency_id": "example.org", "role_code": "qc_reviewer"},
        }),
    }
    with patch.dict(os.environ, env, clear=False):
        owner_jwt = mint(
            email="owner@example.org",
            email_verified=True,
            hd="example.org",
            amr=["mfa"],
            auth_time=now - 10,
        )
        owner_oidc = verifier.verify_token(owner_jwt)
        owner_staff = staff_principal_from_oidc(owner_oidc)
        assert owner_staff.role == "owner"
        assert owner_staff.organization_id == "example.org"
        assert owner_staff.aal_level == "AAL2"
        assert can_publish_policy(owner_staff)

        reviewer_jwt = mint(
            sub="110169484474386276335",
            email="reviewer@example.org",
            email_verified=True,
            hd="example.org",
            amr=["mfa"],
            auth_time=now - 10,
        )
        reviewer_staff = staff_principal_from_oidc(verifier.verify_token(reviewer_jwt))
        assert reviewer_staff.role == "reviewer"
        assert reviewer_staff.organization_id == "example.org"
        assert reviewer_staff.aal_level == "AAL2"

        # Personal Gmail (no hd), wrong domain, and unverified email must all fail closed.
        for bad_claims in (
            {"email": "owner@example.org", "email_verified": True},
            {"email": "owner@example.org", "email_verified": True, "hd": "other.org"},
            {"email": "owner@example.org", "email_verified": False, "hd": "example.org"},
            {"email": "stranger@example.org", "email_verified": True, "hd": "example.org"},
        ):
            with pytest.raises(PermissionError):
                verifier.verify_token(mint(**bad_claims))

    # Without token MFA evidence, Owner fails closed at AAL1.
    no_mfa_env = {
        "PLATFORM_OWNER_ORGANIZATION_ID": "example.org",
        "PLATFORM_OWNER_EMAIL": "owner@example.org",
    }
    with patch.dict(os.environ, no_mfa_env, clear=False):
        no_mfa_oidc = verifier.verify_token(
            mint(email="owner@example.org", email_verified=True, hd="example.org")
        )
        assert no_mfa_oidc.aal_level == "AAL1"
        with pytest.raises(HTTPException) as exc:
            staff_principal_from_oidc(no_mfa_oidc)
        assert exc.value.status_code == 403

        # With RFC 8176 amr=["mfa"], AAL2 is derived directly from the token.
        mfa_oidc = verifier.verify_token(
            mint(
                email="owner@example.org",
                email_verified=True,
                hd="example.org",
                amr=["mfa"],
                auth_time=now - 10,
            )
        )
        assert mfa_oidc.aal_level == "AAL2"
        assert staff_principal_from_oidc(mfa_oidc).role == "owner"

        with pytest.raises(PermissionError, match="auth_time"):
            verifier.verify_token(
                mint(
                    email="owner@example.org",
                    email_verified=True,
                    hd="example.org",
                    amr=["mfa"],
                )
            )


def test_oidc_login_omits_resource_param_when_audience_matches_client_id() -> None:
    env = dict(_ENV)
    env["OIDC_AUDIENCE"] = env["OIDC_CLIENT_ID"]
    env["PLATFORM_OWNER_ORGANIZATION_ID"] = "example.org"
    with patch.dict(os.environ, env, clear=True):
        app = FastAPI()
        runtime = install_oidc_sign_in(app)
    assert runtime is not None
    metadata = _metadata()
    runtime.provider.server_metadata.update(metadata)
    with (
        patch.object(runtime.provider, "load_server_metadata", AsyncMock(return_value=metadata)),
        TestClient(app, base_url="https://app.example.test") as client,
    ):
        response = client.get("/auth/login?returnTo=/staff", follow_redirects=False)
        assert response.status_code == 302
        params = parse_qs(urlsplit(response.headers["location"]).query)
        assert "resource" not in params
        assert params["scope"] == ["openid email"]


def test_oidc_callback_accepts_google_redirect_params_and_rejects_unknown_params() -> None:
    with patch.dict(os.environ, _ENV, clear=True):
        app = FastAPI()
        runtime = install_oidc_sign_in(app)
    assert runtime is not None
    with TestClient(app, base_url="https://app.example.test") as client:
        # Google sends scope, authuser, hd, prompt, and iss alongside code & state.
        # Without a matching session state cookie, Authlib rejects the exchange and redirects
        # cleanly rather than failing early with HTTP 400 on parameter validation.
        google_redirect = client.get(
            "/auth/callback?state=s1&code=c1&scope=email+openid&authuser=0&hd=example.org&prompt=none&iss=https%3A%2F%2Faccounts.google.com",
            follow_redirects=False,
        )
        assert google_redirect.status_code == 303
        assert google_redirect.headers["location"] == "/sign-in?error=identity_provider"

        # Unknown parameters must still be rejected with HTTP 400.
        injected = client.get(
            "/auth/callback?state=s1&code=c1&unexpected=1",
            follow_redirects=False,
        )
        assert injected.status_code == 400


def test_workspace_policy_assurance_rates_google_sign_in_aal2_only_when_declared() -> None:
    import pytest
    from cryptography.hazmat.primitives.asymmetric import ec

    from policy_system.security.authentication import (
        OIDCTokenVerifier,
        export_ec_p256_public_jwk,
        sign_oidc_jwt,
    )
    from policy_system.security.claim_bindings import workspace_2sv_enforced
    from policy_system.security.staff_principal import staff_principal_from_oidc

    private_key = ec.generate_private_key(ec.SECP256R1())
    issuer = "https://accounts.google.com"
    client_id = "google-web-client-id.apps.googleusercontent.com"
    verifier = OIDCTokenVerifier(
        expected_issuer=issuer,
        expected_audience=client_id,
        jwks_keys=[export_ec_p256_public_jwk(private_key.public_key(), "g-key")],
    )
    now = int(time.time())

    def mint(**extra: object) -> str:
        claims: dict[str, object] = {
            "iss": issuer,
            "sub": "110169484474386276334",
            "aud": client_id,
            "iat": now - 10,
            "exp": now + 600,
            "nonce": f"n-{time.time_ns()}",
            "email": "owner@example.org",
            "email_verified": True,
            "hd": "example.org",
        }
        claims.update(extra)
        return sign_oidc_jwt(claims, private_key, kid="g-key", alg="ES256")

    base_env = {
        "PLATFORM_OWNER_ORGANIZATION_ID": "example.org",
        "PLATFORM_OWNER_EMAIL": "owner@example.org",
    }
    # Google sends no amr, acr or auth_time. Without the policy setting, sign-in stays AAL1.
    with patch.dict(os.environ, base_env, clear=False):
        os.environ.pop("OIDC_WORKSPACE_2SV_DOMAINS", None)
        assert verifier.verify_token(mint()).aal_level == "AAL1"

    declared = {**base_env, "OIDC_WORKSPACE_2SV_DOMAINS": "Example.org, other.org"}
    with patch.dict(os.environ, declared, clear=False):
        policy_oidc = verifier.verify_token(mint())
        assert policy_oidc.aal_level == "AAL2"
        assert policy_oidc.amr == ["mfa", "workspace_policy"]
        assert staff_principal_from_oidc(policy_oidc).role == "owner"

        # Real token evidence always wins over the declared policy.
        assert verifier.verify_token(mint(amr=["pwd"])).aal_level == "AAL1"
        with pytest.raises(PermissionError, match="AAL"):
            verifier.verify_token(mint(acr="AAL9"))

    with patch.dict(os.environ, declared, clear=False):
        google = {"iss": issuer, "email_verified": True, "hd": "example.org"}
        assert workspace_2sv_enforced(google) is True
        # Unverified email, an unlisted or missing hosted domain, or a non-Google issuer: no uplift.
        for weaker in (
            {"email_verified": False},
            {"hd": "unlisted.org"},
            {"hd": ""},
            {"iss": "https://idp.example.com"},
        ):
            assert workspace_2sv_enforced({**google, **weaker}) is False
