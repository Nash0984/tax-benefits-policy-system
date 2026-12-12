"""Auth0 staff sign-in: the server-side Auth0 client and its /auth/{action} routes.

Staff sign in through Auth0 Universal Login. The Auth0 SDK keeps the sign-in transaction
in a secure, HTTP-only cookie and the signed-in session in an encrypted cookie. The
4.4.0 walkthrough and token sign-in (``/sign-in``) stay available beside it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from auth0_fastapi.auth.auth_client import AuthClient
from auth0_fastapi.config import Auth0Config
from auth0_fastapi.server.routes import register_auth_routes
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response


@dataclass(frozen=True)
class Auth0Runtime:
    client: AuthClient
    domain: str
    issuer: str
    audience: str
    client_id: str
    owner_organization_id: str


def create_auth0_runtime() -> Auth0Runtime | None:
    """Builds the Auth0 client from the environment; None when any setting is missing."""
    domain = os.environ.get("AUTH0_DOMAIN", "").strip().lower()
    client_id = os.environ.get("AUTH0_CLIENT_ID", "").strip()
    client_secret = os.environ.get("AUTH0_CLIENT_SECRET", "").strip()
    session_secret = os.environ.get("SESSION_SECRET", "").strip()
    app_base_url = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
    audience = os.environ.get("AUTH0_AUDIENCE", "").strip()
    owner_organization_id = os.environ.get("AUTH0_OWNER_ORGANIZATION_ID", "").strip()
    if not all(
        (
            domain,
            client_id,
            client_secret,
            session_secret,
            app_base_url,
            audience,
            owner_organization_id,
        )
    ):
        return None

    if not re.fullmatch(r"[a-z0-9-]+\.us\.auth0\.com|[a-z0-9-]+\.auth0\.com", domain):
        raise ValueError("AUTH0_DOMAIN must be an Auth0 account domain.")
    if len(session_secret) < 32:
        raise ValueError("SESSION_SECRET must contain at least 32 characters.")
    parts = urlsplit(app_base_url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise ValueError("APP_BASE_URL must be the HTTPS origin of the published application.")
    audience_parts = urlsplit(audience)
    if (
        audience_parts.scheme != "https"
        or not audience_parts.hostname
        or audience_parts.username
        or audience_parts.password
        or audience_parts.query
        or audience_parts.fragment
    ):
        raise ValueError("AUTH0_AUDIENCE must be the HTTPS identifier of the application API.")

    issuer = f"https://{domain}/"
    config = Auth0Config(
        domain=domain,
        client_id=client_id,
        client_secret=client_secret,
        app_base_url=app_base_url,
        secret=session_secret,
        audience=audience,
        authorization_params={"scope": "openid profile email"},
    )
    return Auth0Runtime(
        client=AuthClient(config),
        domain=domain,
        issuer=issuer,
        audience=audience,
        client_id=client_id,
        owner_organization_id=owner_organization_id,
    )


# Messages raised by this module. They hold no Auth0 or user-supplied text, so they are safe
# to show; any other error body on the Auth0 paths comes from the provider library.
APP_AUTH_ERROR_DETAILS = frozenset({
    "Auth0 sign-in is not configured.",
    "Unsupported sign-in parameter.",
    "Duplicate sign-in parameter.",
    "Return address must be an application path.",
    "Invalid Auth0 organization.",
    "Unsupported sign-in prompt.",
})
GENERIC_AUTH_ERROR = (
    "Auth0 could not complete this request. "
    "Start sign-in again; if it fails, contact the service administrator."
)
_PROVIDER_ERROR_PATHS = frozenset({"/auth/callback", "/auth/logout", "/auth/backchannel-logout"})


def create_auth0_router(runtime: Auth0Runtime | None) -> APIRouter:
    """Registers the Auth0 SDK routes behind a check of every sign-in parameter."""

    async def validate_auth_request(request: Request) -> None:
        if runtime is None:
            raise HTTPException(status_code=503, detail="Auth0 sign-in is not configured.")
        if request.url.path not in {"/auth/login", "/auth/logout"}:
            return
        allowed = (
            {"returnTo", "organization", "prompt"}
            if request.url.path.endswith("/login") else set()
        )
        if any(key not in allowed for key in request.query_params):
            raise HTTPException(status_code=400, detail="Unsupported sign-in parameter.")
        if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise HTTPException(status_code=400, detail="Duplicate sign-in parameter.")
        return_to = request.query_params.get("returnTo", "/")
        if (
            not return_to.startswith("/") or return_to.startswith("//")
            or "\\" in return_to or any(ord(char) < 32 for char in return_to)
        ):
            raise HTTPException(
                status_code=400, detail="Return address must be an application path.",
            )
        organization = request.query_params.get("organization")
        if organization and not re.fullmatch(r"org_[A-Za-z0-9]{1,100}", organization):
            raise HTTPException(status_code=400, detail="Invalid Auth0 organization.")
        prompt = request.query_params.get("prompt")
        if prompt and prompt not in {"login", "select_account"}:
            raise HTTPException(status_code=400, detail="Unsupported sign-in prompt.")

    router = APIRouter(dependencies=[Depends(validate_auth_request)])
    if runtime:
        register_auth_routes(router, runtime.client.config)
    else:
        @router.get("/auth/{action}")
        async def unconfigured_auth(action: str) -> None:
            raise HTTPException(status_code=503, detail="Auth0 sign-in is not configured.")
    return router


async def protect_auth_responses(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Replaces provider error text on Auth0 paths and keeps sign-in responses out of caches."""
    response = await call_next(request)
    path = request.url.path
    if path in _PROVIDER_ERROR_PATHS and response.status_code >= 400:
        body_iterator = getattr(response, "body_iterator", None)
        body = b""
        if body_iterator is not None:
            chunks = [chunk async for chunk in body_iterator]
            body = b"".join(c if isinstance(c, bytes) else str(c).encode() for c in chunks)
        detail: object = None
        with contextlib.suppress(ValueError):
            parsed = json.loads(body)
            detail = parsed.get("detail") if isinstance(parsed, dict) else None
        if not isinstance(detail, str) or detail not in APP_AUTH_ERROR_DETAILS:
            detail = GENERIC_AUTH_ERROR
        # Keep the original headers (Set-Cookie clears a stale session or transaction
        # cookie) and status; only the body is replaced.
        safe = JSONResponse(status_code=response.status_code, content={"detail": detail})
        for key, value in response.raw_headers:
            if key.lower() not in {b"content-length", b"content-type"}:
                safe.raw_headers.append((key, value))
        response = safe
    if path.startswith("/auth/"):
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


class RedactAuthQueryFilter(logging.Filter):
    """Drops the query string from access-log lines for /auth/ paths.

    OAuth callbacks carry authorization codes in the query string. Redacting only those
    lines keeps the rest of the access log, however Uvicorn is started.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            if separator and path.startswith("/auth/"):
                record.args = (*args[:2], path + "?[redacted]", *args[3:])
        return True


def install_access_log_redaction() -> None:
    """Adds the /auth/ query redaction to the Uvicorn access log once per process."""
    access_log = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, RedactAuthQueryFilter) for item in access_log.filters):
        access_log.addFilter(RedactAuthQueryFilter())


def install_auth0_sign_in(app: FastAPI) -> Auth0Runtime | None:
    """Adds Auth0 sign-in to the app and stores the runtime on app.state."""
    runtime = create_auth0_runtime()
    app.state.auth0_runtime = runtime
    app.state.auth_client = runtime.client if runtime else None
    app.include_router(create_auth0_router(runtime))
    app.middleware("http")(protect_auth_responses)
    install_access_log_redaction()
    return runtime


__all__ = [
    "APP_AUTH_ERROR_DETAILS",
    "Auth0Runtime",
    "RedactAuthQueryFilter",
    "create_auth0_router",
    "create_auth0_runtime",
    "install_access_log_redaction",
    "install_auth0_sign_in",
    "protect_auth_responses",
]
