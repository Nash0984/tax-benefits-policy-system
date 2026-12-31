"""Provider-neutral OIDC Authorization Code + PKCE sign-in for staff."""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import cast
from urllib.parse import urlsplit

from authlib.integrations.starlette_client import OAuth, OAuthError
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from policy_system.sign_in_and_access.authentication import (
    AAL1_MAX_SESSION_SECONDS,
    AAL2_ADMIN_MAX_SESSION_SECONDS,
    AAL2_STAFF_MAX_SESSION_SECONDS,
    AAL3_MAX_SESSION_SECONDS,
    OIDCTokenVerifier,
)
from policy_system.work_a_case.resident_invitations import ResidentInvitationStore

SESSION_COOKIE = "policy_oidc_auth_session"
SESSION_COOKIE_MAX_AGE = 8 * 60 * 60
MAX_SESSION_COOKIE_BYTES = 12_000
_ALLOWED_ID_TOKEN_ALGORITHMS = frozenset({"RS256", "ES256"})
_INVITATION_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
_LOGGER = logging.getLogger(__name__)

# Authlib logs the PKCE verifier at DEBUG in one helper; never allow that secret into logs.
logging.getLogger("authlib.integrations.base_client.sync_app").setLevel(logging.WARNING)


def _https_url(value: str, setting: str, *, allow_path: bool) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or (not allow_path and parts.path not in {"", "/"})
    ):
        raise ValueError(f"{setting} must be an HTTPS URL without credentials, query, or fragment.")
    return value


def _discovery_url(issuer: str) -> str:
    return f"{issuer.rstrip('/')}/.well-known/openid-configuration"


@dataclass
class OIDCRuntime:
    provider: object
    issuer: str
    audience: str
    client_id: str
    client_secret: str
    app_base_url: str
    owner_organization_id: str
    session_secret: str = field(repr=False)
    _metadata: dict[str, object] | None = field(default=None, init=False, repr=False)
    _token_verifiers: dict[str, OIDCTokenVerifier] = field(
        default_factory=dict, init=False, repr=False,
    )

    async def load_metadata(self, *, force_refresh: bool = False) -> dict[str, object]:
        if self._metadata is not None and not force_refresh:
            return self._metadata
        metadata = await self.provider.load_server_metadata()  # type: ignore[attr-defined]
        if not isinstance(metadata, dict) or metadata.get("issuer") != self.issuer:
            raise ValueError("OIDC discovery issuer does not match the configured issuer.")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            endpoint = metadata.get(key)
            if not isinstance(endpoint, str):
                raise ValueError(f"OIDC discovery is missing {key}.")
            _https_url(endpoint, f"OIDC {key}", allow_path=True)
        algorithms = metadata.get("id_token_signing_alg_values_supported", ["RS256"])
        if not isinstance(algorithms, list):
            raise ValueError("OIDC signing algorithms are malformed.")
        accepted = [value for value in algorithms if value in _ALLOWED_ID_TOKEN_ALGORITHMS]
        if not accepted:
            raise ValueError("The identity provider offers no supported ID-token signing algorithm.")
        metadata["id_token_signing_alg_values_supported"] = accepted
        self._metadata = metadata
        return metadata

    async def token_verifier(self, audience: str) -> OIDCTokenVerifier:
        if audience not in self._token_verifiers:
            metadata = self._metadata or await self.load_metadata()
            jwks_uri = metadata.get("jwks_uri")
            if not isinstance(jwks_uri, str):
                raise ValueError("OIDC discovery is missing jwks_uri.")
            self._token_verifiers[audience] = OIDCTokenVerifier(
                expected_issuer=self.issuer,
                expected_audience=audience,
                jwks_url=jwks_uri,
            )
        return self._token_verifiers[audience]


def create_oidc_runtime() -> OIDCRuntime | None:
    """Build the generic OIDC client from settings; missing settings keep sign-in closed."""
    issuer = os.environ.get("OIDC_ISSUER_URL", "").strip()
    client_id = os.environ.get("OIDC_CLIENT_ID", "").strip()
    client_secret = os.environ.get("OIDC_CLIENT_SECRET", "").strip()
    session_secret = os.environ.get("SESSION_SECRET", "").strip()
    app_base_url = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
    audience = os.environ.get("OIDC_AUDIENCE", "").strip()
    owner_organization_id = os.environ.get("PLATFORM_OWNER_ORGANIZATION_ID", "").strip()
    if not all((issuer, client_id, client_secret, session_secret, app_base_url, audience)):
        return None

    issuer = _https_url(issuer, "OIDC_ISSUER_URL", allow_path=True)
    app_base_url = _https_url(app_base_url, "APP_BASE_URL", allow_path=False)
    if len(session_secret) < 32:
        raise ValueError("SESSION_SECRET must contain at least 32 characters.")
    if owner_organization_id and not re.fullmatch(r"[A-Za-z0-9.:_-]{1,128}", owner_organization_id):
        raise ValueError("PLATFORM_OWNER_ORGANIZATION_ID has an invalid format.")

    oauth = OAuth()
    oauth.register(
        name="provider",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url=_discovery_url(issuer),
        client_kwargs={"scope": "openid email", "code_challenge_method": "S256"},
    )
    provider = oauth.create_client("provider")
    if provider is None:
        raise RuntimeError("Could not initialize the configured OIDC provider.")
    return OIDCRuntime(
        provider=provider,
        issuer=issuer,
        audience=audience,
        client_id=client_id,
        client_secret=client_secret,
        app_base_url=app_base_url,
        owner_organization_id=owner_organization_id,
        session_secret=session_secret,
    )


class OIDCSessionMiddleware:
    """Encrypts Authlib's short-lived login state and the minimized staff session."""

    def __init__(self, app: ASGIApp, secret: str) -> None:
        self.app = app
        key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"policy-system-oidc-session-v1",
            info=b"encrypted-cookie",
        ).derive(secret.encode("utf-8"))
        self.fernet = Fernet(base64.urlsafe_b64encode(key))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        cookie_header = Headers(scope=scope).get("cookie", "")
        raw_cookie = ""
        for part in cookie_header.split(";"):
            key, separator, value = part.strip().partition("=")
            if separator and key == SESSION_COOKIE:
                raw_cookie = value
                break
        session: dict[str, object] = {}
        if raw_cookie and len(raw_cookie) <= MAX_SESSION_COOKIE_BYTES:
            with contextlib.suppress(InvalidToken, ValueError, UnicodeDecodeError, json.JSONDecodeError):
                decoded = self.fernet.decrypt(
                    raw_cookie.encode("ascii"), ttl=SESSION_COOKIE_MAX_AGE,
                )
                loaded = json.loads(decoded)
                if isinstance(loaded, dict):
                    session = loaded
        scope["session"] = session

        async def send_with_encrypted_session(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if session:
                    payload = json.dumps(session, separators=(",", ":"), sort_keys=True).encode()
                    value = self.fernet.encrypt(payload).decode("ascii")
                    headers.append(
                        "set-cookie",
                        f"{SESSION_COOKIE}={value}; Path=/; Max-Age={SESSION_COOKIE_MAX_AGE}; "
                        "HttpOnly; Secure; SameSite=Lax",
                    )
                elif raw_cookie:
                    headers.append(
                        "set-cookie",
                        f"{SESSION_COOKIE}=; Path=/; Max-Age=0; "
                        "HttpOnly; Secure; SameSite=Lax",
                    )
            await send(message)

        await self.app(scope, receive, send_with_encrypted_session)


_SAFE_AUTH_MESSAGES = frozenset({
    "Sign-in is not configured.",
    "Resident invitations are not available.",
    "Unsupported sign-in parameter.",
    "Duplicate sign-in parameter.",
    "This invitation link is not valid.",
    "Return address must be an application path.",
    "Unsupported sign-in prompt.",
})
_GENERIC_AUTH_ERROR = "Sign-in could not be completed. Start again or contact the service administrator."
_AUTH_ERROR_PATHS = frozenset({"/auth/callback", "/auth/logout"})


def _safe_return_to(value: str) -> str:
    if (
        len(value) > 2048
        or
        not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(char) < 32 for char in value)
    ):
        raise HTTPException(status_code=400, detail="Return address must be an application path.")
    return value


def _validate_query(request: Request, allowed: set[str]) -> None:
    if any(key not in allowed for key in request.query_params):
        raise HTTPException(status_code=400, detail="Unsupported sign-in parameter.")
    if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise HTTPException(status_code=400, detail="Duplicate sign-in parameter.")


_ALLOWED_CALLBACK_PARAMS: frozenset[str] = frozenset({
    "code",
    "state",
    "error",
    "error_description",
    "error_uri",
    "iss",
    "scope",
    "authuser",
    "hd",
    "prompt",
    "session_state",
})


def _classify_callback_failure(exc: Exception) -> str:
    """Return a safe, secret-free diagnostic code for server logs."""
    if isinstance(exc, OAuthError):
        return f"oauth_error:{exc.error or 'unknown'}"
    if isinstance(exc, HTTPException):
        return f"staff_gate_http_{exc.status_code}"
    if isinstance(exc, PermissionError):
        msg = str(exc).lower()
        if "auth_time" in msg:
            return "missing_auth_time"
        if "session age" in msg:
            return "session_age_exceeded"
        if "inactivity" in msg:
            return "session_idle_exceeded"
        if "agency_id" in msg:
            return "missing_agency_binding"
        if "issuer" in msg:
            return "issuer_mismatch"
        if "audience" in msg:
            return "audience_mismatch"
        if "nonce" in msg:
            return "nonce_invalid"
        if "expired" in msg:
            return "token_expired"
        if "aal2" in msg or "aal3" in msg or "acr" in msg:
            return "assurance_level_rejected"
        return "token_permission_error"
    return type(exc).__name__


def create_oidc_router(
    runtime: OIDCRuntime | None,
    invitation_store: ResidentInvitationStore | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.get("/auth/login")
    async def login(request: Request) -> Response:
        if runtime is None:
            raise HTTPException(status_code=503, detail="Sign-in is not configured.")
        _validate_query(request, {"returnTo", "prompt", "invite"})
        return_to = _safe_return_to(request.query_params.get("returnTo", "/"))
        prompt = request.query_params.get("prompt")
        invitation_token = request.query_params.get("invite")
        if invitation_token is not None:
            if not _INVITATION_TOKEN_PATTERN.fullmatch(invitation_token):
                raise HTTPException(status_code=400, detail="This invitation link is not valid.")
            if invitation_store is None:
                raise HTTPException(status_code=503, detail="Resident invitations are not available.")
        if prompt and prompt not in {"login", "select_account"}:
            raise HTTPException(status_code=400, detail="Unsupported sign-in prompt.")
        try:
            await runtime.load_metadata()
            request.session["return_to"] = return_to
            if invitation_token is not None:
                request.session["resident_invitation"] = invitation_token
            else:
                request.session.pop("resident_invitation", None)
            redirect_params: dict[str, str] = {}
            if runtime.audience and runtime.audience != runtime.client_id:
                redirect_params["resource"] = runtime.audience
            if prompt:
                redirect_params["prompt"] = prompt
            redirect_params["claims"] = json.dumps(
                {
                    "id_token": {
                        "amr": {"essential": True},
                        "auth_time": {"essential": True},
                    },
                },
                separators=(",", ":"),
            )
            return cast(
                Response,
                await runtime.provider.authorize_redirect(  # type: ignore[attr-defined]
                    request,
                    f"{runtime.app_base_url}/auth/callback",
                    **redirect_params,
                ),
            )
        except Exception as exc:
            _LOGGER.warning("OIDC sign-in could not start (%s).", type(exc).__name__)
            raise HTTPException(
                status_code=503,
                detail="The identity provider is temporarily unavailable.",
            ) from exc

    @router.get("/auth/callback")
    async def callback(request: Request) -> Response:
        if runtime is None:
            raise HTTPException(status_code=503, detail="Sign-in is not configured.")
        _validate_query(request, set(_ALLOWED_CALLBACK_PARAMS))
        return_to = request.session.get("return_to", "/")
        invitation_token = request.session.get("resident_invitation")
        try:
            if request.query_params.get("error"):
                raise OAuthError(
                    error=request.query_params.get("error"),
                    description="The identity provider did not complete sign-in.",
                )
            token = await runtime.provider.authorize_access_token(request)  # type: ignore[attr-defined]
            id_token = token.get("id_token") if isinstance(token, dict) else None
            if not isinstance(id_token, str) or not id_token:
                raise ValueError("OIDC response did not include an ID token.")
            verified = await runtime.token_verifier(runtime.client_id)
            principal = await run_in_threadpool(
                verified.verify_token,
                id_token,
                enforce_nonce_single_use=True,
                allow_unbound_applicant=isinstance(invitation_token, str),
            )
            if invitation_token is not None:
                if (
                    not isinstance(invitation_token, str)
                    or invitation_store is None
                    or principal.role_code != "applicant"
                    or not principal.email_verified
                    or not principal.email
                ):
                    raise PermissionError("A verified invited resident account is required.")
                agency_id = await run_in_threadpool(
                    invitation_store.redeem,
                    token=invitation_token,
                    verified_email=principal.email,
                    subject=principal.sub,
                )
                if agency_id is None:
                    raise PermissionError("The resident invitation is expired or cannot be used.")
                principal = principal.model_copy(
                    update={"agency_id": agency_id, "role_code": "applicant"},
                )
            from policy_system.work_a_case.staff_access import (
                document_uploader_principal_from_oidc,
            )

            uploader = document_uploader_principal_from_oidc(
                principal,
                owner_organization_id=runtime.owner_organization_id,
            )
            now = int(time.time())
            max_age = (
                AAL3_MAX_SESSION_SECONDS
                if principal.aal_level == "AAL3"
                else AAL2_ADMIN_MAX_SESSION_SECONDS
                if principal.role_code in {"platform_admin", "program_admin", "agency_director"}
                else AAL2_STAFF_MAX_SESSION_SECONDS
                if principal.aal_level == "AAL2"
                else AAL1_MAX_SESSION_SECONDS
            )
            session_expiry = min(
                now + SESSION_COOKIE_MAX_AGE,
                principal.auth_time + max_age,
            )
            request.session.clear()
            session_identity = {
                "subject": uploader.subject,
                "aal_level": uploader.aal_level,
                "amr": uploader.amr,
                "auth_time": uploader.auth_time,
                "expires_at": session_expiry,
            }
            if uploader.actor_type == "resident":
                request.session["uploader"] = {
                    **session_identity,
                    "actor_type": "resident",
                    "organization_id": uploader.organization_id,
                }
            else:
                request.session["staff"] = {
                    **session_identity,
                    "role": uploader.staff_role,
                    "organization_id": uploader.organization_id,
                }
            return RedirectResponse(url=_safe_return_to(str(return_to)), status_code=303)
        except Exception as exc:
            request.session.clear()
            _LOGGER.warning(
                "OIDC callback rejected (%s, reason=%s).",
                type(exc).__name__,
                _classify_callback_failure(exc),
            )
            return RedirectResponse("/sign-in?error=identity_provider", status_code=303)

    @router.get("/auth/logout")
    async def logout(request: Request) -> Response:
        _validate_query(request, {"returnTo"})
        return_to = _safe_return_to(request.query_params.get("returnTo", "/"))
        if "session" in request.scope:
            request.session.clear()
        return RedirectResponse(url=return_to, status_code=303)

    if runtime is None:
        @router.get("/auth/{action}")
        async def unavailable_auth(action: str) -> None:
            raise HTTPException(status_code=503, detail="Sign-in is not configured.")

    return router


async def protect_auth_responses(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Hides provider diagnostics from clients and prevents caching auth responses."""
    response = await call_next(request)
    path = request.url.path
    if path in _AUTH_ERROR_PATHS and response.status_code >= 400:
        body_iterator = getattr(response, "body_iterator", None)
        body = b""
        if body_iterator is not None:
            chunks = [chunk async for chunk in body_iterator]
            body = b"".join(chunk if isinstance(chunk, bytes) else str(chunk).encode() for chunk in chunks)
        detail: object = None
        with contextlib.suppress(ValueError):
            parsed = json.loads(body)
            detail = parsed.get("detail") if isinstance(parsed, dict) else None
        if not isinstance(detail, str) or detail not in _SAFE_AUTH_MESSAGES:
            safe = JSONResponse(status_code=response.status_code, content={"detail": _GENERIC_AUTH_ERROR})
            for key, value in response.raw_headers:
                if key.lower() not in {b"content-length", b"content-type"}:
                    safe.raw_headers.append((key, value))
            response = safe
        elif body_iterator is not None:
            rebuilt = Response(
                content=body,
                status_code=response.status_code,
                media_type=response.media_type,
            )
            for key, value in response.raw_headers:
                if key.lower() not in {b"content-length", b"content-type"}:
                    rebuilt.raw_headers.append((key, value))
            response = rebuilt
    if path.startswith("/auth/"):
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


class RedactAuthQueryFilter(logging.Filter):
    """Removes authorization codes and state values from Uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            if separator and path.startswith("/auth/"):
                record.args = (*args[:2], path + "?[redacted]", *args[3:])
        return True


def install_access_log_redaction() -> None:
    access_log = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, RedactAuthQueryFilter) for item in access_log.filters):
        access_log.addFilter(RedactAuthQueryFilter())


def oidc_browser_config(request: Request) -> dict[str, str | bool]:
    return {
        "configured": getattr(request.app.state, "oidc_runtime", None) is not None,
        "provider": "Organization identity provider",
        "login_url": "/auth/login",
    }


def install_oidc_sign_in(
    app: FastAPI,
    invitation_store: ResidentInvitationStore | None = None,
) -> OIDCRuntime | None:
    runtime = create_oidc_runtime()
    app.state.oidc_runtime = runtime
    app.include_router(create_oidc_router(runtime, invitation_store))
    if runtime is not None:
        app.add_middleware(OIDCSessionMiddleware, secret=runtime.session_secret)
    app.middleware("http")(protect_auth_responses)
    install_access_log_redaction()
    return runtime


__all__ = [
    "OIDCRuntime",
    "OIDCSessionMiddleware",
    "SESSION_COOKIE",
    "create_oidc_router",
    "create_oidc_runtime",
    "install_access_log_redaction",
    "install_oidc_sign_in",
    "oidc_browser_config",
    "protect_auth_responses",
]
