"""The signed-in staff person that protected page settings check, and the Owner test.

This is the small part of GitHub main's staff sign-in that brand settings need. The full
Auth0 staff sign-in plugs in by setting ``app.state.staff_principal_resolver`` to an async
function that takes the request and response and returns a ``StaffPrincipal``. Until one is
set, every protected call answers 503, so nothing protected opens without verified sign-in.
"""

from __future__ import annotations

import inspect
import os
from dataclasses import dataclass

from fastapi import HTTPException, Request, Response

STAFF_ROLES = frozenset({"caseworker", "reviewer", "supervisor", "owner", "partner"})


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: str
    organization_id: str | None


def can_publish_policy(principal: StaffPrincipal) -> bool:
    """Only the Owner role inside the configured platform-owner organization qualifies."""
    owner_organization = os.environ.get("AUTH0_OWNER_ORGANIZATION_ID", "").strip()
    return bool(
        owner_organization
        and principal.role == "owner"
        and principal.organization_id == owner_organization
    )


async def require_staff_principal(request: Request, response: Response) -> StaffPrincipal:
    resolver = getattr(request.app.state, "staff_principal_resolver", None)
    if resolver is None:
        raise HTTPException(status_code=503, detail="Staff sign-in is not configured.")
    principal = resolver(request, response)
    if inspect.isawaitable(principal):
        principal = await principal
    if not isinstance(principal, StaffPrincipal) or principal.role not in STAFF_ROLES:
        raise HTTPException(status_code=403, detail="This sign-in has no approved staff role.")
    return principal
