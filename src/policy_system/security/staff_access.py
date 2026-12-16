"""Staff roles from Auth0: who is signed in, for which organization, in which one role.

An Auth0 access token names the organization (``org_id``) and carries exactly one
``staff:<role>`` permission. Browser sessions use the Auth0 session cookie; changes made
with the cookie must come from the application's own origin.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import urlsplit

import jwt
from auth0_server_python.error import AccessTokenError, SessionExpiredError
from fastapi import Depends, HTTPException, Request, Response
from jwt import PyJWKClient

from policy_system.security.auth0_sign_in import Auth0Runtime

StaffRole = str
STAFF_ROLES = frozenset({"caseworker", "reviewer", "supervisor", "owner", "partner"})
ROLE_PERMISSIONS = {role: f"staff:{role}" for role in STAFF_ROLES}
MAX_ACCESS_TOKEN_CHARACTERS = 16_384


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: StaffRole
    organization_id: str | None


def can_publish_policy(principal: StaffPrincipal) -> bool:
    """Only the Owner signed in through the configured owner organization may publish."""
    owner_organization = os.environ.get("AUTH0_OWNER_ORGANIZATION_ID", "").strip()
    return bool(
        owner_organization
        and "://" not in owner_organization
        and "/" not in owner_organization
        and principal.role == "owner"
        and principal.organization_id == owner_organization
    )


def auth0_browser_config(request: Request) -> dict[str, str | bool]:
    """Exposes only whether the server-side Auth0 client is configured."""
    return {
        "configured": getattr(request.app.state, "auth0_runtime", None) is not None,
        "provider": "Auth0",
        "login_url": "/auth/login",
    }


@lru_cache(maxsize=8)
def _jwks_client(issuer: str) -> PyJWKClient:
    return PyJWKClient(
        f"{issuer.rstrip('/')}/.well-known/jwks.json",
        cache_keys=True,
        timeout=5,
        lifespan=3600,
    )


def _principal_from_token(token: str, runtime: Auth0Runtime) -> StaffPrincipal:
    issuer = runtime.issuer
    try:
        signing_key = _jwks_client(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=runtime.audience,
            leeway=60,
            options={"require": ["exp", "iss", "sub", "aud", "org_id"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Auth0 sign-in could not be verified.") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Staff sign-in verification is temporarily unavailable.",
        ) from exc

    subject = claims.get("sub")
    organization_id = claims.get("org_id")
    permissions = claims.get("permissions")
    if not isinstance(permissions, list) or any(
        not isinstance(value, str) for value in permissions
    ):
        permissions = []
    assigned_roles = [
        role for role, permission in ROLE_PERMISSIONS.items() if permission in permissions
    ]
    if (
        not isinstance(subject, str) or not subject
        or not isinstance(organization_id, str) or not organization_id
    ):
        raise HTTPException(
            status_code=403,
            detail="This Auth0 account is not signed in through an organization.",
        )
    if len(assigned_roles) != 1:
        raise HTTPException(
            status_code=403,
            detail="This organization does not have one approved staff role assigned.",
        )
    return StaffPrincipal(
        subject=subject,
        role=assigned_roles[0],
        organization_id=organization_id,
    )


def _runtime(request: Request) -> Auth0Runtime | None:
    runtime: Auth0Runtime | None = getattr(request.app.state, "auth0_runtime", None)
    return runtime


async def require_staff_principal(request: Request, response: Response) -> StaffPrincipal:
    """Verifies the Auth0 bearer token, or the Auth0 session cookie and its access token."""
    runtime = _runtime(request)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Auth0 sign-in is not configured.")

    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if authorization and (scheme.lower() != "bearer" or not token):
        raise HTTPException(status_code=401, detail="A valid Auth0 access token is required.")
    if scheme.lower() == "bearer" and token:
        if len(token) > MAX_ACCESS_TOKEN_CHARACTERS:
            raise HTTPException(status_code=401, detail="A valid Auth0 access token is required.")
        return _principal_from_token(token, runtime)

    try:
        session: Any = await runtime.client.require_session(request, response)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if not origin:
                referer = urlsplit(request.headers.get("referer", ""))
                origin = (
                    f"{referer.scheme}://{referer.netloc}"
                    if referer.scheme and referer.netloc else ""
                )
            if origin.rstrip("/") != str(runtime.client.config.app_base_url).rstrip("/"):
                raise HTTPException(
                    status_code=403, detail="This request origin is not authorized.",
                )
        access_token = await runtime.client.client.get_access_token(
            store_options={"request": request, "response": response},
            audience=runtime.audience,
        )
    except HTTPException:
        raise
    except (AccessTokenError, SessionExpiredError) as exc:
        raise HTTPException(
            status_code=401, detail="Sign in with Auth0 again to continue.",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Auth0 sign-in is temporarily unavailable.",
        ) from exc
    if not session or not access_token:
        raise HTTPException(status_code=401, detail="Sign in with Auth0 to continue.")
    principal = _principal_from_token(str(access_token), runtime)
    session_user = session.get("user") if isinstance(session, dict) else None
    if not isinstance(session_user, dict) or session_user.get("sub") != principal.subject:
        raise HTTPException(status_code=401, detail="Auth0 session identity did not match.")
    if session_user.get("org_id") != principal.organization_id:
        raise HTTPException(status_code=401, detail="Auth0 session organization did not match.")
    return principal


def require_roles(*roles: StaffRole) -> Callable[..., StaffPrincipal]:
    """Allows the named roles; the Owner may always act."""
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


def _json_object_segment(segment: str) -> dict[str, Any] | None:
    """Decode one base64url JWT segment that must hold a JSON object, or return None."""
    try:
        raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def issuer_for_routing_only(token: str) -> str | None:
    """Read the issuer name from a bearer token so the request goes to the right verifier.

    Nothing here checks the signature, so the result is not trusted for any decision about
    who the caller is. It only picks which verifier runs next: the Auth0 verifier or the
    4.4.0 OIDC verifier. Each of those checks the signature, issuer, audience and expiry.
    Returns None for anything that is not a three-part token with JSON header and payload.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    header = _json_object_segment(parts[0])
    payload = _json_object_segment(parts[1])
    if header is None or payload is None:
        return None
    issuer = payload.get("iss")
    return issuer if isinstance(issuer, str) else None


def presents_auth0_credential(request: Request) -> bool:
    """True when Auth0 is configured and the request carries an Auth0 token or session.

    A bearer token counts when the issuer named in it is the Auth0 issuer, so tokens from
    the 4.4.0 OIDC sign-in keep their own path. This only routes the request: the Auth0
    verifier then checks the token's signature before anyone is signed in.
    """
    runtime = _runtime(request)
    if runtime is None:
        return False
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        return issuer_for_routing_only(token) == runtime.issuer
    if authorization:
        return False
    return any(name.startswith("_a0_session") for name in request.cookies)


async def optional_auth0_staff_principal(
    request: Request,
    response: Response,
) -> StaffPrincipal | None:
    """The verified Auth0 staff principal when the request carries Auth0 sign-in, else None."""
    if not presents_auth0_credential(request):
        return None
    return await require_staff_principal(request, response)


__all__ = [
    "ROLE_PERMISSIONS",
    "STAFF_ROLES",
    "StaffPrincipal",
    "StaffRole",
    "auth0_browser_config",
    "can_publish_policy",
    "optional_auth0_staff_principal",
    "presents_auth0_credential",
    "require_roles",
    "require_staff_principal",
]
