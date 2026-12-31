"""Translate verified provider claims into the app's staff role model."""

from __future__ import annotations

import os
import time

from fastapi import HTTPException

from policy_system.sign_in_and_access.authentication import OIDCPrincipal
from policy_system.sign_in_and_access.authorization import AAL_RANK, ROLE_MINIMUM_AAL
from policy_system.work_a_case.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    require_staff_principal,
)

OWNER_ORGANIZATION_ENV = "PLATFORM_OWNER_ORGANIZATION_ID"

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
    owner_organization = (
        owner_organization_id
        if owner_organization_id is not None
        else os.environ.get(OWNER_ORGANIZATION_ENV, "").strip()
    )
    if principal.role_code == "owner":
        if principal.agency_id == owner_organization and owner_organization:
            if AAL_RANK[principal.aal_level] < AAL_RANK["AAL2"]:
                raise HTTPException(
                    status_code=403,
                    detail="Owner access requires multi-factor sign-in (AAL2 or higher).",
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
        if AAL_RANK[principal.aal_level] < AAL_RANK["AAL2"]:
            raise HTTPException(
                status_code=403,
                detail="Owner access requires multi-factor sign-in (AAL2 or higher).",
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
    if required is None and role == "supervisor":
        required = ROLE_MINIMUM_AAL.get("supervisor")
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


def require_policy_owner(principal: StaffPrincipal) -> StaffPrincipal:
    if not can_publish_policy(principal):
        raise HTTPException(
            status_code=403,
            detail="This action needs MFA-verified (AAL2+) Owner access in the platform-owner organization.",
        )
    return principal


__all__ = [
    "OWNER_ORGANIZATION_ENV",
    "POLICY_ROLE_BY_STAFF_ROLE",
    "STAFF_ROLE_BY_ROLE_CODE",
    "StaffPrincipal",
    "can_publish_policy",
    "oidc_principal_from_staff",
    "require_policy_owner",
    "require_staff_principal",
    "staff_principal_from_oidc",
]
