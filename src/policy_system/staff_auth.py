from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import HTTPException, Request
from jwt import PyJWKClient

StaffRole = str
STAFF_ROLES = frozenset({"caseworker", "reviewer", "supervisor", "owner", "partner"})


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: StaffRole
    organization_id: str | None


def clerk_browser_config() -> dict[str, str | bool]:
    """Expose only Clerk's public key; never return server-side credentials."""
    issuer = os.environ.get("CLERK_ISSUER", "").strip().rstrip("/")
    parties = os.environ.get("CLERK_AUTHORIZED_PARTIES", "").strip()
    publishable_key = os.environ.get("CLERK_PUBLISHABLE_KEY", "").strip()
    configured = bool(issuer and parties and publishable_key)
    return {
        "configured": configured,
        "publishable_key": publishable_key if configured else "",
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
    role: object = claims.get("role")
    organization = claims.get("org")
    organization_id: object = claims.get("org_id")
    if isinstance(organization, dict):
        organization_id = organization_id or organization.get("id")
        if not role:
            role = organization.get("rol")
    if not role and isinstance(claims.get("org_role"), str):
        role = claims.get("org_role")
    normalized_role = role.removeprefix("org:") if isinstance(role, str) else ""
    if (
        not isinstance(subject, str)
        or not subject
        or not isinstance(claims.get("sid"), str)
        or not claims["sid"]
        or not isinstance(organization_id, str)
        or not organization_id
        or normalized_role not in STAFF_ROLES
    ):
        raise HTTPException(
            status_code=403,
            detail="This account does not have an approved staff role.",
        )
    if organization_id is not None and not isinstance(organization_id, str):
        raise HTTPException(status_code=401, detail="Staff organization claim is invalid.")
    return StaffPrincipal(
        subject=subject,
        role=normalized_role,
        organization_id=organization_id,
    )


def require_roles(*roles: StaffRole) -> Callable[[Request], StaffPrincipal]:
    allowed_roles = frozenset(roles)
    if not allowed_roles or not allowed_roles.issubset(STAFF_ROLES):
        raise ValueError("require_roles needs one or more approved staff roles.")

    def dependency(request: Request) -> StaffPrincipal:
        principal = require_staff_principal(request)
        if principal.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="This staff role cannot perform that action.",
            )
        return principal

    return dependency
