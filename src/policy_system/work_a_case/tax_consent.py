"""Taxpayer-facing 26 U.S.C. sec. 7216 (26 CFR sec. 301.7216-3 / Rev. Proc. 2013-14) consent engine.

Issues and verifies standalone, voluntary, unbundled Ed25519-signed consent tokens
(`irc7216.v1.<payload_b64u>.<sig_b64u>`) separating Consent to Use from Consent to Disclose.
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import date, timedelta
from typing import Any, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field

from policy_system.decide_eligibility.rules.jurisdiction_calendar import (
    today_in_requested_jurisdiction,
)
from policy_system.decide_eligibility.verification.oracle import (
    OracleSigningKeyManager,
    canonicalize_jcs,
)

REV_PROC_2013_14_MANDATORY_NOTICES: tuple[str, ...] = (
    "Federal law requires this consent form be provided to you. Unless authorized by law, "
    "we cannot use or disclose your tax return information for purposes other than the "
    "preparation and filing of your tax return without your consent.",
    "You are not required to complete this form to engage our tax return preparation services. "
    "If we obtain your signature on this form by conditioning our tax return preparation "
    "services on your consent, your consent will not be valid.",
    "Your consent is valid for the amount of time that you specify. If you do not specify the "
    "duration of your consent, your consent is valid for one year from the date of signature.",
    "If you agree to the disclosure of your tax return information, Federal law may not protect "
    "your tax return information from further use or distribution.",
    "If you believe your tax return information has been disclosed or used improperly in a "
    "manner unauthorized by law or without your permission, you may contact the Treasury "
    "Inspector General for Tax Administration (TIGTA) by telephone at 1-800-366-4484, or by "
    "email at complaints@tigta.treas.gov.",
)

DEFAULT_DISCLOSURE_PURPOSE = (
    "Screen for SNAP, Medicaid, CHIP, LIHEAP, and state/local tax credits using tax return "
    "information and prepare an optional pre-filled benefits portal packet."
)


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(seg: str) -> bytes:
    rem = len(seg) % 4
    padded = seg + ("=" * (4 - rem if rem else 0))
    return base64.urlsafe_b64decode(padded.encode("ascii"))


class IRC7216ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    taxpayer_name: str = Field(min_length=2, max_length=120)
    preparer_or_site_name: str = Field(
        default="VITA / Tax-Prep Partner Site", min_length=2, max_length=120
    )
    recipient_name: str = Field(
        default="State/Local Benefits Screening & Navigator Program",
        min_length=2,
        max_length=160,
    )
    purpose: str = Field(default=DEFAULT_DISCLOSURE_PURPOSE, min_length=10, max_length=500)
    jurisdiction_code: str = Field(default="phl", min_length=2, max_length=8)
    tax_year: int = Field(default=2026, ge=2020, le=2035)
    consent_to_use: bool = False
    consent_to_disclose: bool = False
    duration_days: int = Field(default=365, ge=1, le=1825)
    signed_date: date = Field(default_factory=today_in_requested_jurisdiction)
    taxpayer_electronic_signature: str = Field(default="", max_length=120)
    standalone_after_8879_confirmed: bool = True
    action: Literal["grant", "decline"] = "grant"


class IRC7216ConsentTokenPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_version: Literal["1"] = "1"
    consent_id: str
    taxpayer_ref_sha256: str
    preparer_or_site_name: str
    recipient_name: str
    purpose: str
    jurisdiction_code: str
    tax_year: int
    consent_to_use: bool
    consent_to_disclose: bool
    signed_date: str
    expires_date: str
    rev_proc_2013_14_attested: bool = True
    standalone_after_8879: bool = True
    kid: str


class IRC7216ConsentReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["GRANTED", "DECLINED_NO_PENALTY"]
    consent_id: str
    tax_prep_services_unaffected: bool = True
    fti_benefits_transfer_authorized: bool
    consent_to_use: bool
    consent_to_disclose: bool
    signed_date: date
    expires_date: date | None = None
    irc_7216_consent_token: str | None = None
    kid: str | None = None
    audit_event_sha256: str | None = None
    mandatory_notices: list[str]
    plain_language_summary: str


class IRC7216ConsentVerification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    reason: str
    consent_to_use: bool = False
    consent_to_disclose: bool = False
    allows_benefits_disclosure: bool = False
    payload: IRC7216ConsentTokenPayload | None = None


def issue_irc_7216_consent(
    req: IRC7216ConsentRequest,
    *,
    key_manager: OracleSigningKeyManager,
    audit_event_sha256: str | None = None,
) -> IRC7216ConsentReceipt:
    """Issues a standalone 26 U.S.C. sec. 7216 consent token or records a penalty-free decline."""
    if not req.standalone_after_8879_confirmed:
        raise ValueError(
            "26 CFR sec. 301.7216-3 violation: sec. 7216 consent must be presented on a "
            "standalone screen separate from Form 8879 e-file signature."
        )

    consent_id = f"c7216_{uuid.uuid4().hex[:16].upper()}"
    jur = req.jurisdiction_code.strip().lower()

    if req.action == "decline" or (not req.consent_to_use and not req.consent_to_disclose):
        return IRC7216ConsentReceipt(
            status="DECLINED_NO_PENALTY",
            consent_id=consent_id,
            tax_prep_services_unaffected=True,
            fti_benefits_transfer_authorized=False,
            consent_to_use=False,
            consent_to_disclose=False,
            signed_date=req.signed_date,
            expires_date=None,
            irc_7216_consent_token=None,
            kid=None,
            audit_event_sha256=audit_event_sha256,
            mandatory_notices=list(REV_PROC_2013_14_MANDATORY_NOTICES),
            plain_language_summary=(
                "You declined optional sec. 7216 consent. Your tax return preparation and "
                "e-filing proceed without penalty. Federal tax information remains blocked from "
                "cross-program benefits screening."
            ),
        )

    if req.consent_to_use and req.consent_to_disclose:
        raise ValueError(
            "26 CFR sec. 301.7216-3(a)(3)(iii) violation: Consent to Use and Consent to Disclose "
            "cannot be combined in one signed consent document; submit each consent separately."
        )

    if not req.taxpayer_electronic_signature.strip():
        raise ValueError(
            "Taxpayer electronic signature is required when granting sec. 7216 consent."
        )

    expires_dt = req.signed_date + timedelta(days=req.duration_days)
    ref_material = f"{req.taxpayer_name.strip().lower()}|{req.tax_year}|{jur}".encode()
    taxpayer_ref = hashlib.sha256(ref_material).hexdigest()

    payload = IRC7216ConsentTokenPayload(
        consent_id=consent_id,
        taxpayer_ref_sha256=taxpayer_ref,
        preparer_or_site_name=req.preparer_or_site_name.strip(),
        recipient_name=(
            req.recipient_name.strip()
            if req.consent_to_disclose
            else "Internal Tax-Site Use Only (No External Disclosure)"
        ),
        purpose=req.purpose.strip(),
        jurisdiction_code=jur,
        tax_year=req.tax_year,
        consent_to_use=req.consent_to_use,
        consent_to_disclose=req.consent_to_disclose,
        signed_date=req.signed_date.isoformat(),
        expires_date=expires_dt.isoformat(),
        kid=key_manager.kid,
    )
    jcs_bytes = canonicalize_jcs(payload.model_dump(mode="json"))
    sig = key_manager._priv.sign(jcs_bytes)
    token = f"irc7216.v1.{_b64u_encode(jcs_bytes)}.{_b64u_encode(sig)}"

    site_label = req.preparer_or_site_name.strip()
    purpose_label = req.purpose.strip()
    if req.consent_to_disclose:
        summary_text = (
            f"Voluntary Consent to Disclose recorded for {site_label} to share TY{req.tax_year} "
            f"tax return information with {req.recipient_name.strip()} through "
            f"{expires_dt.isoformat()} for: {purpose_label}"
        )
    else:
        summary_text = (
            f"Voluntary Consent to Use recorded for {site_label} to use TY{req.tax_year} "
            f"tax return information internally through {expires_dt.isoformat()} for: "
            f"{purpose_label} Consent to Disclose was NOT checked; FTI remains restricted "
            "to internal tax-site use."
        )

    return IRC7216ConsentReceipt(
        status="GRANTED",
        consent_id=consent_id,
        tax_prep_services_unaffected=True,
        fti_benefits_transfer_authorized=req.consent_to_disclose,
        consent_to_use=req.consent_to_use,
        consent_to_disclose=req.consent_to_disclose,
        signed_date=req.signed_date,
        expires_date=expires_dt,
        irc_7216_consent_token=token,
        kid=key_manager.kid,
        audit_event_sha256=audit_event_sha256,
        mandatory_notices=list(REV_PROC_2013_14_MANDATORY_NOTICES),
        plain_language_summary=summary_text,
    )


def verify_irc_7216_consent_token(
    token: str,
    *,
    as_of_date: date,
    jwks: dict[str, Any] | None = None,
    key_manager: OracleSigningKeyManager | None = None,
) -> IRC7216ConsentVerification:
    """Verifies an `irc7216.v1.<payload>.<sig>` token offline via JWKS or key_manager."""
    cleaned = token.strip()
    parts = cleaned.split(".")
    if len(parts) != 4 or parts[0] != "irc7216" or parts[1] != "v1":
        return IRC7216ConsentVerification(valid=False, reason="Malformed irc7216.v1 token format.")

    try:
        payload_bytes = _b64u_decode(parts[2])
        sig_bytes = _b64u_decode(parts[3])
        raw_obj = json.loads(payload_bytes.decode("utf-8"))
        payload = IRC7216ConsentTokenPayload.model_validate(raw_obj)
    except Exception:
        return IRC7216ConsentVerification(valid=False, reason="Invalid sec. 7216 token payload.")

    pub_key: Ed25519PublicKey | None = None
    if key_manager is not None and payload.kid == key_manager.kid:
        pub_key = key_manager._pub
    elif jwks is not None:
        for k in jwks.get("keys", []):
            if isinstance(k, dict) and k.get("kid") == payload.kid and k.get("crv") == "Ed25519":
                pub_key = Ed25519PublicKey.from_public_bytes(_b64u_decode(str(k.get("x", ""))))
                break

    if pub_key is None:
        return IRC7216ConsentVerification(valid=False, reason="Unknown signing key id (kid).")

    try:
        canonical = canonicalize_jcs(payload.model_dump(mode="json"))
        pub_key.verify(sig_bytes, canonical)
    except Exception:
        return IRC7216ConsentVerification(valid=False, reason="Ed25519 signature verification failed.")

    try:
        signed_dt = date.fromisoformat(payload.signed_date)
        exp_dt = date.fromisoformat(payload.expires_date)
    except ValueError:
        return IRC7216ConsentVerification(valid=False, reason="Invalid dates in sec. 7216 token.")

    if as_of_date < signed_dt:
        return IRC7216ConsentVerification(
            valid=False,
            reason=f"Consent not yet effective (signed {signed_dt.isoformat()}).",
            payload=payload,
        )
    if as_of_date > exp_dt:
        return IRC7216ConsentVerification(
            valid=False,
            reason=f"Consent expired on {exp_dt.isoformat()}.",
            payload=payload,
        )

    return IRC7216ConsentVerification(
        valid=True,
        reason="Verified Ed25519 sec. 7216 consent token.",
        consent_to_use=payload.consent_to_use,
        consent_to_disclose=payload.consent_to_disclose,
        allows_benefits_disclosure=payload.consent_to_disclose,
        payload=payload,
    )
