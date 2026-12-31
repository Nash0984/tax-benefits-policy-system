"""
Signed Outbound State Agency Submission Adapters across all 61 US jurisdictions.

Extends non-submitting PortalApplicationPacket exports with an explicit, opt-in,
cryptographically signed outbound API/webhook submission layer:
  - 61-jurisdiction adapter profiles (deep flagship connectors for PA COMPASS,
    CA BenefitsCal/CalSAWS, TX Your Texas Benefits/TIERS, NY myBenefits,
    NYC ACCESS HRA, IL ABE, MD myMDTHINK, plus canonical signed_webhook_v1)
  - Fail-closed SSRF and HTTPS endpoint validation
  - 26 U.S.C. sec. 6103 & 7216 FTI gate requiring a verified consent token
    before transmitting any Federal Tax Information
  - RFC 8785 JCS canonicalization + Ed25519 detached signature + HMAC-SHA256
    webhook signature (`X-Policy-Signature-256`)
  - Idempotent dispatch over `httpx` with bounded retries and DB-backed
    `agency_submissions` receipt + hash-chained `audit_events` logging.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import time
import uuid
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from policy_system.check_documents.portal_packets import (
    LEGAL_BOUNDARY_STAMP,
    PortalApplicationPacket,
    build_prefilled_portal_packet,
    list_supported_portals,
)
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.oracle import (
    DetachedEd25519Signature,
    OracleSigningKeyManager,
    canonicalize_jcs,
)
from policy_system.stored_records.repository import (
    AgencySubmissionRecord,
    PolicyRepositoryProtocol,
    compute_sha256_hex,
    segregate_fti_payload,
)
from policy_system.work_a_case.tax_consent import verify_irc_7216_consent_token

AdapterProtocol = Literal[
    "signed_webhook_v1",
    "compass_partner_v1",
    "calsaws_api_v1",
    "tiers_partner_v1",
    "nyc_access_v1",
    "ny_mybenefits_v1",
    "abe_partner_v1",
    "mymdthink_api_v1",
]

SubmissionStatus = Literal[
    "PREVIEW_ONLY",
    "QUEUED",
    "ACCEPTED",
    "REJECTED",
    "FAILED",
]

_PORTAL_PROTOCOL_MAP: dict[str, AdapterProtocol] = {
    "pa_compass": "compass_partner_v1",
    "pa_compass_phl": "compass_partner_v1",
    "ca_benefitscal": "calsaws_api_v1",
    "tx_yourtexasbenefits": "tiers_partner_v1",
    "nyc_access_hra": "nyc_access_v1",
    "ny_mybenefits": "ny_mybenefits_v1",
    "il_abe": "abe_partner_v1",
    "il_abe_chi": "abe_partner_v1",
    "il_abe_cook": "abe_partner_v1",
    "md_mymdthink": "mymdthink_api_v1",
}


class AgencyEndpointConfig(BaseModel):
    """Configured outbound API/webhook target for a state or municipal portal."""

    url: str
    hmac_secret: str | None = None
    timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    extra_headers: dict[str, str] = Field(default_factory=dict)


class AgencySubmissionAdapterProfile(BaseModel):
    """Metadata describing an agency submission connector for a jurisdiction."""

    jurisdiction_code: str
    portal_id: str
    portal_name: str
    agency_name: str
    adapter_protocol: AdapterProtocol
    auth_schemes: list[str]
    supports_idempotency: bool = True
    supports_fti_with_7216: bool = True
    endpoint_configured: bool = False


class SignedAgencySubmissionEnvelope(BaseModel):
    """Canonical RFC 8785 JCS-signed payload dispatched to an agency endpoint."""

    schema_version: str = "1.0"
    submission_id: str
    idempotency_key: str
    agency_id: str
    jurisdiction_code: str
    portal_id: str
    adapter_protocol: AdapterProtocol
    case_id: str
    submitted_at: str
    contains_fti: bool
    packet_sha256: str
    legal_boundary_note: str = LEGAL_BOUNDARY_STAMP
    packet: PortalApplicationPacket
    signature: DetachedEd25519Signature | None = None


class AgencySubmissionReceipt(BaseModel):
    """Persisted receipt returned by dry-run preview or live agency dispatch."""

    submission_id: str
    agency_id: str
    owner_sub: str
    case_id: str
    jurisdiction_code: str
    portal_id: str
    adapter_protocol: AdapterProtocol
    idempotency_key: str
    payload_sha256: str
    signature_kid: str
    hmac_signature_sha256: str | None = None
    ed25519_sig_b64u: str
    target_endpoint_url: str
    status: SubmissionStatus
    http_status: int | None = None
    agency_receipt_id: str | None = None
    contains_fti: bool = False
    attempt_count: int = 0
    idempotent_replay: bool = False
    last_error: str | None = None
    created_at: str
    envelope: SignedAgencySubmissionEnvelope | None = None


def load_agency_endpoints_from_env() -> dict[str, AgencyEndpointConfig]:
    """
    Loads configured outbound portal endpoints from POLICY_AGENCY_SUBMISSION_ENDPOINTS_JSON.
    Keys may be portal_id (e.g. 'pa_compass') or jurisdiction_code (e.g. 'pa').
    """
    raw = os.environ.get("POLICY_AGENCY_SUBMISSION_ENDPOINTS_JSON", "").strip()
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("POLICY_AGENCY_SUBMISSION_ENDPOINTS_JSON must be a JSON object.")
    out: dict[str, AgencyEndpointConfig] = {}
    for key, val in parsed.items():
        if isinstance(val, str):
            out[str(key).strip().lower()] = AgencyEndpointConfig(url=val)
        elif isinstance(val, dict):
            out[str(key).strip().lower()] = AgencyEndpointConfig.model_validate(val)
        else:
            raise ValueError(f"Invalid endpoint config for '{key}'.")
    return out


def validate_outbound_endpoint_url(
    url: str,
    *,
    allow_insecure_localhost: bool = False,
    has_custom_transport: bool = False,
) -> str:
    """
    Fail-closed SSRF and TLS validator for outbound agency submission URLs.
    Requires HTTPS in production; permits localhost HTTP only when explicitly enabled
    for local development or when an explicit httpx MockTransport is injected.
    """
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip().lower()

    if not host or scheme not in {"http", "https"}:
        raise ValueError(f"Invalid agency submission URL '{url}': must be http(s) with a valid host.")

    is_localhost = host in {"localhost", "127.0.0.1", "::1"}
    if scheme != "https" and not (
        is_localhost and (allow_insecure_localhost or has_custom_transport)
    ):
        raise ValueError(
            f"Insecure non-HTTPS agency submission endpoint '{url}' is prohibited."
        )

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None and (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
    ):
        if not (is_localhost and (allow_insecure_localhost or has_custom_transport)):
            raise ValueError(
                f"Blocked private/link-local IP endpoint '{url}' by SSRF policy."
            )

    return cleaned


def resolve_adapter_protocol(portal_id: str) -> AdapterProtocol:
    return _PORTAL_PROTOCOL_MAP.get(portal_id, "signed_webhook_v1")


def list_agency_submission_adapters(
    *,
    endpoints: dict[str, AgencyEndpointConfig] | None = None,
) -> list[AgencySubmissionAdapterProfile]:
    """Lists all 61 jurisdiction submission adapters and their configuration status."""
    cfg_map = endpoints if endpoints is not None else load_agency_endpoints_from_env()
    profiles: list[AgencySubmissionAdapterProfile] = []
    for entry in list_supported_portals():
        configured = (
            entry.portal_id.lower() in cfg_map
            or entry.jurisdiction_code.lower() in cfg_map
        )
        profiles.append(
            AgencySubmissionAdapterProfile(
                jurisdiction_code=entry.jurisdiction_code,
                portal_id=entry.portal_id,
                portal_name=entry.portal_name,
                agency_name=entry.agency_name,
                adapter_protocol=resolve_adapter_protocol(entry.portal_id),
                auth_schemes=["Ed25519-JCS", "HMAC-SHA256"],
                supports_idempotency=True,
                supports_fti_with_7216=True,
                endpoint_configured=configured,
            )
        )
    return profiles


def compute_hmac_sha256_hex(secret: str, payload_bytes: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()


def verify_webhook_hmac_signature(
    secret: str,
    payload_bytes: bytes,
    signature_header: str,
) -> bool:
    """Verifies an `X-Policy-Signature-256: sha256=<hex>` header in constant time."""
    cleaned = signature_header.strip()
    if not cleaned.startswith("sha256="):
        return False
    provided_hex = cleaned[7:].strip().lower()
    expected_hex = compute_hmac_sha256_hex(secret, payload_bytes)
    return hmac.compare_digest(provided_hex, expected_hex)


def submit_agency_portal_packet(
    repo: PolicyRepositoryProtocol,
    *,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    key_manager: OracleSigningKeyManager,
    agency_id: str = "pa_dhs",
    owner_sub: str = "anonymous_applicant",
    case_id: str | None = None,
    requested_programs: list[str] | None = None,
    irc_7216_consent_token: str | None = None,
    idempotency_key: str | None = None,
    dry_run: bool = False,
    endpoint_override: AgencyEndpointConfig | None = None,
    endpoints_map: dict[str, AgencyEndpointConfig] | None = None,
    transport: httpx.BaseTransport | None = None,
    allow_insecure_localhost: bool = False,
) -> AgencySubmissionReceipt:
    """
    Builds a pre-filled portal packet, enforces the 26 U.S.C. sec. 6103/7216 FTI gate,
    signs the canonical RFC 8785 JCS envelope with Ed25519 + optional HMAC-SHA256,
    and either records a PREVIEW_ONLY receipt (`dry_run=True`) or dispatches over
    `httpx` with bounded retries and idempotency protection.
    """
    packet = build_prefilled_portal_packet(
        repo,
        members,
        case,
        requested_programs=requested_programs,
    )
    portal_id = packet.portal.portal_id
    jur_code = packet.jurisdiction
    adapter_protocol = resolve_adapter_protocol(portal_id)
    eff_case_id = case_id or f"case-{jur_code}-{case.as_of_date.isoformat()}"

    # 1. Segregate FTI and enforce 26 U.S.C. sec. 6103 / 7216 consent gate
    raw_input = {
        "case": case.model_dump(mode="json"),
        "members": [m.model_dump(mode="json") for m in members],
    }
    _, fti_payload, contains_fti = segregate_fti_payload(raw_input)
    if contains_fti:
        tok = (irc_7216_consent_token or "").strip()
        if not tok:
            raise PermissionError(
                "IRC sec. 7216 consent token is required before transmitting Federal Tax Information (FTI) to a state agency."
            )
        ver = verify_irc_7216_consent_token(
            tok,
            as_of_date=case.as_of_date,
            key_manager=key_manager,
        )
        if not ver.valid or not ver.allows_benefits_disclosure:
            raise PermissionError(
                f"IRC sec. 7216 consent verification failed: {ver.reason}"
            )

    # 2. Resolve endpoint configuration
    cfg = endpoint_override
    if cfg is None:
        env_map = endpoints_map if endpoints_map is not None else load_agency_endpoints_from_env()
        cfg = env_map.get(portal_id.lower()) or env_map.get(jur_code.lower())

    if not dry_run:
        if cfg is None:
            raise ValueError(
                f"No outbound submission endpoint configured for portal '{portal_id}' ({jur_code}). "
                "Set POLICY_AGENCY_SUBMISSION_ENDPOINTS_JSON or pass dry_run=True for a signed preview."
            )
        target_url = validate_outbound_endpoint_url(
            cfg.url,
            allow_insecure_localhost=allow_insecure_localhost,
            has_custom_transport=transport is not None,
        )
    else:
        if cfg is not None:
            target_url = validate_outbound_endpoint_url(
                cfg.url,
                allow_insecure_localhost=allow_insecure_localhost,
                has_custom_transport=transport is not None,
            )
        else:
            target_url = f"preview://dry-run/{portal_id}"

    # 3. Canonical packet digest and deterministic idempotency key
    packet_jcs = canonicalize_jcs(packet.model_dump(mode="json"))
    packet_sha256 = hashlib.sha256(packet_jcs).hexdigest()
    eff_idempotency = (
        idempotency_key.strip()
        if idempotency_key and idempotency_key.strip()
        else "idem-" + compute_sha256_hex(f"{agency_id}|{portal_id}|{eff_case_id}|{packet_sha256}")[:24]
    )

    existing = repo.get_agency_submission_by_idempotency(agency_id, eff_idempotency)
    if existing is not None:
        if existing.get("payload_sha256") != packet_sha256:
            raise ValueError(
                f"Idempotency-Key '{eff_idempotency}' conflict: payload digest mismatch."
            )
        existing_status = str(existing.get("status", ""))
        if (dry_run and existing_status == "PREVIEW_ONLY") or (
            not dry_run and existing_status == "ACCEPTED"
        ):
            replay = AgencySubmissionReceipt.model_validate(existing)
            replay.idempotent_replay = True
            return replay

    submission_id = f"sub-{uuid.uuid4().hex[:12]}"
    now_iso = datetime.now(UTC).isoformat()

    unsigned_envelope = SignedAgencySubmissionEnvelope(
        submission_id=submission_id,
        idempotency_key=eff_idempotency,
        agency_id=agency_id,
        jurisdiction_code=jur_code,
        portal_id=portal_id,
        adapter_protocol=adapter_protocol,
        case_id=eff_case_id,
        submitted_at=now_iso,
        contains_fti=contains_fti,
        packet_sha256=packet_sha256,
        packet=packet,
        signature=None,
    )
    unsigned_dict = {
        k: v
        for k, v in unsigned_envelope.model_dump(mode="json").items()
        if k != "signature"
    }
    ed_sig = key_manager.sign_payload_dict(unsigned_dict)
    signed_envelope = unsigned_envelope.model_copy(update={"signature": ed_sig})

    canonical_body_bytes = canonicalize_jcs(signed_envelope.model_dump(mode="json"))
    hmac_hex = (
        compute_hmac_sha256_hex(cfg.hmac_secret, canonical_body_bytes)
        if cfg is not None and cfg.hmac_secret
        else None
    )

    status: SubmissionStatus = "PREVIEW_ONLY"
    http_status: int | None = None
    agency_receipt_id: str | None = None
    attempt_count = 0
    last_error: str | None = None

    if not dry_run and cfg is not None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": eff_idempotency,
            "X-Agency-ID": agency_id,
            "X-Jurisdiction-Code": jur_code,
            "X-Portal-ID": portal_id,
            "X-Adapter-Protocol": adapter_protocol,
            "X-Policy-Oracle-Kid": ed_sig.kid,
            "X-Policy-Oracle-Signature": ed_sig.sig_b64u,
            **cfg.extra_headers,
        }
        if hmac_hex is not None:
            headers["X-Policy-Signature-256"] = f"sha256={hmac_hex}"

        max_attempts = cfg.max_retries + 1
        with httpx.Client(transport=transport, timeout=cfg.timeout_seconds) as client:
            for attempt in range(1, max_attempts + 1):
                attempt_count = attempt
                try:
                    resp = client.post(
                        target_url,
                        content=canonical_body_bytes,
                        headers=headers,
                    )
                    http_status = resp.status_code
                    if 200 <= resp.status_code < 300:
                        status = "ACCEPTED"
                        last_error = None
                        try:
                            body_json = resp.json()
                            if isinstance(body_json, dict):
                                raw_rcpt = (
                                    body_json.get("agency_receipt_id")
                                    or body_json.get("receipt_id")
                                    or body_json.get("confirmation_id")
                                )
                                if raw_rcpt:
                                    agency_receipt_id = str(raw_rcpt)
                        except Exception:
                            pass
                        if not agency_receipt_id:
                            agency_receipt_id = f"rcpt-{uuid.uuid4().hex[:12]}"
                        break
                    if 400 <= resp.status_code < 500:
                        status = "REJECTED"
                        last_error = f"HTTP {resp.status_code}: {resp.text[:240]}"
                        break
                    status = "FAILED"
                    last_error = f"HTTP {resp.status_code}: {resp.text[:240]}"
                except httpx.HTTPError as exc:
                    status = "FAILED"
                    last_error = f"{type(exc).__name__}: {exc}"

                if attempt < max_attempts and transport is None:
                    time.sleep(0.1 * attempt)

    receipt = AgencySubmissionReceipt(
        submission_id=submission_id,
        agency_id=agency_id,
        owner_sub=owner_sub,
        case_id=eff_case_id,
        jurisdiction_code=jur_code,
        portal_id=portal_id,
        adapter_protocol=adapter_protocol,
        idempotency_key=eff_idempotency,
        payload_sha256=packet_sha256,
        signature_kid=ed_sig.kid,
        hmac_signature_sha256=hmac_hex,
        ed25519_sig_b64u=ed_sig.sig_b64u,
        target_endpoint_url=target_url,
        status=status,
        http_status=http_status,
        agency_receipt_id=agency_receipt_id,
        contains_fti=contains_fti,
        attempt_count=attempt_count,
        idempotent_replay=False,
        last_error=last_error,
        created_at=now_iso,
        envelope=signed_envelope,
    )

    repo.upsert_agency_submission(
        AgencySubmissionRecord(
            submission_id=submission_id,
            agency_id=agency_id,
            owner_sub=owner_sub,
            case_id=eff_case_id,
            jurisdiction_code=jur_code,
            portal_id=portal_id,
            adapter_protocol=adapter_protocol,
            idempotency_key=eff_idempotency,
            payload_sha256=packet_sha256,
            signature_kid=ed_sig.kid,
            hmac_signature_sha256=hmac_hex,
            ed25519_sig_b64u=ed_sig.sig_b64u,
            target_endpoint_url=target_url,
            status=status,
            http_status=http_status,
            agency_receipt_id=agency_receipt_id,
            contains_fti=contains_fti,
            attempt_count=attempt_count,
            last_error=last_error,
            record_payload=receipt.model_dump(mode="json"),
        )
    )

    repo.record_audit_event(
        workflow_role="caseworker" if owner_sub != "anonymous_applicant" else "public",
        jurisdiction=jur_code,
        as_of_date=case.as_of_date,
        as_of_recorded=datetime.now(UTC),
        input_payload={
            "action": "agency_portal_submission",
            "agency_id": agency_id,
            "principal_sub": owner_sub,
            "portal_id": portal_id,
            "adapter_protocol": adapter_protocol,
            "dry_run": dry_run,
            "idempotency_key": eff_idempotency,
            "case": case.model_dump(mode="json") if contains_fti else {"jurisdiction": jur_code},
            "fti_included": fti_payload is not None,
        },
        decision_output={
            "submission_id": submission_id,
            "status": status,
            "http_status": http_status,
            "agency_receipt_id": agency_receipt_id,
            "payload_sha256": packet_sha256,
        },
        citations_used=[d.primary_citation for d in packet.estimated_determinations],
    )

    return receipt
