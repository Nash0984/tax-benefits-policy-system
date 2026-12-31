from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    pass


WorkflowRole = Literal[
    "caseworker",
    "navigator",
    "vita_preparer",
    "public",
    "mcp_client",
    "policy_editor",
]

ParameterUnit = Literal[
    "cents",
    "bps",
    "ppm",
    "count",
    "boolean_int",
    "months",
    "years",
]

GENESIS_AUDIT_HASH = "0" * 64

_FTI_CASE_KEYS = frozenset(
    {
        "federal_income_tax_liability_cents",
        "federal_tax_refund_cents",
        "months_since_tax_refund_receipt",
        "irc_7216_consent_signed",
        "has_amt_qbi_cap_gains_or_itemized_deductions",
        "fti_form_type",
        "masked_tin_last4",
        "w2_box1_wages_cents",
        "w2_box2_fed_withheld_cents",
        "w2_box16_state_wages_cents",
        "w2_box17_state_tax_cents",
        "w2_box18_local_wages_cents",
        "w2_box19_local_tax_cents",
        "f1095a_slcsp_annual_cents",
        "f1095a_aptc_annual_cents",
    }
)

_FTI_MEMBER_KEYS = frozenset(
    {
        "claimed_as_dependent_by",
        "non_custodial_form_8332_release",
        "annual_investment_income_cents",
        "schedule_c_net_profit_cents",
        "schedule_c_expenses_cents",
        "has_schedule_c_inventory_or_employees",
        "has_rental_or_k1_income",
        "tax_filer_status",
    }
)


class JurisdictionRecord(BaseModel):
    code: str
    parent_code: str | None = None
    name: str
    level: str


class PolicyChapterRecord(BaseModel):
    chapter_id: str
    slug: str
    program: str
    jurisdiction_code: str
    citation: str
    title: str
    effective_from: date
    effective_to: date | None = None
    public_summary: str
    practitioner_guide: str
    verbatim_authority: str
    source_url: str


class ParameterRecord(BaseModel):
    param_id: str
    chapter_id: str
    jurisdiction_code: str
    param_key: str
    dimension: str
    value_int: int
    unit: ParameterUnit
    effective_from: date
    effective_to: date | None = None
    citation: str
    source_quote: str
    source_url: str
    checked_date: date
    quote_sha256: str


class MissingParameterError(KeyError, ValueError):
    """A rule read a figure that has no value on the date it was asked for.

    It is a ``ValueError`` so the callers that already skip a program whose figures are
    missing on a date (they catch ``ValueError``) skip it here too, and a ``KeyError`` so
    code that looks a figure up and catches ``KeyError`` keeps working.
    """


class ResolvedParameters(dict[tuple[str, str], "ParameterRecord"]):
    """The figures found for one jurisdiction and date, keyed by (param_key, dimension).

    Reading a figure that is not here raises ``MissingParameterError`` with the figure
    and the date, in place of a bare ``KeyError``. ``in``, ``get`` and iteration work as
    for any ``dict``.
    """

    def __init__(
        self,
        records: dict[tuple[str, str], ParameterRecord] | None = None,
        *,
        jurisdiction: str = "",
        as_of: date | None = None,
    ) -> None:
        super().__init__(records or {})
        self.jurisdiction = jurisdiction
        self.as_of = as_of

    def __missing__(self, key: tuple[str, str]) -> ParameterRecord:
        param_key, dimension = key
        where = f" for {self.jurisdiction}" if self.jurisdiction else ""
        when = f" on {self.as_of.isoformat()}" if self.as_of else ""
        raise MissingParameterError(f"No {param_key} ({dimension}) figure{where}{when}.")


class ChapterRevisionDraft(BaseModel):
    slug: str
    program: str
    jurisdiction_code: str
    citation: str
    title: str
    effective_from: date
    effective_to: date | None = None
    public_summary: str
    practitioner_guide: str
    verbatim_authority: str
    source_url: str


class AuditEventRecord(BaseModel):
    event_id: str
    sequence_id: int
    workflow_role: WorkflowRole
    jurisdiction_code: str
    as_of_date: date
    as_of_recorded: datetime
    contains_fti: bool
    operational_payload: dict[str, Any]
    fti_payload: dict[str, Any] | None = None
    decision_output: dict[str, Any]
    citations_used: list[str] = Field(default_factory=list)
    prev_event_sha256: str
    event_sha256: str


class AgencySubmissionRecord(BaseModel):
    """One agency portal submission as stored; ``record_payload`` is the stored receipt."""

    model_config = ConfigDict(frozen=True)

    submission_id: str
    agency_id: str
    owner_sub: str
    case_id: str
    jurisdiction_code: str
    portal_id: str
    adapter_protocol: str
    idempotency_key: str
    payload_sha256: str
    signature_kid: str
    hmac_signature_sha256: str | None
    ed25519_sig_b64u: str
    target_endpoint_url: str
    status: str
    http_status: int | None
    agency_receipt_id: str | None
    contains_fti: bool
    attempt_count: int
    last_error: str | None
    record_payload: dict[str, Any]


class AuditChainVerificationReport(BaseModel):
    valid: bool
    checked_events: int
    fti_events_count: int
    first_broken_sequence_id: int | None = None
    detail: str


def compute_sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def segregate_fti_payload(
    input_payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
    """
    Segregates Federal Tax Information (26 U.S.C. sec. 6103 / IRS Pub. 1075) fields from
    general public-benefits operational screening fields at audit write time.
    """
    operational: dict[str, Any] = {}
    fti: dict[str, Any] = {}

    for key, val in input_payload.items():
        if key == "case" and isinstance(val, dict):
            op_case: dict[str, Any] = {}
            fti_case: dict[str, Any] = {}
            for ck, cv in val.items():
                if ck in _FTI_CASE_KEYS and cv is not None and cv is not False:
                    fti_case[ck] = cv
                else:
                    op_case[ck] = cv
            operational["case"] = op_case
            if fti_case:
                fti["case"] = fti_case
        elif key == "members" and isinstance(val, list):
            op_members: list[dict[str, Any]] = []
            fti_members: list[dict[str, Any]] = []
            for item in val:
                if isinstance(item, dict):
                    op_m: dict[str, Any] = {}
                    fti_m: dict[str, Any] = {"person_id": item.get("person_id")}
                    has_m_fti = False
                    for mk, mv in item.items():
                        if mk in _FTI_MEMBER_KEYS and mv not in (None, False, 0):
                            fti_m[mk] = mv
                            has_m_fti = True
                        elif mk not in _FTI_MEMBER_KEYS:
                            op_m[mk] = mv
                    op_members.append(op_m)
                    if has_m_fti:
                        fti_members.append(fti_m)
            operational["members"] = op_members
            if fti_members:
                fti["members"] = fti_members
        elif key in _FTI_CASE_KEYS and val is not None and val is not False:
            fti[key] = val
        else:
            operational[key] = val

    has_fti = len(fti) > 0
    return operational, (fti if has_fti else None), has_fti


def compute_audit_event_digest(
    sequence_id: int,
    prev_event_sha256: str,
    workflow_role: str,
    jurisdiction_code: str,
    as_of_date: date,
    contains_fti: bool,
    operational_payload: dict[str, Any],
    fti_payload: dict[str, Any] | None,
    decision_output: dict[str, Any],
) -> str:
    op_str = json.dumps(operational_payload, sort_keys=True, default=str)
    fti_str = "" if fti_payload is None else json.dumps(fti_payload, sort_keys=True, default=str)
    dec_str = json.dumps(decision_output, sort_keys=True, default=str)
    canonical = (
        f"{sequence_id}|{prev_event_sha256}|{workflow_role}|{jurisdiction_code}|"
        f"{as_of_date.isoformat()}|{str(contains_fti).lower()}|{op_str}|{fti_str}|{dec_str}"
    )
    return compute_sha256_hex(canonical)


_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _number_in_words(number: int) -> str:
    """A whole number from 1 to 999 in words, as US regulations write it ("one hundred thirty")."""
    hundreds, rest = divmod(number, 100)
    parts = [f"{_ONES[hundreds]} hundred"] if hundreds else []
    if rest >= 20:
        tens, ones = divmod(rest, 10)
        parts.append(_TENS[tens] + (f"-{_ONES[ones]}" if ones else ""))
    elif rest:
        parts.append(_ONES[rest])
    return " ".join(parts)


def candidate_quote_literals(value_int: int, unit: ParameterUnit) -> list[str]:
    """Builds exact surface forms expected inside a primary-source quote for value_int."""
    candidates: list[str] = []
    if unit == "cents":
        abs_val = abs(value_int)
        sign = "-" if value_int < 0 else ""
        dollars, rem = divmod(abs_val, 100)
        if rem == 0:
            candidates.extend(
                [
                    f"{sign}${dollars:,}",
                    f"{sign}${dollars}",
                    f"{sign}${dollars:,}.00",
                    f"{sign}${dollars}.00",
                    f"{sign}{dollars:,}",
                    f"{sign}{dollars}",
                ]
            )
        else:
            candidates.extend(
                [
                    f"{sign}${dollars:,}.{rem:02d}",
                    f"{sign}${dollars}.{rem:02d}",
                    f"{sign}{dollars:,}.{rem:02d}",
                    f"{sign}{dollars}.{rem:02d}",
                ]
            )
    elif unit == "bps":
        if value_int % 100 == 0:
            whole_pct = value_int // 100
            candidates.extend(
                [
                    f"{whole_pct}%",
                    f"{whole_pct} percent",
                    f"{whole_pct}.0%",
                    f"{whole_pct}.00%",
                ]
            )
            if 0 < whole_pct < 100:
                dec = f"{whole_pct / 100:.2f}"
                candidates.extend([dec, dec.lstrip("0")])
            if whole_pct == 50:
                # Regulations often write the fraction out, as 20 CFR 416.1112(c)(7) does.
                candidates.extend(["one-half", "one half"])
            if 0 < whole_pct < 1000:
                # And the percent in words, as Ohio Admin. Code 5101:4-2-02 writes
                # "two hundred per cent".
                words = _number_in_words(whole_pct)
                candidates.extend([f"{words} percent", f"{words} per cent"])
        else:
            pct_f = value_int / 100
            candidates.extend(
                [
                    f"{pct_f:g}%",
                    f"{pct_f:.2f}%",
                    f"{pct_f:g} percent",
                    f"{pct_f:.2f} percent",
                ]
            )
    elif unit == "ppm":
        pct_ppm = value_int / 10_000
        dec_ppm = value_int / 1_000_000
        candidates.extend(
            [
                f"{pct_ppm:g}%",
                f"{pct_ppm:.1f}%",
                f"{pct_ppm:.2f}%",
                f"{pct_ppm:.3f}%",
                f"{pct_ppm:.4f}%",
                f"{pct_ppm:g} percent",
                f"{pct_ppm:.2f} percent",
                f"{pct_ppm:.3f} percent",
                # Rate tables print "5.75 %", ".25%" and ".014" too.
                f"{pct_ppm:g} %",
                f"{pct_ppm:g}%".lstrip("0") if pct_ppm < 1 else f"{pct_ppm:g}%",
                f"{dec_ppm:g}".lstrip("0") if dec_ppm < 1 else f"{dec_ppm:g}",
                f"{dec_ppm:g}",
                f"{dec_ppm:.6f}".rstrip("0").rstrip("."),
                f"x{dec_ppm:g}",
            ]
        )
    elif unit == "months":
        candidates.append(str(value_int))
        month_names = {
            1: "January",
            2: "February",
            3: "March",
            4: "April",
            5: "May",
            6: "June",
            7: "July",
            8: "August",
            9: "September",
            10: "October",
            11: "November",
            12: "December",
        }
        if value_int in month_names:
            candidates.append(month_names[value_int])
    else:
        candidates.append(str(value_int))
    return candidates


def quote_contains_literal(quote: str, literal: str) -> bool:
    """Checks whether literal appears in quote on standalone numeric boundaries."""
    escaped = re.escape(literal)
    pattern = rf"(?<![0-9A-Za-z.]){escaped}(?![0-9])"
    return re.search(pattern, quote, flags=re.IGNORECASE) is not None


def verify_parameter_against_quote(param: ParameterRecord) -> tuple[bool, str]:
    """
    Verifies both SHA-256 digest integrity of source_quote and that the stored figure
    is literally attested inside source_quote.

    The answer depends only on the fields passed to the check below, so it is remembered
    for each set of them: every page shows the quote-verified count of all active
    parameters, and checking them all again took about 300 ms per page.
    """
    return _verify_quote(
        param.param_key,
        param.dimension,
        param.source_quote,
        param.quote_sha256,
        param.value_int,
        param.unit,
    )


@lru_cache(maxsize=32768)
def _verify_quote(
    param_key: str,
    dimension: str,
    source_quote: str,
    quote_sha256: str,
    value_int: int,
    unit: ParameterUnit,
) -> tuple[bool, str]:
    if not source_quote.strip():
        return False, f"Parameter {param_key} ({dimension}) has empty source_quote."
    expected_hash = compute_sha256_hex(source_quote)
    if quote_sha256 != expected_hash:
        return (
            False,
            f"Parameter {param_key} ({dimension}) quote_sha256 mismatch "
            f"(expected {expected_hash}, got {quote_sha256}).",
        )
    if unit == "boolean_int":
        # A yes or no figure (1 or 0) has no number to find in its quote; the hash above still binds it.
        return True, "Verified against quote_sha256; a yes or no figure has no number in its quote."
    literals = candidate_quote_literals(value_int, unit)
    if any(quote_contains_literal(source_quote, lit) for lit in literals):
        return True, "Verified against source_quote and quote_sha256."
    return (
        False,
        f"Parameter {param_key} ({dimension}) value {value_int} ({unit}) "
        f"not found in source_quote: {source_quote!r}",
    )


def active_parameters_by_chapter(
    repo: PolicyRepositoryProtocol, as_of: date
) -> dict[str, list[ParameterRecord]]:
    """Every active chapter's active parameters, keyed by chapter id, from one snapshot read.

    Gives the same rows, in the same order, as ``list_chapter_parameters`` called once per
    active chapter, without a database query per chapter. The PostgreSQL repository serves
    the snapshot from its cache until a parameter or chapter row changes.
    """
    _, _, params = repo.active_provenance_snapshot(as_of)
    grouped: dict[str, list[ParameterRecord]] = {}
    for param in params:
        grouped.setdefault(param.chapter_id, []).append(param)
    return grouped


class PolicyRepositoryProtocol(Protocol):
    """Dependency-inverted bi-temporal repository contract."""

    def list_jurisdictions(self) -> list[JurisdictionRecord]: ...

    def jurisdiction_chain(self, code: str) -> list[str]: ...

    def list_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[PolicyChapterRecord]: ...

    def count_chapters_by_jurisdiction(
        self,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> dict[str, int]: ...

    def active_provenance_snapshot(
        self,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> tuple[int, list[str], list[ParameterRecord]]: ...

    def get_chapter_by_slug(
        self,
        slug: str,
        as_of: date,
        jurisdiction: str,
        as_of_recorded: datetime | None = None,
    ) -> PolicyChapterRecord | None: ...

    def list_chapter_addresses(self, as_of: date) -> list[tuple[str, str]]: ...

    def search_manual(
        self,
        query: str,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
        limit: int = 5,
    ) -> list[PolicyChapterRecord]: ...

    def resolve_parameters(
        self,
        jurisdiction: str,
        as_of: date,
        keys_and_dimensions: list[tuple[str, str]],
        as_of_recorded: datetime | None = None,
    ) -> ResolvedParameters: ...

    def list_chapter_parameters(
        self,
        chapter_id: str,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]: ...

    def list_all_parameter_records(
        self,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]: ...

    def publish_chapter_revision(
        self,
        draft: ChapterRevisionDraft,
    ) -> PolicyChapterRecord: ...

    def record_audit_event(
        self,
        workflow_role: WorkflowRole,
        jurisdiction: str,
        as_of_date: date,
        as_of_recorded: datetime,
        input_payload: dict[str, Any],
        decision_output: dict[str, Any],
        citations_used: list[str],
    ) -> str: ...

    def verify_audit_chain(self) -> AuditChainVerificationReport: ...

    def upsert_intake_session(
        self,
        *,
        session_id: str,
        agency_id: str,
        jurisdiction_code: str,
        as_of_date: date,
        turn_count: int,
        session_payload: dict[str, Any],
        owner_sub: str = "anonymous_applicant",
    ) -> None: ...

    def get_intake_session(
        self,
        session_id: str,
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> dict[str, Any] | None: ...

    def upsert_document_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None: ...

    def list_document_submissions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def upsert_document_ingestion_job(self, job_payload: dict[str, Any]) -> None: ...

    def get_document_ingestion_job(self, job_id: str) -> dict[str, Any] | None: ...

    def list_document_ingestion_jobs(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def claim_document_ingestion_jobs(
        self,
        *,
        worker_id: str,
        batch_size: int,
        now_utc: datetime,
        visibility_timeout_seconds: int,
    ) -> list[dict[str, Any]]: ...

    def upsert_fti_extraction(
        self,
        *,
        fti_extraction_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None: ...

    def list_fti_extractions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def upsert_qc_review(
        self,
        *,
        review_id: str,
        agency_id: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None: ...

    def list_qc_reviews(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def upsert_agency_submission(self, record: AgencySubmissionRecord) -> None: ...

    def get_agency_submission(
        self,
        submission_id: str,
        *,
        agency_id: str | None = None,
    ) -> dict[str, Any] | None: ...

    def get_agency_submission_by_idempotency(
        self,
        agency_id: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None: ...

    def list_agency_submissions(
        self,
        *,
        agency_id: str | None = None,
        jurisdiction_code: str | None = None,
    ) -> list[dict[str, Any]]: ...


