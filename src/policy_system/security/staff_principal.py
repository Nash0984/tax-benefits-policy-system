"""Translate verified provider claims into the app's staff role model."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from policy_system.security.authentication import OIDCPrincipal
from policy_system.security.authorization import AAL_RANK, ROLE_MINIMUM_AAL
from policy_system.security.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    presents_oidc_credential,
)
from policy_system.security.staff_access import (
    require_staff_principal as require_oidc_staff_principal,
)

if TYPE_CHECKING:
    from policy_system.security.authentication import OIDCTokenVerifier

OWNER_ORGANIZATION_ENV = "PLATFORM_OWNER_ORGANIZATION_ID"
LEGACY_SESSION_COOKIE = "policy_oidc_session"
WALKTHROUGH_SUBJECT_PREFIX = "walkthrough:"

# Only these provider role codes can become staff accounts.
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
    """Convert a verified staff session to the existing policy-engine identity shape."""
    now = int(time.time())
    if principal.role == "owner" and can_publish_policy(principal):
        role_code = "platform_admin"
    elif principal.role == "owner":
        role_code = "supervisor"
    else:
        role_code = POLICY_ROLE_BY_STAFF_ROLE.get(principal.role, "community_navigator")
    auth_time = principal.auth_time or now
    return OIDCPrincipal(
        iss="verified-oidc-session",
        sub=principal.subject,
        aud="policy-system",
        agency_id=principal.organization_id or "",
        role_code=role_code,
        aal_level=principal.aal_level,
        amr=principal.amr,
        irc_authorities=[],
        auth_time=auth_time,
        iat=now,
        exp=now + 3600,
        nonce="verified-application-session",
    )


def staff_principal_from_oidc(
    principal: OIDCPrincipal,
    *,
    owner_organization_id: str | None = None,
) -> StaffPrincipal:
    """Map only verified OIDC role, agency, and assurance claims to staff access."""
    if principal.sub.startswith(WALKTHROUGH_SUBJECT_PREFIX):
        raise HTTPException(
            status_code=403, detail="Walkthrough accounts cannot use staff records.",
        )

    owner_organization = (
        owner_organization_id
        if owner_organization_id is not None
        else os.environ.get(OWNER_ORGANIZATION_ENV, "").strip()
    )
    if principal.role_code == "owner":
        if principal.agency_id == owner_organization and owner_organization:
            if principal.aal_level != "AAL3":
                raise HTTPException(
                    status_code=403,
                    detail="Owner access needs the strongest sign-in check (AAL3).",
                )
            role = "owner"
        else:
            role = "supervisor"
    elif principal.role_code == "platform_admin":
        if principal.agency_id != owner_organization or not owner_organization:
            raise HTTPException(
                status_code=403,
                detail="Platform administration requires the configured owner organization.",
            )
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

    required = ROLE_MINIMUM_AAL.get(principal.role_code)
    if role == "supervisor":
        required = ROLE_MINIMUM_AAL.get("supervisor", required)
    if required is not None and AAL_RANK[principal.aal_level] < AAL_RANK[required]:
        raise HTTPException(
            status_code=403,
            detail=f"This role needs a stronger sign-in check ({required}).",
        )
    return StaffPrincipal(
        subject=principal.sub,
        role=role,
        organization_id=principal.agency_id or None,
        aal_level=principal.aal_level,
        amr=principal.amr,
        auth_time=principal.auth_time,
    )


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


def _legacy_oidc_token_from_request(request: Request) -> str:
    authorization = request.headers.get("authorization", "").strip()
    if authorization:
        scheme, _, token = authorization.partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(status_code=401, detail="A valid staff sign-in token is required.")
        return token
    return request.cookies.get(LEGACY_SESSION_COOKIE, "").strip()


async def require_staff_principal(request: Request, response: Response) -> StaffPrincipal:
    if presents_oidc_credential(request):
        return await require_oidc_staff_principal(request, response)

    verifier = _oidc_verifier(request)
    if verifier is None:
        raise HTTPException(status_code=503, detail="Staff sign-in is not configured.")
    token = _legacy_oidc_token_from_request(request)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in as staff to continue.")
    try:
        verified = await run_in_threadpool(verifier.verify_token, token)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Sign in as staff again to continue.") from exc
    return staff_principal_from_oidc(verified)


def require_policy_owner(principal: StaffPrincipal) -> StaffPrincipal:
    if not can_publish_policy(principal):
        raise HTTPException(
            status_code=403,
            detail="This action needs AAL3 Owner access in the platform-owner organization.",
        )
    return principal


__all__ = [
    "OWNER_ORGANIZATION_ENV",
    "POLICY_ROLE_BY_STAFF_ROLE",
    "LEGACY_SESSION_COOKIE",
    "STAFF_ROLE_BY_ROLE_CODE",
    "StaffPrincipal",
    "can_publish_policy",
    "oidc_principal_from_staff",
    "require_policy_owner",
    "staff_principal_from_oidc",
]
