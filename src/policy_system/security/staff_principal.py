"""One staff role mapping shared by Auth0 and the separate generic OIDC API paths."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from policy_system.security.authentication import AALLevel, OIDCPrincipal
from policy_system.security.authorization import AAL_RANK, ROLE_MINIMUM_AAL
from policy_system.security.staff_access import (
    MAX_ACCESS_TOKEN_CHARACTERS,
    STAFF_ROLES,
    StaffPrincipal,
    can_publish_policy,
    presents_auth0_credential,
)
from policy_system.security.staff_access import (
    require_staff_principal as require_auth0_staff_principal,
)

if TYPE_CHECKING:
    from policy_system.security.authentication import OIDCTokenVerifier

OWNER_ORGANIZATION_ENV = "AUTH0_OWNER_ORGANIZATION_ID"
SESSION_COOKIE = "policy_oidc_session"
WALKTHROUGH_SUBJECT_PREFIX = "walkthrough:"

# Each 4.4.0 role code maps to one staff role. Role codes not listed here (applicants,
# VITA and municipal roles) get no staff role. platform_admin is the Owner only at AAL3.
STAFF_ROLE_BY_ROLE_CODE: dict[str, str] = {
    "community_navigator": "partner",
    "eligibility_worker": "caseworker",
    "case_specialist": "caseworker",
    "qc_reviewer": "reviewer",
    "supervisor": "supervisor",
    "program_admin": "supervisor",
    "agency_director": "supervisor",
}

POLICY_ROLE_BY_STAFF_ROLE: dict[str, str] = {
    "owner": "platform_admin",
    "caseworker": "eligibility_worker",
    "reviewer": "qc_reviewer",
    "supervisor": "supervisor",
    "partner": "community_navigator",
}


def oidc_principal_from_staff(principal: StaffPrincipal) -> OIDCPrincipal:
    """Map an Auth0 staff principal onto the policy engine's role and organization model."""
    now = int(time.time())
    if principal.role == "owner" and can_publish_policy(principal):
        role_code = "platform_admin"
        aal_level: AALLevel = "AAL3"
    elif principal.role == "owner":
        role_code = "supervisor"
        aal_level = "AAL2"
    else:
        role_code = POLICY_ROLE_BY_STAFF_ROLE.get(principal.role, "community_navigator")
        aal_level = "AAL2"
    return OIDCPrincipal(
        iss="auth0",
        sub=principal.subject,
        aud="auth0",
        agency_id=principal.organization_id or "",
        role_code=role_code,
        aal_level=aal_level,
        amr=[],
        irc_authorities=[],
        auth_time=now,
        iat=now,
        exp=now + 3600,
        nonce="auth0-session",
    )


def staff_principal_from_oidc(principal: OIDCPrincipal) -> StaffPrincipal:
    """Turn a verified 4.4.0 sign-in into a staff member, or refuse with 403.

    The sign-in must meet the role's minimum assurance level (ROLE_MINIMUM_AAL), as on
    every 4.4.0 route. Walkthrough personas (sample accounts anyone can open when the
    walkthrough is switched on) never count as staff, because staff routes hold real records.
    """
    if principal.sub.startswith(WALKTHROUGH_SUBJECT_PREFIX):
        raise HTTPException(
            status_code=403, detail="Walkthrough accounts cannot use staff records.",
        )
    floor = ROLE_MINIMUM_AAL.get(principal.role_code)
    if floor is not None and AAL_RANK[principal.aal_level] < AAL_RANK[floor]:
        raise HTTPException(
            status_code=403,
            detail=f"This role needs a stronger sign-in check ({floor}).",
        )
    if principal.role_code == "platform_admin":
        if principal.aal_level != "AAL3":
            raise HTTPException(
                status_code=403,
                detail="Owner access needs the strongest sign-in check (AAL3).",
            )
        role = "owner"
    else:
        mapped = STAFF_ROLE_BY_ROLE_CODE.get(principal.role_code)
        if mapped is None:
            raise HTTPException(
                status_code=403, detail="This account does not have an approved staff role.",
            )
        role = mapped
    return StaffPrincipal(
        subject=principal.sub, role=role, organization_id=principal.agency_id or None,
    )


def _oidc_token_from_request(request: Request) -> str:
    authorization = request.headers.get("authorization", "").strip()
    if authorization:
        scheme, _, token = authorization.partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token or len(token) > MAX_ACCESS_TOKEN_CHARACTERS:
            raise HTTPException(status_code=401, detail="A valid staff sign-in token is required.")
        return token
    return request.cookies.get(SESSION_COOKIE, "").strip()


def _oidc_verifier(request: Request) -> OIDCTokenVerifier | None:
    provider: Callable[[], OIDCTokenVerifier] | None = getattr(
        request.app.state, "oidc_verifier_provider", None,
    )
    if provider is not None:
        return provider()
    service_provider = getattr(request.app.state, "service_provider", None)
    if service_provider is None:
        return None
    verifier: OIDCTokenVerifier | None = getattr(service_provider(), "oidc_verifier", None)
    return verifier


async def require_staff_principal(request: Request, response: Response) -> StaffPrincipal:
    """FastAPI dependency for either Auth0 staff sessions or configured OIDC API tokens."""
    if presents_auth0_credential(request):
        return await require_auth0_staff_principal(request, response)
    verifier = _oidc_verifier(request)
    if verifier is None:
        raise HTTPException(status_code=503, detail="Staff sign-in is not configured.")
    token = _oidc_token_from_request(request)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in as staff to continue.")
    try:
        verified = await run_in_threadpool(verifier.verify_token, token)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Sign in as staff again to continue.") from exc
    return staff_principal_from_oidc(verified)


def require_policy_owner(principal: StaffPrincipal) -> StaffPrincipal:
    """Raise 403 unless this staff member may publish policy."""
    if not can_publish_policy(principal):
        raise HTTPException(
            status_code=403,
            detail="This action needs Owner access in the platform-owner organization.",
        )
    return principal


__all__ = [
    "OWNER_ORGANIZATION_ENV",
    "POLICY_ROLE_BY_STAFF_ROLE",
    "SESSION_COOKIE",
    "STAFF_ROLES",
    "STAFF_ROLE_BY_ROLE_CODE",
    "StaffPrincipal",
    "can_publish_policy",
    "oidc_principal_from_staff",
    "require_policy_owner",
    "require_staff_principal",
    "staff_principal_from_oidc",
]
