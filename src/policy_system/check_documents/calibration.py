"""SSOT 06: PercepLog and SNAP FNS-380-1 Quality Control Closed-Loop Calibration.

Connects verified FNS-380-1 payment-error aggregates from the dedicated SNAP Quality
Control Platform (ingested via signed SHA-256 digest attestation rather than direct
SNAPQCS v10.18 upload serialization) to demand-driven field extraction in evaluator.py,
one-way upward DOC-011 human-review thresholds in documents.py, and hash-chained
audit provenance in repository.py.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

DOC010_HARD_FLOOR_BPS = 4000
DOC011_BASE_FLOOR_BPS = 7000
DOC011_MAX_CEILING_BPS = 9500
WILSON_Z_99 = 2.326

# Element numbers and names from FNS Handbook 310 (through QC Policy Memo 26-06):
# 850.2 Time Limited Participation - 161, 1021 Wages and Salaries - 311,
# 1150 Shelter Deduction - 363, 1160 Standard Utility Allowance - 364,
# 1170 Medical Deduction - 365.
FNS_HANDBOOK_310_ELEMENT_NAMES: dict[str, str] = {
    "FNS-310-161": "Time Limited Participation",
    "FNS-310-311": "Wages and Salaries",
    "FNS-310-363": "Shelter Deduction",
    "FNS-310-364": "Standard Utility Allowance",
    "FNS-310-365": "Medical Deduction",
}

DEFAULT_ERROR_ELEMENT_SUBFIELDS: dict[str, tuple[str, ...]] = {
    "FNS-310-311": (
        "pay_period_start_date",
        "pay_period_end_date",
        "pay_frequency",
        "ytd_gross_cents",
    ),
    "FNS-310-363": ("lease_base_rent_cents",),
    "FNS-310-364": (
        "utility_obligation_type",
        "heating_cooling_indicator",
    ),
    # Work hours, a partner's certification of them and exemption proof decide the
    # able-bodied adult time limit, which Handbook 310 reviews under element 161.
    "FNS-310-161": (
        "hours_worked",
        "activity_period_month",
        "partner_certification_id",
        "exemption_code_evidence",
    ),
    "FNS-310-365": (
        "expense_recurring_flag",
        "out_of_pocket_net_of_reimbursement_cents",
    ),
}


class QCErrorCluster(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agency_id: str
    jurisdiction_code: str
    office_id: str = "statewide"
    fns_element_code: str
    rule_id: str
    field_name: str
    corroborating_subfields: tuple[str, ...] = ()
    sample_count: int = Field(ge=1)
    error_count_over_tolerance: int = Field(ge=0)
    tolerance_cents: int = Field(default=5900, ge=0)
    window_start: date
    window_end: date


class SignedQCDigestAttestation(BaseModel):
    """Signed FNS-380-1 aggregate digest exported by the dedicated SNAP QC Platform."""

    model_config = ConfigDict(extra="forbid")

    agency_id: str
    jurisdiction_code: str
    source_system: str = "snap-qc-platform"
    window_start: date
    window_end: date
    clusters: tuple[QCErrorCluster, ...]
    clusters_sha256: str = Field(min_length=64, max_length=64)
    hmac_sha256: str = Field(min_length=64, max_length=64)


class CalibrationRuleOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str
    field_name: str
    fns_element_code: str = "FNS-310-311"
    required_subfields: tuple[str, ...]
    doc011_threshold_bps: int = Field(ge=DOC011_BASE_FLOOR_BPS, le=DOC011_MAX_CEILING_BPS)
    cliff_buffer_bps: int = Field(default=500, ge=0, le=1500)
    wilson_lcb_bps: int = Field(ge=0, le=10000)

    @field_validator("doc011_threshold_bps")
    @classmethod
    def enforce_ratchet_floor(cls, v: int) -> int:
        return max(DOC011_BASE_FLOOR_BPS, min(DOC011_MAX_CEILING_BPS, v))


class CalibrationDecisionAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calibration_version: str
    agency_id: str
    jurisdiction_code: str
    applied_rule_ids: tuple[str, ...]
    expanded_fields: tuple[str, ...]
    effective_thresholds_bps: dict[str, int]
    source_qc_digest_sha256: str | None = None


class CalibrationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calibration_version: str
    agency_id: str
    jurisdiction_code: str
    as_of_date: date
    source_qc_digest_sha256: str | None = None
    overrides: tuple[CalibrationRuleOverride, ...] = ()

    def expand_target_fields(
        self,
        base_fields: set[str],
        active_rule_ids: set[str],
    ) -> tuple[set[str], tuple[str, ...]]:
        expanded = set(base_fields)
        added: list[str] = []
        for ov in self.overrides:
            if ov.rule_id in active_rule_ids or ov.field_name in expanded:
                for sub in ov.required_subfields:
                    if sub not in expanded:
                        expanded.add(sub)
                        added.append(sub)
        return expanded, tuple(sorted(added))

    def effective_doc011_bps(
        self,
        field_name: str,
        near_cliff_or_tolerance: bool = False,
    ) -> int:
        threshold = DOC011_BASE_FLOOR_BPS
        for ov in self.overrides:
            if ov.field_name == field_name:
                candidate = ov.doc011_threshold_bps + (
                    ov.cliff_buffer_bps if near_cliff_or_tolerance else 0
                )
                threshold = max(threshold, min(DOC011_MAX_CEILING_BPS, candidate))
        return threshold

    def build_decision_audit(
        self,
        base_fields: set[str],
        active_rule_ids: set[str],
        near_cliff_or_tolerance: bool = False,
    ) -> CalibrationDecisionAudit:
        expanded, added = self.expand_target_fields(base_fields, active_rule_ids)
        applied = sorted(
            {
                ov.rule_id
                for ov in self.overrides
                if ov.rule_id in active_rule_ids or ov.field_name in base_fields
            }
        )
        thresholds = {
            f: self.effective_doc011_bps(f, near_cliff_or_tolerance=near_cliff_or_tolerance)
            for f in sorted(expanded)
        }
        return CalibrationDecisionAudit(
            calibration_version=self.calibration_version,
            agency_id=self.agency_id,
            jurisdiction_code=self.jurisdiction_code,
            applied_rule_ids=tuple(applied),
            expanded_fields=added,
            effective_thresholds_bps=thresholds,
            source_qc_digest_sha256=self.source_qc_digest_sha256,
        )


def compute_wilson_lcb_bps(errors: int, total: int, z: float = WILSON_Z_99) -> int:
    """Computes one-sided 99% Wilson Lower Confidence Bound in basis points (0..10000)."""
    if total <= 0 or errors <= 0:
        return 0
    if errors > total:
        raise ValueError("error_count_over_tolerance cannot exceed sample_count.")
    p = errors / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p + z2 / (2.0 * total)
    margin = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    lcb = max(0.0, (center - margin) / denom)
    return int(round(lcb * 10000))


def build_override_from_cluster(
    cluster: QCErrorCluster,
    lcb_trigger_bps: int = 500,
) -> CalibrationRuleOverride | None:
    """Converts a QC error cluster exceeding the Wilson LCB trigger into an upward ratchet."""
    lcb_bps = compute_wilson_lcb_bps(cluster.error_count_over_tolerance, cluster.sample_count)
    if lcb_bps < lcb_trigger_bps:
        return None
    subfields = cluster.corroborating_subfields or DEFAULT_ERROR_ELEMENT_SUBFIELDS.get(
        cluster.fns_element_code, ()
    )
    tightened = min(DOC011_MAX_CEILING_BPS, DOC011_BASE_FLOOR_BPS + lcb_bps)
    return CalibrationRuleOverride(
        rule_id=cluster.rule_id,
        field_name=cluster.field_name,
        fns_element_code=cluster.fns_element_code,
        required_subfields=subfields,
        doc011_threshold_bps=tightened,
        cliff_buffer_bps=500,
        wilson_lcb_bps=lcb_bps,
    )


def canonical_clusters_sha256(clusters: tuple[QCErrorCluster, ...]) -> str:
    payload: list[dict[str, Any]] = [c.model_dump(mode="json") for c in clusters]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def sign_qc_digest_attestation(
    *,
    agency_id: str,
    jurisdiction_code: str,
    window_start: date,
    window_end: date,
    clusters: tuple[QCErrorCluster, ...],
    shared_secret: bytes,
) -> SignedQCDigestAttestation:
    c_sha = canonical_clusters_sha256(clusters)
    msg = (
        f"{agency_id}|{jurisdiction_code}|{window_start.isoformat()}|"
        f"{window_end.isoformat()}|{c_sha}"
    ).encode("ascii")
    mac = hmac.new(shared_secret, msg, hashlib.sha256).hexdigest()
    return SignedQCDigestAttestation(
        agency_id=agency_id,
        jurisdiction_code=jurisdiction_code,
        window_start=window_start,
        window_end=window_end,
        clusters=clusters,
        clusters_sha256=c_sha,
        hmac_sha256=mac,
    )


def verify_and_build_calibration_policy(
    attestation: SignedQCDigestAttestation,
    *,
    shared_secret: bytes,
    calibration_version: str,
    as_of_date: date,
    lcb_trigger_bps: int = 500,
) -> CalibrationPolicy:
    expected_c_sha = canonical_clusters_sha256(attestation.clusters)
    if not hmac.compare_digest(expected_c_sha, attestation.clusters_sha256):
        raise ValueError("QC digest attestation clusters_sha256 mismatch.")
    msg = (
        f"{attestation.agency_id}|{attestation.jurisdiction_code}|"
        f"{attestation.window_start.isoformat()}|{attestation.window_end.isoformat()}|"
        f"{attestation.clusters_sha256}"
    ).encode("ascii")
    expected_mac = hmac.new(shared_secret, msg, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_mac, attestation.hmac_sha256):
        raise PermissionError("QC digest attestation HMAC signature verification failed.")

    overrides: list[CalibrationRuleOverride] = []
    for cl in attestation.clusters:
        if cl.agency_id != attestation.agency_id or (
            cl.jurisdiction_code != attestation.jurisdiction_code
        ):
            raise ValueError("Cluster agency_id or jurisdiction_code does not match attestation.")
        ov = build_override_from_cluster(cl, lcb_trigger_bps=lcb_trigger_bps)
        if ov is not None:
            overrides.append(ov)

    return CalibrationPolicy(
        calibration_version=calibration_version,
        agency_id=attestation.agency_id,
        jurisdiction_code=attestation.jurisdiction_code,
        as_of_date=as_of_date,
        source_qc_digest_sha256=attestation.clusters_sha256,
        overrides=tuple(overrides),
    )
