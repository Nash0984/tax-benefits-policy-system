from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from auth0_fastapi.auth.auth_client import AuthClient
from auth0_fastapi.config import Auth0Config
from auth0_fastapi.server.routes import register_auth_routes
from fastapi import APIRouter, Depends, HTTPException, Request


@dataclass(frozen=True)
class Auth0Runtime:
    client: AuthClient
    domain: str
    issuer: str
    audience: str
    client_id: str
    owner_organization_id: str


def create_auth0_runtime() -> Auth0Runtime | None:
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
        raise ValueError("AUTH0_DOMAIN must be an Auth0 tenant domain.")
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


def create_auth0_router(runtime: Auth0Runtime | None) -> APIRouter:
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
