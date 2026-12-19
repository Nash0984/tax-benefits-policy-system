"""Server-side role and assurance resolution for standard OIDC ID tokens."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Literal

AALLevel = Literal["AAL1", "AAL2", "AAL3"]
HARDWARE_AMR_VALUES: frozenset[str] = frozenset({"hwk", "fido2_hw", "piv", "webauthn_hw"})
PROHIBITED_AAL3_SYNC_AMR: frozenset[str] = frozenset({"passkey_synced", "sms", "otp_email"})

GOOGLE_ISSUER = "https://accounts.google.com"
WORKSPACE_2SV_DOMAINS_ENV = "OIDC_WORKSPACE_2SV_DOMAINS"
WORKSPACE_POLICY_AMR: list[str] = ["mfa", "workspace_policy"]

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


def workspace_2sv_enforced(claims: dict[str, Any]) -> bool:
    """True when Google sent no assurance claims and the owner declared Workspace 2-Step enforced.

    Google ID tokens carry no `amr`, `acr` or `auth_time`. The owner lists the Workspace domains
    whose admins enforce 2-Step Verification in OIDC_WORKSPACE_2SV_DOMAINS. Only a verified email
    from a Google token whose signed `hd` claim matches a listed domain qualifies. Any `amr` or
    `acr` in the token is real evidence and always wins over this policy.
    """
    raw_amr = claims.get("amr")
    if (isinstance(raw_amr, list) and raw_amr) or str(claims.get("acr", "")).strip():
        return False
    domains = {
        item.strip().lower()
        for item in os.environ.get(WORKSPACE_2SV_DOMAINS_ENV, "").split(",")
        if item.strip()
    }
    hosted_domain = str(claims.get("hd", "")).strip().lower()
    return bool(
        domains
        and claims.get("iss") == GOOGLE_ISSUER
        and claims.get("email_verified") is True
        and hosted_domain in domains
    )


def resolve_assurance_claims(
    claims: dict[str, Any],
) -> tuple[AALLevel, list[str]]:
    """Resolve (aal_level, amr) only from assurance evidence in the verified token."""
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

    if workspace_2sv_enforced(claims):
        return "AAL2", list(WORKSPACE_POLICY_AMR)

    return "AAL1", []


__all__ = [
    "AALLevel",
    "HARDWARE_AMR_VALUES",
    "PROHIBITED_AAL3_SYNC_AMR",
    "WORKSPACE_2SV_DOMAINS_ENV",
    "resolve_assurance_claims",
    "workspace_2sv_enforced",
    "resolve_identity_claims",
]
