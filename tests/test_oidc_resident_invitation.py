"""Resident invitation redemption through the existing OIDC callback."""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from policy_system.sign_in_and_access.authentication import OIDCPrincipal
from policy_system.sign_in_and_access.oidc_sign_in import (
    OIDCSessionMiddleware,
    install_oidc_sign_in,
)

_ENV = {
    "OIDC_ISSUER_URL": "https://accounts.google.com",
    "OIDC_CLIENT_ID": "resident-invitation-test-client",
    "OIDC_CLIENT_SECRET": "test-only-client-secret",
    "OIDC_AUDIENCE": "resident-invitation-test-client",
    "APP_BASE_URL": "https://app.example.test",
    "SESSION_SECRET": "test-session-secret-that-is-long-enough",
    "PLATFORM_OWNER_ORGANIZATION_ID": "owner.example.org",
}
_INVITATION_TOKEN = "A" * 43


def _metadata() -> dict[str, object]:
    return {
        "issuer": _ENV["OIDC_ISSUER_URL"],
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_endpoint": "https://oauth2.googleapis.com/token",
        "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
        "id_token_signing_alg_values_supported": ["RS256"],
    }


def _session_middleware(app: FastAPI) -> OIDCSessionMiddleware:
    stack = app.middleware_stack
    while stack is not None and not isinstance(stack, OIDCSessionMiddleware):
        stack = getattr(stack, "app", None)
    assert isinstance(stack, OIDCSessionMiddleware)
    return stack


def test_invitation_login_binds_verified_account_to_invited_agency() -> None:
    class InvitationStore:
        redeemed: dict[str, str] | None = None

        def redeem(self, **kwargs: str) -> str:
            self.redeemed = kwargs
            return "pa_dhs"

    invitation_store = InvitationStore()
    with patch.dict("os.environ", _ENV, clear=True):
        app = FastAPI()
        runtime = install_oidc_sign_in(app, invitation_store)
    assert runtime is not None
    metadata = _metadata()
    runtime.provider.server_metadata.update(metadata)
    now = int(time.time())
    fake_principal = OIDCPrincipal(
        iss=str(_ENV["OIDC_ISSUER_URL"]),
        sub="google-subject-resident",
        aud=str(_ENV["OIDC_CLIENT_ID"]),
        email="resident@example.org",
        email_verified=True,
        agency_id="",
        role_code="applicant",
        aal_level="AAL1",
        amr=["pwd"],
        auth_time=now,
        iat=now,
        exp=now + 300,
        nonce="verified-nonce",
    )
    verifier_options: dict[str, object] = {}

    class Verifier:
        def verify_token(self, _token: str, **kwargs: object) -> OIDCPrincipal:
            verifier_options.update(kwargs)
            return fake_principal

    async def token_verifier(audience: str) -> Verifier:
        assert audience == _ENV["OIDC_CLIENT_ID"]
        return Verifier()

    runtime.token_verifier = token_verifier  # type: ignore[method-assign]
    with (
        patch.object(runtime.provider, "load_server_metadata", AsyncMock(return_value=metadata)),
        patch.object(
            runtime.provider,
            "authorize_access_token",
            AsyncMock(return_value={"id_token": "verified-by-test-verifier"}),
        ),
        TestClient(app, base_url="https://app.example.test") as client,
    ):
        start = client.get(
            f"/auth/login?invite={_INVITATION_TOKEN}&returnTo=%2Fdocuments",
            follow_redirects=False,
        )
        assert start.status_code == 302
        assert "no-store" in start.headers["cache-control"]
        assert start.headers["referrer-policy"] == "no-referrer"
        auth_redirect = urlsplit(start.headers["location"])
        assert auth_redirect.hostname == "accounts.google.com"
        assert _INVITATION_TOKEN not in start.headers["set-cookie"]

        callback = client.get(
            "/auth/callback?code=one-time-code&state=one-time-state",
            follow_redirects=False,
        )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/documents"
        assert verifier_options["allow_unbound_applicant"] is True
        assert invitation_store.redeemed == {
            "token": _INVITATION_TOKEN,
            "verified_email": "resident@example.org",
            "subject": "google-subject-resident",
        }

        cookie = client.cookies.get("policy_oidc_auth_session")
        assert cookie
        session = json.loads(_session_middleware(app).fernet.decrypt(cookie.encode()))
        uploader = session["uploader"]
        assert uploader["actor_type"] == "resident"
        assert uploader["organization_id"] == "pa_dhs"
        assert uploader["subject"] == "google-subject-resident"
        assert "email" not in uploader
        assert "resident_invitation" not in session


def test_invitation_login_rejects_malformed_token_and_unconfigured_store() -> None:
    with patch.dict("os.environ", _ENV, clear=True):
        app = FastAPI()
        install_oidc_sign_in(app, None)
    with TestClient(app, base_url="https://app.example.test") as client:
        assert client.get(f"/auth/login?invite={_INVITATION_TOKEN}").status_code == 503
        assert client.get("/auth/login?invite=bad-token").status_code == 400


def test_invitation_login_does_not_redeem_an_unverified_email() -> None:
    class InvitationStore:
        redeemed = False

        def redeem(self, **_kwargs: str) -> str | None:
            self.redeemed = True
            return "pa_dhs"

    invitation_store = InvitationStore()
    with patch.dict("os.environ", _ENV, clear=True):
        app = FastAPI()
        runtime = install_oidc_sign_in(app, invitation_store)
    assert runtime is not None
    metadata = _metadata()
    now = int(time.time())
    unverified_principal = OIDCPrincipal(
        iss=str(_ENV["OIDC_ISSUER_URL"]),
        sub="google-subject-unverified",
        aud=str(_ENV["OIDC_CLIENT_ID"]),
        email="resident@example.org",
        email_verified=False,
        agency_id="",
        role_code="applicant",
        aal_level="AAL1",
        amr=["pwd"],
        auth_time=now,
        iat=now,
        exp=now + 300,
        nonce="verified-nonce",
    )

    class Verifier:
        def verify_token(self, _token: str, **_kwargs: object) -> OIDCPrincipal:
            return unverified_principal

    async def token_verifier(_audience: str) -> Verifier:
        return Verifier()

    runtime.token_verifier = token_verifier  # type: ignore[method-assign]
    with (
        patch.object(runtime.provider, "load_server_metadata", AsyncMock(return_value=metadata)),
        patch.object(
            runtime.provider,
            "authorize_access_token",
            AsyncMock(return_value={"id_token": "verified-by-test-verifier"}),
        ),
        TestClient(app, base_url="https://app.example.test") as client,
    ):
        start = client.get(
            f"/auth/login?invite={_INVITATION_TOKEN}&returnTo=%2Fdocuments",
            follow_redirects=False,
        )
        assert start.status_code == 302
        callback = client.get(
            "/auth/callback?code=one-time-code&state=one-time-state",
            follow_redirects=False,
        )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/sign-in?error=identity_provider"
        assert invitation_store.redeemed is False
