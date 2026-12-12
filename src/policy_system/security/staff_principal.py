"""The signed-in staff member, and the Owner check for publishing policy.

This is a small stand-in for GitHub main's staff_auth.py, which the staff part ports in full.
It keeps main's names (StaffPrincipal, can_publish_policy, require_staff_principal) so the
routes that need an Owner keep working when the full staff sign-in replaces this module.

Here a staff member signs in with the OpenID Connect token that Navigator 4.4.0 already
verifies. The token's agency is the staff member's organization. A platform_admin token
signed in at assurance level AAL3 counts as the Owner role.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request

from policy_system.security.authentication import OIDCPrincipal, OIDCTokenVerifier

OWNER_ORGANIZATION_ENV = "AUTH0_OWNER_ORGANIZATION_ID"
SESSION_COOKIE = "policy_oidc_session"


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: str
    organization_id: str | None


def can_publish_policy(principal: StaffPrincipal) -> bool:
    """Only the Owner, signed in to the platform-owner organization, may publish policy."""
    owner_organization = os.environ.get(OWNER_ORGANIZATION_ENV, "").strip()
    return bool(
        owner_organization
        and principal.role == "owner"
        and principal.organization_id == owner_organization
    )


def staff_principal_from_oidc(principal: OIDCPrincipal) -> StaffPrincipal:
    role = (
        "owner"
        if principal.role_code == "platform_admin" and principal.aal_level == "AAL3"
        else principal.role_code
    )
    return StaffPrincipal(
        subject=principal.sub, role=role, organization_id=principal.agency_id,
    )


def _token_from_request(request: Request) -> str:
    authorization = request.headers.get("authorization", "").strip()
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip() or len(token) > 16_384:
            raise HTTPException(status_code=401, detail="A valid staff sign-in token is required.")
        return token.strip()
    return request.cookies.get(SESSION_COOKIE, "").strip()


def require_staff_principal(request: Request) -> StaffPrincipal:
    """Turn the verified sign-in token on this request into a staff member.

    create_app_and_mcp stores the token verifier in app.state.oidc_verifier_provider.
    Tests replace this dependency with app.dependency_overrides, as they do on GitHub main.
    """
    verifier_provider: Callable[[], OIDCTokenVerifier] | None = getattr(
        request.app.state, "oidc_verifier_provider", None,
    )
    if verifier_provider is None:
        raise HTTPException(status_code=503, detail="Staff sign-in is not configured.")
    token = _token_from_request(request)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in as staff to continue.")
    try:
        principal = verifier_provider().verify_token(token)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Sign in as staff again to continue.") from exc
    return staff_principal_from_oidc(principal)


def require_policy_owner(principal: StaffPrincipal) -> StaffPrincipal:
    """Raise 403 unless this staff member may publish policy."""
    if not can_publish_policy(principal):
        raise HTTPException(
            status_code=403,
            detail="This action needs Owner access in the platform-owner organization.",
        )
    return principal
