"""Server-side role and assurance resolution for standard OIDC ID tokens."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Literal

AALLevel = Literal["AAL1", "AAL2", "AAL3"]
HARDWARE_AMR_VALUES: frozenset[str] = frozenset({"hwk", "fido2_hw", "piv", "webauthn_hw"})
PROHIBITED_AAL3_SYNC_AMR: frozenset[str] = frozenset({"passkey_synced", "sms", "otp_email"})

_LOGGER = logging.getLogger(__name__)

_APPROVED_BINDING_ROLES: frozenset[str] = frozenset({
    "owner",
    "platform_admin",
    "program_admin",
    "agency_director",
    "supervisor",
    "qc_reviewer",
    "case_specialist",
    "eligibility_worker",
    "community_navigator",
})


def _load_staff_role_bindings() -> dict[str, tuple[str, str]]:
    """Parse optional JSON map of email/sub -> (agency_id, role_code) from environment."""
    raw = os.environ.get("OIDC_STAFF_ROLE_BINDINGS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        _LOGGER.warning("OIDC_STAFF_ROLE_BINDINGS is not valid JSON; ignoring bindings.")
        return {}
    if not isinstance(parsed, dict):
        _LOGGER.warning("OIDC_STAFF_ROLE_BINDINGS must be a JSON object; ignoring bindings.")
        return {}

    bindings: dict[str, tuple[str, str]] = {}
    for principal_key, entry in parsed.items():
        if not isinstance(principal_key, str) or not isinstance(entry, dict):
            continue
        key = principal_key.strip().lower()
        agency_id = str(entry.get("agency_id", "")).strip()
        role_code = str(entry.get("role_code", "")).strip()
        if key and agency_id and role_code in _APPROVED_BINDING_ROLES:
            bindings[key] = (agency_id, role_code)
    return bindings


def _domain_matches(agency_id: str, hosted_domain: str) -> bool:
    """When an organization ID is a domain or the token has hd, require exact match."""
    if not hosted_domain and "." not in agency_id:
        return True
    return bool(hosted_domain) and hosted_domain == agency_id.lower()


def resolve_identity_claims(claims: dict[str, Any]) -> tuple[str, str]:
    """Return (agency_id, role_code) from token claims or explicit server-side bindings."""
    token_agency = str(claims.get("agency_id", "")).strip()
    token_role = str(claims.get("role_code", "")).strip()
    if token_agency:
        return token_agency, token_role or "applicant"

    sub = str(claims.get("sub", "")).strip().lower()
    email_verified = claims.get("email_verified") is True
    email = str(claims.get("email", "")).strip().lower() if email_verified else ""
    hosted_domain = str(claims.get("hd", "")).strip().lower()

    owner_org = os.environ.get("PLATFORM_OWNER_ORGANIZATION_ID", "").strip()
    owner_email = os.environ.get("PLATFORM_OWNER_EMAIL", "").strip().lower()
    if owner_org and owner_email and email and email == owner_email:
        if _domain_matches(owner_org, hosted_domain):
            return owner_org, "platform_admin"
        return "", "applicant"

    bindings = _load_staff_role_bindings()
    if sub and sub in bindings:
        bound_agency, bound_role = bindings[sub]
        if not hosted_domain or hosted_domain == bound_agency.lower():
            return bound_agency, bound_role
        return "", "applicant"

    if email and email in bindings:
        bound_agency, bound_role = bindings[email]
        if _domain_matches(bound_agency, hosted_domain):
            return bound_agency, bound_role
        return "", "applicant"

    return "", token_role or "applicant"


def resolve_assurance_claims(
    claims: dict[str, Any],
    *,
    resolved_agency_id: str,
) -> tuple[AALLevel, list[str]]:
    """Resolve (aal_level, amr) from explicit acr, RFC 8176 amr, or opted-in Workspace MFA."""
    raw_amr = claims.get("amr", [])
    amr_list = [str(x) for x in raw_amr] if isinstance(raw_amr, list) else []

    raw_acr = claims.get("acr")
    if raw_acr is not None and str(raw_acr).strip():
        acr_norm = str(raw_acr).strip().upper()
        if acr_norm not in {"AAL1", "AAL2", "AAL3"}:
            raise PermissionError(f"Unsupported NIST assurance level acr={acr_norm!r}.")
        return acr_norm, amr_list  # type: ignore[return-value]

    amr_set = set(amr_list)
    if (amr_set & HARDWARE_AMR_VALUES) and not (amr_set & PROHIBITED_AAL3_SYNC_AMR):
        return "AAL3", amr_list
    if "mfa" in amr_set or len(amr_set) >= 2:
        return "AAL2", amr_list
    if amr_list:
        return "AAL1", amr_list

    enforced = os.environ.get("OIDC_ENFORCED_WORKSPACE_MFA_AAL", "").strip().upper()
    hosted_domain = str(claims.get("hd", "")).strip().lower()
    if (
        enforced == "AAL2"
        and hosted_domain
        and resolved_agency_id
        and hosted_domain == resolved_agency_id.lower()
    ):
        return "AAL2", ["mfa", "workspace_enforced"]

    return "AAL1", []


__all__ = [
    "AALLevel",
    "HARDWARE_AMR_VALUES",
    "PROHIBITED_AAL3_SYNC_AMR",
    "resolve_assurance_claims",
    "resolve_identity_claims",
]
