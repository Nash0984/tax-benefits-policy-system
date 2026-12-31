"""Provider-neutral staff roles and authorization dependencies."""

from __future__ import annotations

import base64
import json
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from policy_system.sign_in_and_access.authentication import (
    AALLevel,
    OIDCPrincipal,
    OIDCTokenVerifier,
)
from policy_system.sign_in_and_access.oidc_sign_in import OIDCRuntime, oidc_browser_config

StaffRole = str
STAFF_ROLES = frozenset({"caseworker", "reviewer", "supervisor", "owner", "partner"})
MAX_ACCESS_TOKEN_CHARACTERS = 16_384


@dataclass(frozen=True)
class StaffPrincipal:
    subject: str
    role: StaffRole
    organization_id: str | None
    aal_level: AALLevel = "AAL1"
    amr: list[str] = field(default_factory=list)
    auth_time: int = 0


@dataclass(frozen=True)
class DocumentUploaderPrincipal:
    subject: str
    actor_type: Literal["resident", "staff"]
    organization_id: str
    staff_role: StaffRole | None = None
    aal_level: AALLevel = "AAL1"
    amr: list[str] = field(default_factory=list)
    auth_time: int = 0


def can_publish_policy(principal: StaffPrincipal) -> bool:
    """Only an MFA-verified (AAL2+) Owner in the configured platform-owner organization may publish."""
    owner_organization = os.environ.get("PLATFORM_OWNER_ORGANIZATION_ID", "").strip()
    return bool(
        owner_organization
        and principal.role == "owner"
        and principal.organization_id == owner_organization
        and principal.aal_level in {"AAL2", "AAL3"}
    )


@lru_cache(maxsize=8)
def _verifier(issuer: str, audience: str, jwks_uri: str) -> OIDCTokenVerifier:
    return OIDCTokenVerifier(
        expected_issuer=issuer,
        expected_audience=audience,
        jwks_url=jwks_uri,
    )


def _runtime(request: Request) -> OIDCRuntime | None:
    runtime: OIDCRuntime | None = getattr(request.app.state, "oidc_runtime", None)
    return runtime


def _json_object_segment(segment: str) -> dict[str, Any] | None:
    try:
        raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def issuer_for_routing_only(token: str) -> str | None:
    """Read an unverified issuer only to route a token to its verifier."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    header = _json_object_segment(parts[0])
    payload = _json_object_segment(parts[1])
    if header is None or payload is None:
        return None
    issuer = payload.get("iss")
    return issuer if isinstance(issuer, str) else None


def presents_oidc_credential(request: Request) -> bool:
    """True for a provider session or bearer token when generic OIDC is configured."""
    if _runtime(request) is None:
        return False
    if request.headers.get("authorization"):
        return True
    session = request.scope.get("session")
    return isinstance(session, dict) and isinstance(session.get("staff"), dict)


def presents_document_uploader_credential(request: Request) -> bool:
    if _runtime(request) is None:
        return False
    if request.headers.get("authorization"):
        return True
    session = request.scope.get("session")
    return isinstance(session, dict) and (
        isinstance(session.get("staff"), dict)
        or isinstance(session.get("uploader"), dict)
    )


def _validate_session_mutation_origin(request: Request, runtime: OIDCRuntime) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    origin = request.headers.get("origin")
    if not origin:
        referer = urlsplit(request.headers.get("referer", ""))
        origin = f"{referer.scheme}://{referer.netloc}" if referer.scheme and referer.netloc else ""
    if origin.rstrip("/") != runtime.app_base_url.rstrip("/"):
        raise HTTPException(status_code=403, detail="This request origin is not authorized.")


def _session_principal(request: Request, runtime: OIDCRuntime) -> StaffPrincipal:
    session = request.scope.get("session")
    staff = session.get("staff") if isinstance(session, dict) else None
    if not isinstance(staff, dict):
        raise HTTPException(status_code=401, detail="Sign in to continue.")

    subject = staff.get("subject")
    role = staff.get("role")
    organization_id = staff.get("organization_id")
    aal_level = staff.get("aal_level")
    amr = staff.get("amr")
    auth_time = staff.get("auth_time")
    expires_at = staff.get("expires_at")
    if (
        not isinstance(subject, str)
        or not subject
        or not isinstance(role, str)
        or role not in STAFF_ROLES
        or (organization_id is not None and not isinstance(organization_id, str))
        or aal_level not in {"AAL1", "AAL2", "AAL3"}
        or not isinstance(amr, list)
        or any(not isinstance(value, str) for value in amr)
        or not isinstance(auth_time, int)
        or not isinstance(expires_at, int)
        or expires_at <= int(time.time())
    ):
        raise HTTPException(status_code=401, detail="Sign in again to continue.")

    _validate_session_mutation_origin(request, runtime)
    return StaffPrincipal(
        subject=subject,
        role=role,
        organization_id=organization_id,
        aal_level=cast(AALLevel, aal_level),
        amr=amr,
        auth_time=auth_time,
    )


def document_uploader_principal_from_oidc(
    principal: OIDCPrincipal,
    *,
    owner_organization_id: str | None = None,
) -> DocumentUploaderPrincipal:
    if principal.role_code == "applicant":
        return DocumentUploaderPrincipal(
            subject=principal.sub,
            actor_type="resident",
            organization_id=principal.agency_id,
            aal_level=principal.aal_level,
            amr=principal.amr,
            auth_time=principal.auth_time,
        )

    from policy_system.work_a_case.staff_principal import staff_principal_from_oidc

    staff = staff_principal_from_oidc(
        principal, owner_organization_id=owner_organization_id,
    )
    if staff.role == "partner":
        raise HTTPException(
            status_code=403,
            detail="Partner accounts cannot upload resident or staff documents.",
        )
    if not staff.organization_id:
        raise HTTPException(status_code=403, detail="An organization-bound account is required.")
    return DocumentUploaderPrincipal(
        subject=staff.subject,
        actor_type="staff",
        organization_id=staff.organization_id,
        staff_role=staff.role,
        aal_level=staff.aal_level,
        amr=staff.amr,
        auth_time=staff.auth_time,
    )


def _session_document_uploader(
    request: Request,
    runtime: OIDCRuntime,
) -> DocumentUploaderPrincipal:
    session = request.scope.get("session")
    if isinstance(session, dict) and isinstance(session.get("staff"), dict):
        staff = _session_principal(request, runtime)
        if staff.role == "partner":
            raise HTTPException(
                status_code=403,
                detail="Partner accounts cannot upload resident or staff documents.",
            )
        if not staff.organization_id:
            raise HTTPException(status_code=403, detail="An organization-bound account is required.")
        return DocumentUploaderPrincipal(
            subject=staff.subject,
            actor_type="staff",
            organization_id=staff.organization_id,
            staff_role=staff.role,
            aal_level=staff.aal_level,
            amr=staff.amr,
            auth_time=staff.auth_time,
        )

    uploader = session.get("uploader") if isinstance(session, dict) else None
    if not isinstance(uploader, dict):
        raise HTTPException(status_code=401, detail="Sign in to continue.")

    subject = uploader.get("subject")
    actor_type = uploader.get("actor_type")
    organization_id = uploader.get("organization_id")
    aal_level = uploader.get("aal_level")
    amr = uploader.get("amr")
    auth_time = uploader.get("auth_time")
    expires_at = uploader.get("expires_at")
    if (
        not isinstance(subject, str)
        or not subject
        or actor_type != "resident"
        or not isinstance(organization_id, str)
        or not organization_id
        or aal_level not in {"AAL1", "AAL2", "AAL3"}
        or not isinstance(amr, list)
        or any(not isinstance(value, str) for value in amr)
        or not isinstance(auth_time, int)
        or not isinstance(expires_at, int)
        or expires_at <= int(time.time())
    ):
        raise HTTPException(status_code=401, detail="Sign in again to continue.")

    _validate_session_mutation_origin(request, runtime)
    return DocumentUploaderPrincipal(
        subject=subject,
        actor_type="resident",
        organization_id=organization_id,
        aal_level=cast(AALLevel, aal_level),
        amr=amr,
        auth_time=auth_time,
    )


async def _verified_bearer_principal(
    request: Request,
    runtime: OIDCRuntime,
) -> OIDCPrincipal:
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if (
        scheme.lower() != "bearer"
        or not token
        or len(token) > MAX_ACCESS_TOKEN_CHARACTERS
        or token.count(".") != 2
    ):
        raise HTTPException(status_code=401, detail="A valid sign-in token is required.")
    metadata = await runtime.load_metadata()
    jwks_uri = metadata.get("jwks_uri")
    if not isinstance(jwks_uri, str):
        raise ValueError("OIDC discovery is missing jwks_uri.")
    verifier = _verifier(runtime.issuer, runtime.audience, jwks_uri)
    return await run_in_threadpool(
        verifier.verify_token, token, require_nonce=False,
    )


async def require_staff_principal(request: Request, response: Response) -> StaffPrincipal:
    runtime = _runtime(request)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Staff sign-in is not configured.")

    authorization = request.headers.get("authorization", "")
    if authorization:
        try:
            principal = await _verified_bearer_principal(request, runtime)
            from policy_system.work_a_case.staff_principal import staff_principal_from_oidc

            return staff_principal_from_oidc(
                principal, owner_organization_id=runtime.owner_organization_id,
            )
        except (PermissionError, ValueError) as exc:
            raise HTTPException(status_code=401, detail="Sign in again to continue.") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Staff sign-in verification is temporarily unavailable.",
            ) from exc

    return _session_principal(request, runtime)


async def require_document_uploader(
    request: Request,
    response: Response,
) -> DocumentUploaderPrincipal:
    runtime = _runtime(request)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Sign-in is not configured.")
    if request.headers.get("authorization"):
        try:
            principal = await _verified_bearer_principal(request, runtime)
            return document_uploader_principal_from_oidc(
                principal, owner_organization_id=runtime.owner_organization_id,
            )
        except (PermissionError, ValueError) as exc:
            raise HTTPException(status_code=401, detail="Sign in again to continue.") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Sign-in verification is temporarily unavailable.",
            ) from exc
    return _session_document_uploader(request, runtime)


async def optional_document_uploader(
    request: Request,
    response: Response,
) -> DocumentUploaderPrincipal | None:
    if not presents_document_uploader_credential(request):
        return None
    return await require_document_uploader(request, response)


async def optional_oidc_staff_principal(
    request: Request,
    response: Response,
) -> StaffPrincipal | None:
    if not presents_oidc_credential(request):
        return None
    return await require_staff_principal(request, response)


def require_roles(*roles: StaffRole) -> Callable[..., Awaitable[StaffPrincipal]]:
    """Allows the named roles; Owner access still requires its separate organization gate."""
    allowed_roles = frozenset(roles)
    if not allowed_roles or not allowed_roles.issubset(STAFF_ROLES):
        raise ValueError("require_roles needs one or more approved staff roles.")

    async def dependency(
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
    ) -> StaffPrincipal:
        if principal.role != "owner" and principal.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="This staff role cannot perform that action.",
            )
        return principal

    return dependency


require_document_review_staff = require_roles("caseworker", "reviewer", "supervisor")


__all__ = [
    "DocumentUploaderPrincipal",
    "STAFF_ROLES",
    "StaffPrincipal",
    "can_publish_policy",
    "document_uploader_principal_from_oidc",
    "issuer_for_routing_only",
    "optional_document_uploader",
    "oidc_browser_config",
    "optional_oidc_staff_principal",
    "presents_document_uploader_credential",
    "presents_oidc_credential",
    "require_document_uploader",
    "require_document_review_staff",
    "require_roles",
    "require_staff_principal",
]
