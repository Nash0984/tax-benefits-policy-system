"""Staff principal for the partner certification API.

GitHub main reads an Auth0 organization member's one staff role. This version reads the
same three facts (who, which role, which organization) from the verified sign-in this
application already uses, so the partner routes run on either sign-in. The organization
is the signed-in account's agency_id.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

if TYPE_CHECKING:
    from policy_system.interfaces.policy_service import PolicyService
    from policy_system.security.authentication import OIDCPrincipal

StaffRole = str
STAFF_ROLES = frozenset({"caseworker", "reviewer", "supervisor", "owner", "partner"})

# Each signed-in role maps to one staff role. Roles not listed here (applicants, VITA and
# municipal roles) get no staff role and cannot use the partner API.
STAFF_ROLE_BY_ROLE_CODE: dict[str, StaffRole] = {
    "community_navigator": "partner",
    "eligibility_worker": "caseworker",
    "case_specialist": "caseworker",
    "qc_reviewer": "reviewer",
    "supervisor": "supervisor",
    "program_admin": "supervisor",
    "agency_director": "supervisor",
    "platform_admin": "owner",
}


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: StaffRole
    organization_id: str | None


def staff_principal_from_oidc(principal: OIDCPrincipal) -> StaffPrincipal:
    role = STAFF_ROLE_BY_ROLE_CODE.get(principal.role_code)
    if role is None:
        raise HTTPException(
            status_code=403, detail="This account does not have an approved staff role.",
        )
    return StaffPrincipal(
        subject=principal.sub, role=role, organization_id=principal.agency_id or None,
    )


def require_staff_principal(request: Request) -> StaffPrincipal:
    """FastAPI dependency: a verified bearer token or session cookie, or 401.

    Reads the service from ``request.app.state.service_provider``, which
    ``create_app_and_mcp`` sets.
    """
    authorization = request.headers.get("authorization", "").strip()
    scheme, _, token = authorization.partition(" ")
    if authorization and (scheme.lower() != "bearer" or not token.strip()):
        raise HTTPException(status_code=401, detail="A valid sign-in token is required.")
    raw = token.strip() or request.cookies.get("policy_oidc_session", "").strip()
    if not raw or len(raw) > 16_384:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    service_provider: Callable[[], PolicyService] = request.app.state.service_provider
    try:
        verified = service_provider().oidc_verifier.verify_token(raw)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Sign-in could not be verified.") from exc
    return staff_principal_from_oidc(verified)
