"""SSOT 07: Proof-Carrying MCP Oracle and RFC 8785 JCS Ed25519 Signing Engine.

Composes deterministic multi-program statutory evaluation, OR-Tools CP-SAT / Z3
minimal unsatisfiability proof localization, abductive recourse deltas, Glossary
v4.0.0 7-element CAPER due-process notices, IRS Pub. 1075 (26 U.S.C. secs. 6103
and 7216) FTI segregation, and hash-chained audit events into an offline-verifiable
Ed25519-signed ProofCarryingBundle.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import BaseModel, ConfigDict, Field

from policy_system import __version__
from policy_system.check_documents.calibration import CalibrationDecisionAudit, CalibrationPolicy
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_denial import prove_program_denial
from policy_system.decide_eligibility.verification.prover_models import AbductiveRecourseAction
from policy_system.decide_eligibility.verification.prover_recourse import (
    compute_minimal_abox_recourse,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol, segregate_fti_payload
from policy_system.work_a_case.notices.generator import generate_statutory_notice, lint_notice_text
from policy_system.work_a_case.notices.glossary import audit_notice_caper_v4, lint_notice_v4


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(seg: str) -> bytes:
    rem = len(seg) % 4
    padded = seg + ("=" * (4 - rem if rem else 0))
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _utf16_sort_key(s: str) -> list[int]:
    raw = s.encode("utf-16-be")
    return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw), 2)]


def canonicalize_jcs(value: Any) -> bytes:
    """RFC 8785 JSON Canonicalization Scheme (JCS) UTF-8 byte serializer."""

    def _ser(v: Any) -> str:
        if v is None:
            return "null"
        if v is True:
            return "true"
        if v is False:
            return "false"
        if isinstance(v, int):
            return str(v)
        if isinstance(v, float):
            if not math.isfinite(v):
                raise ValueError("RFC 8785 prohibits NaN and Infinity in JSON numbers.")
            # Whole numbers, including 0.0 and -0.0, print as integers ("0"), as RFC 8785 requires.
            if v.is_integer() and abs(v) < (1 << 53):
                return str(int(v))
            return json.dumps(v, allow_nan=False)
        if isinstance(v, str):
            return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if isinstance(v, (list, tuple)):
            return "[" + ",".join(_ser(item) for item in v) + "]"
        if isinstance(v, dict):
            sorted_items = sorted(
                ((str(k), val) for k, val in v.items()),
                key=lambda kv: _utf16_sort_key(kv[0]),
            )
            parts = [
                f"{json.dumps(k, ensure_ascii=False, separators=(',', ':'))}:{_ser(val)}"
                for k, val in sorted_items
            ]
            return "{" + ",".join(parts) + "}"
        raise TypeError(f"Unsupported type for RFC 8785 JCS: {type(v)!r}")

    return _ser(value).encode("utf-8")


class OracleCallerContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caller_sub: str = "mcp_external_adapter"
    locale: Literal["en", "es"] = "en"
    irc_7216_consent_token: str | None = None
    require_hitl_if_unconfirmed: bool = True


class OracleProveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agency_id: str = Field(min_length=2, max_length=64)
    jurisdiction_code: str = Field(min_length=2, max_length=8)
    as_of_date: date
    household_members: list[PersonFact] = Field(min_length=1)
    case_facts: DwellingAndCaseFacts
    requested_programs: list[str] = Field(
        default_factory=lambda: ["SNAP", "Medicaid", "EITC"]
    )
    caller_context: OracleCallerContext = Field(default_factory=OracleCallerContext)


class OracleFormalProofBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    solver_backend: str
    solver_status: str
    minimality_verified: bool
    violated_rule_ids: list[str] = Field(default_factory=list)
    violated_citations: list[str] = Field(default_factory=list)
    abductive_recourse: list[AbductiveRecourseAction] = Field(default_factory=list)


class OracleProgramDetermination(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program: str
    status: str
    monthly_amount_cents: int
    annual_amount_cents: int
    missing_fields: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    worksheet: list[WorksheetLine] = Field(default_factory=list)
    formal_proof: OracleFormalProofBlock | None = None


class OracleStatutoryNoticeBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goldberg_v_kelly_compliant: bool
    glossary_version: str = "4.0.0"
    glossary_jurisdictions_supported: int = 53
    caper_elements_verified: int
    caper_missing_elements: list[str] = Field(default_factory=list)
    readability_fk_grade: float
    spanish_fernandez_huerta: float | None = None
    lint_passed: bool
    plain_language_summary: str
    spanish_summary: str | None = None
    appeal_rights_block: str
    spanish_appeal_rights_block: str | None = None


class DetachedEd25519Signature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alg: Literal["Ed25519"] = "Ed25519"
    kid: str
    sig_b64u: str


class ProofCarryingBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bundle_version: str = "1.0.0"
    bundle_id: str
    issued_at_utc: str
    agency_id: str
    jurisdiction_code: str
    as_of_date: str
    household_size: int
    contains_fti: bool
    fti_purged_from_benefit_payload: bool
    programs_evaluated: list[str]
    inputs_sha256: str
    rules_version_sha256: str
    parameter_quotes_sha256: str
    audit_event_seq_id: int
    audit_event_sha256: str
    calibration_audit: CalibrationDecisionAudit | None = None
    determinations: list[OracleProgramDetermination]
    statutory_notice: OracleStatutoryNoticeBlock
    signature: DetachedEd25519Signature


class OracleSigningKeyManager:
    """Manages Ed25519 signing keypair and RFC 8037 OKP JWKS publication."""

    def __init__(
        self,
        private_key: Ed25519PrivateKey | None = None,
        kid: str = "aps-oracle-2026-12",
    ) -> None:
        seed_hex = os.environ.get("POLICY_SYSTEM_ORACLE_ED25519_SEED_HEX", "").strip()
        if private_key is not None:
            self._priv = private_key
        elif len(seed_hex) == 64:
            self._priv = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex))
        else:
            self._priv = Ed25519PrivateKey.generate()
        self._pub: Ed25519PublicKey = self._priv.public_key()
        self.kid = kid

    def public_key_raw(self) -> bytes:
        return self._pub.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    def export_jwks(self) -> dict[str, Any]:
        return {
            "keys": [
                {
                    "kty": "OKP",
                    "crv": "Ed25519",
                    "use": "sig",
                    "alg": "EdDSA",
                    "kid": self.kid,
                    "x": _b64u_encode(self.public_key_raw()),
                }
            ]
        }

    def sign_payload_dict(self, unsigned_payload: dict[str, Any]) -> DetachedEd25519Signature:
        jcs_bytes = canonicalize_jcs(unsigned_payload)
        sig = self._priv.sign(jcs_bytes)
        return DetachedEd25519Signature(
            alg="Ed25519",
            kid=self.kid,
            sig_b64u=_b64u_encode(sig),
        )


def verify_proof_carrying_bundle(
    bundle: ProofCarryingBundle | dict[str, Any],
    jwks: dict[str, Any],
) -> bool:
    """Verifies an Ed25519 RFC 8785 JCS signature offline against /.well-known/oracle-jwks.json."""
    raw_dict = (
        bundle.model_dump(mode="json") if isinstance(bundle, ProofCarryingBundle) else dict(bundle)
    )
    sig_block = raw_dict.get("signature")
    if not isinstance(sig_block, dict):
        return False
    kid = str(sig_block.get("kid", ""))
    sig_b64u = str(sig_block.get("sig_b64u", ""))
    if sig_block.get("alg") != "Ed25519" or not kid or not sig_b64u:
        return False

    keys = jwks.get("keys", [])
    matched_x: str | None = None
    for k in keys:
        if isinstance(k, dict) and k.get("kid") == kid and k.get("crv") == "Ed25519":
            matched_x = str(k.get("x", ""))
            break
    if not matched_x:
        return False

    unsigned = {k: v for k, v in raw_dict.items() if k != "signature"}
    try:
        pub = Ed25519PublicKey.from_public_bytes(_b64u_decode(matched_x))
        pub.verify(_b64u_decode(sig_b64u), canonicalize_jcs(unsigned))
        return True
    except Exception:
        return False


_TAX_PROGRAMS = frozenset(
    {
        "EITC",
        "Federal EITC",
        "State/Local EITC",
        "Child Tax Credit",
        "Additional Child Tax Credit",
        "VITA",
        "State Earned Income Tax Credit",
        "PA Schedule SP Tax Forgiveness",
        "Philadelphia Wage Tax Refund",
    }
)


def _normalize_program_alias(prog: str) -> str:
    if prog == "Federal EITC":
        return "EITC"
    return prog


def prove_and_notice_bundle(
    req: OracleProveRequest,
    *,
    repo: PolicyRepositoryProtocol,
    key_manager: OracleSigningKeyManager,
    calibration_policy: CalibrationPolicy | None = None,
) -> ProofCarryingBundle:
    """Executes the 6-step SSOT 07 Proof-Carrying MCP Oracle pipeline."""
    jur = req.jurisdiction_code.strip().lower()
    agency = req.agency_id.strip().lower()

    case = req.case_facts.model_copy(
        update={
            "jurisdiction": jur,
            "as_of_date": req.as_of_date,
        }
    )

    raw_input_dict: dict[str, Any] = {
        "agency_id": agency,
        "jurisdiction_code": jur,
        "as_of_date": req.as_of_date.isoformat(),
        "members": [m.model_dump(mode="json") for m in req.household_members],
        "case": case.model_dump(mode="json"),
        "requested_programs": list(req.requested_programs),
    }
    _op_payload, _fti_payload, contains_fti = segregate_fti_payload(raw_input_dict)
    raw_tok = (req.caller_context.irc_7216_consent_token or "").strip()
    if raw_tok.startswith("irc7216.v1."):
        from policy_system.work_a_case.tax_consent import verify_irc_7216_consent_token

        tok_ver = verify_irc_7216_consent_token(
            raw_tok,
            as_of_date=req.as_of_date,
            key_manager=key_manager,
        )
        consent_valid = bool(
            case.irc_7216_consent_signed and tok_ver.valid and tok_ver.allows_benefits_disclosure
        )
    else:
        consent_valid = bool(case.irc_7216_consent_signed and len(raw_tok) >= 16)

    fti_purged = not consent_valid
    benefit_members = req.household_members
    benefit_case = case
    if not consent_valid:
        benefit_case = case.model_copy(
            update={
                "federal_income_tax_liability_cents": None,
                "federal_tax_refund_cents": None,
                "irc_7216_consent_signed": False,
            }
        )

    evaluator = MultiProgramEvaluator(repo)
    known_jurs = {j.code for j in repo.list_jurisdictions()}
    if jur not in known_jurs:
        det_list = [
            OracleProgramDetermination(
                program=prog,
                status="OUT_OF_SCOPE",
                monthly_amount_cents=0,
                annual_amount_cents=0,
                citations=[],
                worksheet=[],
                formal_proof=None,
            )
            for prog in req.requested_programs
        ]
        summary_en = (
            f"Jurisdiction {jur.upper()} is outside loaded rules. "
            "Confirm current eligibility rules with your state or local benefits agency."
        )
        appeal_en = (
            "This jurisdiction is outside the loaded rule catalog. "
            "Check with your state or local benefits agency for eligibility rules and any appeal rights."
        )
        out_lint = lint_notice_text([summary_en, appeal_en], language="en", jurisdiction="ALL")
        notice_block = OracleStatutoryNoticeBlock(
            goldberg_v_kelly_compliant=False,
            caper_elements_verified=0,
            caper_missing_elements=["jurisdiction_out_of_scope"],
            readability_fk_grade=float(out_lint.flesch_kincaid_grade),
            lint_passed=bool(out_lint.passed),
            plain_language_summary=summary_en,
            appeal_rights_block=appeal_en,
        )
        active_params: list[Any] = []
    else:
        eval_ben = evaluator.evaluate_all(benefit_members, benefit_case)
        eval_tax = evaluator.evaluate_all(req.household_members, case)

        ben_by_prog = {d.program: d for d in eval_ben.results}
        tax_by_prog = {d.program: d for d in eval_tax.results}

        selected_dets: list[ProgramDetermination] = []
        for raw_prog in req.requested_programs:
            prog_name = _normalize_program_alias(raw_prog)
            if prog_name in _TAX_PROGRAMS and prog_name in tax_by_prog:
                selected_dets.append(tax_by_prog[prog_name])
            elif prog_name in ben_by_prog:
                selected_dets.append(ben_by_prog[prog_name])
        if not selected_dets:
            selected_dets = list(eval_ben.results[:3])

        det_list = []
        primary_notice_prog = selected_dets[0].program
        first_denied_selected = False
        for d in selected_dets:
            proof_block: OracleFormalProofBlock | None = None
            if d.status == "INELIGIBLE":
                t_mem = req.household_members if d.program in _TAX_PROGRAMS else benefit_members
                t_case = case if d.program in _TAX_PROGRAMS else benefit_case
                z3p = prove_program_denial(
                    repo=repo,
                    program=d.program,
                    members=t_mem,
                    case=t_case,
                )
                rec = compute_minimal_abox_recourse(
                    repo,
                    jurisdiction=jur,
                    as_of_date=req.as_of_date,
                    unsat_rule_ids=list(z3p.violated_rule_ids),
                    reported_monthly_income_cents=sum(
                        (m.monthly_wages_cents or 0) for m in t_mem
                    ),
                )
                proof_block = OracleFormalProofBlock(
                    solver_backend=z3p.solver_backend,
                    solver_status=z3p.solver_status,
                    minimality_verified=z3p.minimality_verified,
                    violated_rule_ids=list(z3p.violated_rule_ids),
                    violated_citations=list(z3p.violated_citations),
                    abductive_recourse=list(rec.actions),
                )
                if not first_denied_selected:
                    primary_notice_prog = d.program
                    first_denied_selected = True

            det_list.append(
                OracleProgramDetermination(
                    program=d.program,
                    status=d.status,
                    monthly_amount_cents=d.monthly_amount_cents,
                    annual_amount_cents=d.annual_amount_cents,
                    missing_fields=list(d.missing_fields),
                    citations=list(d.citations),
                    worksheet=list(d.worksheet),
                    formal_proof=proof_block,
                )
            )

        notice_case = case if primary_notice_prog in _TAX_PROGRAMS else benefit_case
        notice_members = (
            req.household_members if primary_notice_prog in _TAX_PROGRAMS else benefit_members
        )
        stat_notice = generate_statutory_notice(
            repo,
            primary_notice_prog,
            notice_members,
            notice_case,
            language="bilingual",
        )
        base_summary_en = " ".join(
            [stat_notice.action_headline, *stat_notice.plain_reason_paragraphs]
        ).strip()
        cites_str = ", ".join(
            re.sub(r"\b[Ss]ec\.\s+", "", c) for c in stat_notice.statutory_citations
        )
        summary_en = f"{base_summary_en} Rules: {cites_str}." if cites_str else base_summary_en
        summary_es = (
            " ".join(
                [
                    *(
                        [stat_notice.spanish_action_headline]
                        if stat_notice.spanish_action_headline
                        else []
                    ),
                    *stat_notice.spanish_reason_paragraphs,
                ]
            ).strip()
            or None
        )
        returned_en_notice = (
            f"{summary_en} {stat_notice.fair_hearing_and_appeal_rights}".strip()
        )
        caper_rep = audit_notice_caper_v4(
            returned_en_notice,
            jurisdiction_code=jur,
            is_adverse=(stat_notice.notice_type == "DENIAL"),
        )
        v4_lint = lint_notice_v4(
            base_summary_en,
            language="en",
            jurisdiction_code=jur,
            as_of_date=req.as_of_date.isoformat(),
        )
        fh_score = (
            stat_notice.spanish_lint_report.fernandez_huerta_score
            if stat_notice.spanish_lint_report is not None
            else None
        )
        notice_block = OracleStatutoryNoticeBlock(
            goldberg_v_kelly_compliant=bool(
                stat_notice.lint_report.passed and caper_rep["missing_count"] == 0
            ),
            caper_elements_verified=int(caper_rep["present_count"]),
            caper_missing_elements=list(caper_rep["missing_elements"]),
            readability_fk_grade=float(stat_notice.lint_report.flesch_kincaid_grade),
            spanish_fernandez_huerta=fh_score,
            lint_passed=bool(stat_notice.lint_report.passed and v4_lint["passed"]),
            plain_language_summary=summary_en,
            spanish_summary=summary_es,
            appeal_rights_block=stat_notice.fair_hearing_and_appeal_rights,
            spanish_appeal_rights_block=stat_notice.spanish_fair_hearing_and_appeal_rights,
        )

        all_params = repo.list_all_parameter_records()
        chain_codes = set(repo.jurisdiction_chain(jur))
        active_params = [
            p
            for p in all_params
            if p.jurisdiction_code in chain_codes
            and p.effective_from <= req.as_of_date
            and (p.effective_to is None or req.as_of_date < p.effective_to)
        ]

    inputs_sha = hashlib.sha256(canonicalize_jcs(raw_input_dict)).hexdigest()
    quote_concat = "|".join(
        sorted(
            f"{p.jurisdiction_code}:{p.param_key}:{p.dimension}:{p.quote_sha256}"
            for p in active_params
        )
    )
    param_quotes_sha = hashlib.sha256(quote_concat.encode("ascii")).hexdigest()
    rules_sha = hashlib.sha256(
        f"tbps-v{__version__}|{jur}|{len(active_params)}|{param_quotes_sha}".encode("ascii")
    ).hexdigest()

    cal_audit: CalibrationDecisionAudit | None = None
    if calibration_policy is not None:
        plan = evaluator.compute_demand_driven_target_fields(
            req.household_members,
            case,
            requested_programs=req.requested_programs,
        )
        cal_audit = calibration_policy.build_decision_audit(
            base_fields=set(plan.target_fields),
            active_rule_ids={
                r_id
                for d_item in det_list
                if d_item.formal_proof is not None
                for r_id in d_item.formal_proof.violated_rule_ids
            },
        )

    decision_summary = {
        "agency_id": agency,
        "programs": {d.program: d.status for d in det_list},
        "parameter_quotes_sha256": param_quotes_sha,
    }
    audit_jur = jur if jur in known_jurs else "us"
    event_sha256 = repo.record_audit_event(
        workflow_role="mcp_client",
        jurisdiction=audit_jur,
        as_of_date=req.as_of_date,
        as_of_recorded=datetime.now(UTC),
        input_payload=raw_input_dict,
        decision_output=decision_summary,
        citations_used=sorted({c for d in det_list for c in d.citations}),
    )
    audit_rows: list[Any] = getattr(repo, "audit_log", [])
    seq_id = len(audit_rows) if audit_rows else 1

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    bundle_id = f"pcb_{uuid.uuid4().hex[:16].upper()}"

    unsigned_bundle: dict[str, Any] = {
        "bundle_version": "1.0.0",
        "bundle_id": bundle_id,
        "issued_at_utc": now_iso,
        "agency_id": agency,
        "jurisdiction_code": jur,
        "as_of_date": req.as_of_date.isoformat(),
        "household_size": len(req.household_members),
        "contains_fti": contains_fti,
        "fti_purged_from_benefit_payload": fti_purged,
        "programs_evaluated": [d.program for d in det_list],
        "inputs_sha256": inputs_sha,
        "rules_version_sha256": rules_sha,
        "parameter_quotes_sha256": param_quotes_sha,
        "audit_event_seq_id": seq_id,
        "audit_event_sha256": event_sha256,
        "calibration_audit": cal_audit.model_dump(mode="json") if cal_audit else None,
        "determinations": [d.model_dump(mode="json") for d in det_list],
        "statutory_notice": notice_block.model_dump(mode="json"),
    }
    sig = key_manager.sign_payload_dict(unsigned_bundle)
    return ProofCarryingBundle(**unsigned_bundle, signature=sig)
