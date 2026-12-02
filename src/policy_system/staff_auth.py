from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit

import jwt
from fastapi import Depends, HTTPException, Request
from jwt import PyJWKClient

StaffRole = str
STAFF_ROLES = frozenset({"caseworker", "reviewer", "supervisor", "owner", "partner"})


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: StaffRole
    organization_id: str | None


def can_publish_policy(principal: StaffPrincipal) -> bool:
    owner_organization = os.environ.get("CLERK_OWNER_ORGANIZATION_ID", "").strip()
    return bool(
        owner_organization
        and principal.role == "owner"
        and principal.organization_id == owner_organization
    )


def clerk_browser_config() -> dict[str, str | bool]:
    """Expose public Clerk browser settings without returning server credentials."""
    issuer = os.environ.get("CLERK_ISSUER", "").strip().rstrip("/")
    parties = os.environ.get("CLERK_AUTHORIZED_PARTIES", "").strip()
    publishable_key = os.environ.get("CLERK_PUBLISHABLE_KEY", "").strip()
    issuer_parts = urlsplit(issuer)
    valid_issuer = (
        issuer_parts.scheme == "https"
        and bool(issuer_parts.hostname)
        and not issuer_parts.username
        and not issuer_parts.password
        and issuer_parts.path in ("", "/")
        and not issuer_parts.query
        and not issuer_parts.fragment
    )
    issuer_origin = f"https://{issuer_parts.netloc}" if valid_issuer else ""
    valid_publishable_key = publishable_key.startswith(("pk_test_", "pk_live_"))
    configured = bool(issuer_origin and parties and valid_publishable_key)
    return {
        "configured": configured,
        "publishable_key": publishable_key if configured else "",
        "clerk_js_url": (
            f"{issuer_origin}/npm/@clerk/clerk-js@6/dist/clerk.browser.js"
            if configured
            else ""
        ),
        "clerk_ui_url": (
            f"{issuer_origin}/npm/@clerk/ui@1/dist/ui.browser.js"
            if configured
            else ""
        ),
    }


@lru_cache(maxsize=8)
def _jwks_client(issuer: str) -> PyJWKClient:
    return PyJWKClient(
        f"{issuer}/.well-known/jwks.json",
        cache_keys=True,
        timeout=5,
        lifespan=3600,
    )


def _validated_issuer() -> str:
    issuer = os.environ.get("CLERK_ISSUER", "").strip().rstrip("/")
    parts = urlsplit(issuer)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(
            status_code=503,
            detail="Staff sign-in is not configured with a valid Clerk issuer.",
        )
    return f"https://{parts.netloc}"


def require_staff_principal(request: Request) -> StaffPrincipal:
    issuer = _validated_issuer()
    allowed_parties = {
        value.strip().rstrip("/")
        for value in os.environ.get("CLERK_AUTHORIZED_PARTIES", "").split(",")
        if value.strip()
    }
    publishable_key = os.environ.get("CLERK_PUBLISHABLE_KEY", "").strip()
    if not allowed_parties or not publishable_key.startswith(("pk_test_", "pk_live_")):
        raise HTTPException(
            status_code=503,
            detail="Staff sign-in is not configured for this deployment.",
        )

    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 16_384:
        raise HTTPException(status_code=401, detail="A valid staff sign-in is required.")

    try:
        signing_key = _jwks_client(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            leeway=60,
            options={
                "verify_aud": False,
                "require": ["exp", "iss", "sub", "sid"],
            },
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Staff sign-in could not be verified.") from exc
    except Exception as exc:
        # A JWKS service outage is not an authentication success and must not reveal details.
        raise HTTPException(
            status_code=503,
            detail="Staff sign-in verification is temporarily unavailable.",
        ) from exc

    if claims.get("azp") not in allowed_parties:
        raise HTTPException(status_code=401, detail="Staff sign-in origin is not authorized.")

    subject = claims.get("sub")
    # Clerk session token v2: https://clerk.com/docs/guides/sessions/session-tokens
    organization = claims.get("o")
    organization_id = organization.get("id") if isinstance(organization, dict) else None
    normalized_role = organization.get("rol") if isinstance(organization, dict) else None
    if (
        claims.get("v") != 2
        or not isinstance(subject, str)
        or not subject
        or not isinstance(claims.get("sid"), str)
        or not claims["sid"]
        or not isinstance(organization_id, str)
        or not organization_id
        or not isinstance(normalized_role, str)
        or normalized_role not in STAFF_ROLES
    ):
        raise HTTPException(
            status_code=403,
            detail="This account does not have an approved staff role.",
        )
    return StaffPrincipal(
        subject=subject,
        role=normalized_role,
        organization_id=organization_id,
    )


def require_roles(*roles: StaffRole) -> Callable[..., StaffPrincipal]:
    allowed_roles = frozenset(roles)
    if not allowed_roles or not allowed_roles.issubset(STAFF_ROLES):
        raise ValueError("require_roles needs one or more approved staff roles.")

    def dependency(
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> StaffPrincipal:
        if principal.role != "owner" and principal.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="This staff role cannot perform that action.",
            )
        return principal

    return dependency
