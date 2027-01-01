from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from policy_system import __version__
from policy_system.stored_records.repository import (
    ParameterRecord,
    PolicyRepositoryProtocol,
    verify_parameter_against_quote,
)
from policy_system.work_a_case.notices.generator import load_verified_glossary_subset

MONITORED_CFR_TITLES: tuple[int, ...] = (7, 20, 26, 42, 45)
TRACKED_FR_DOCUMENT_NUMBERS: tuple[str, ...] = (
    "2026-00755",
    "2026-08326",
    "2026-11094",
    "C1-2026-11094",
)

# "7 CFR Part 273" or "7 CFR sec. 273.9". One space run after "sec." (it was " *\s*", which
# matches the same text but lets the two runs trade spaces while backtracking).
_CFR_CITATION_RX = re.compile(r"\b(\d+)\s+C\.?F\.?R\.?\s*(?:Part\s*(\d+)|sec.\s*(\d+)\.(\d+))", re.IGNORECASE)

WindowClassification = Literal[
    "ACTIVE",
    "EXPIRING_SOON_NO_SUCCESSOR",
    "EXPIRED_NO_SUCCESSOR",
    "SCHEDULED_FUTURE",
    "UNVERIFIED",
]


class SourceApiUnavailableError(RuntimeError):
    """Raised when live eCFR or Federal Register APIs are unreachable or offline."""


class EcfrUnavailableError(SourceApiUnavailableError):
    """Raised when the live eCFR Versioner API v1 cannot be reached."""


class RegulatoryHttpPort(Protocol):
    def fetch_ecfr_titles(self) -> dict[str, Any]: ...

    def fetch_federal_register_documents(self, doc_numbers: list[str]) -> dict[str, dict[str, Any]]: ...


class UrllibRegulatoryHttpAdapter:
    """Production HTTP adapter polling eCFR Versioner API v1 and Federal Register API v1."""

    def __init__(self, timeout_seconds: float = 8.0) -> None:
        self._timeout = timeout_seconds

    def _get_json(self, url: str, err_cls: type[SourceApiUnavailableError], err_msg: str) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": f"tax-benefits-policy-system/{__version__}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return dict(json.loads(resp.read().decode("utf-8")))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
            raise err_cls(err_msg) from None

    def fetch_ecfr_titles(self) -> dict[str, Any]:
        return self._get_json(
            "https://www.ecfr.gov/api/versioner/v1/titles.json",
            EcfrUnavailableError,
            "Could not reach live eCFR Versioner API; staleness not checked.",
        )

    def fetch_federal_register_documents(self, doc_numbers: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for num in sorted(set(doc_numbers)):
            out[num] = self._get_json(
                f"https://www.federalregister.gov/api/v1/documents/{urllib.parse.quote(num)}.json",
                SourceApiUnavailableError,
                f"Could not reach live Federal Register API for document {num}; staleness not checked.",
            )
        return out


class ParameterWindowItem(BaseModel):
    param_id: str
    jurisdiction_code: str
    param_key: str
    dimension: str
    effective_from: date
    effective_to: date | None = None
    checked_date: date
    citation: str
    source_url: str
    status: WindowClassification
    days_until_expiry: int | None = None


class ParameterWindowAuditReport(BaseModel):
    as_of_date: date
    warn_within_days: int
    total_parameters_checked: int
    active_count: int
    expiring_soon_count: int
    expired_count: int
    scheduled_future_count: int
    deprecated_retired_count: int = 0
    pending_agency_publication_count: int = 0
    pending_agency_publications: list[dict[str, str]] = Field(default_factory=list)
    # Rows whose stored quote fails its SHA-256 check or does not contain the stored figure.
    unverified_count: int = 0
    unverified: list[ParameterWindowItem] = Field(default_factory=list)
    verification_scope: str = (
        "Quote checks test stored evidence integrity and value attestation, "
        "not whether the source remains legally current."
    )
    expiring_soon: list[ParameterWindowItem] = Field(default_factory=list)
    expired: list[ParameterWindowItem] = Field(default_factory=list)
    scheduled_future: list[ParameterWindowItem] = Field(default_factory=list)


class CfrStalenessFinding(BaseModel):
    source_kind: Literal["sql_parameter", "glossary_binding"]
    identifier: str
    jurisdiction_code: str
    cfr_title: int
    cfr_part: str
    cfr_section: str | None = None
    citation: str
    source_url: str
    last_verified_date: date
    ecfr_latest_amended_on: date | None = None
    ecfr_up_to_date_as_of: str | None = None
    status: Literal[
        "CURRENT",
        "STALE_AUTHORITY_REVIEW_REQUIRED",
        "UNKNOWN_TITLE_FAIL_CLOSED",
    ]


class FederalRegisterDocumentCheck(BaseModel):
    fr_document_number: str
    publication_date: str | None = None
    effective_on: str | None = None
    correction_of: str | None = None
    corrections_count: int = 0
    status: Literal[
        "CURRENT_INCORPORATED",
        "HAS_PUBLISHED_CORRECTIONS_VERIFY_INCORPORATION",
        "MISSING_DOCUMENT_PAYLOAD",
    ]


class RegulatoryStalenessReport(BaseModel):
    as_of_date: date
    # NOT_REQUESTED: the read-only report; no request went to eCFR or the Federal Register.
    live_api_status: Literal["LIVE_VERIFIED", "OFFLINE_SKIPPED", "NOT_REQUESTED"]
    offline_detail: str | None = None
    checked_cfr_items: int = 0
    current_cfr_count: int = 0
    stale_cfr_count: int = 0
    stale_cfr_findings: list[CfrStalenessFinding] = Field(default_factory=list)
    checked_fr_documents: int = 0
    fr_review_needed_count: int = 0
    federal_register_checks: list[FederalRegisterDocumentCheck] = Field(default_factory=list)
    parameter_windows: ParameterWindowAuditReport
    audit_event_id: str | None = None


# Words a correction's citation uses on a series' last row when the law itself ends the figure,
# as when a state income tax schedule has fewer brackets the next year (migration 037).
SERIES_ENDS_MARKER = "the figure ends here because the schedule has no such bracket after this date"
# The same for a figure whose rule was rescinded, as the federal CCDF co-payment cap was.
RULE_RESCINDED_MARKER = "the figure ends here because the rule that set it was rescinded"
# The same for a figure a later law replaced, as the Saver's Match replaced the Saver's Credit.
RULE_REPLACED_MARKER = "the figure ends here because a later law replaced the rule that set it"
LAW_ENDS_MARKERS = (SERIES_ENDS_MARKER, RULE_RESCINDED_MARKER, RULE_REPLACED_MARKER)


def _load_pending_publications(repo: PolicyRepositoryProtocol) -> list[dict[str, str]]:
    """Return pending_agency_publications rows from either the seed repo or PostgreSQL."""
    in_memory = getattr(repo, "pending_publications", None)
    if in_memory is not None:
        return list(in_memory)
    checkout = getattr(repo, "_checkout", None)
    if callable(checkout):
        from psycopg.rows import dict_row

        sql = (
            "SELECT publication_id, jurisdiction_code, param_key, dimension, "
            "pending_from::text AS pending_from, expected_release_window, "
            "governing_citation, agency_source_url "
            "FROM pending_agency_publications ORDER BY publication_id ASC;"
        )
        with checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql)
            return [
                {k: str(v) for k, v in row.items()}
                for row in cur.fetchall()
            ]
    return []


def audit_sql_parameter_windows(
    repo: PolicyRepositoryProtocol,
    as_of_date: date,
    warn_within_days: int = 60,
) -> ParameterWindowAuditReport:
    """
    Audits every bi-temporal parameter series in SQL parameters offline across staggered
    statutory calendars (Oct 1 SNAP FY, Jan 1 IRS TY, Q1 HHS FPL, July 1 Phila. Wage Tax).
    """
    all_params: list[ParameterRecord] = repo.list_all_parameter_records()
    deprecated_map: dict[tuple[str, str, str], date] = getattr(repo, 'deprecated_params', {})
    pending_pubs: list[dict[str, str]] = _load_pending_publications(repo)
    pending_keys = {(p['jurisdiction_code'], p['param_key'], p['dimension']) for p in pending_pubs}
    deprecated_count = 0
    by_series: dict[tuple[str, str, str], list[ParameterRecord]] = {}
    for rec in all_params:
        by_series.setdefault((rec.jurisdiction_code, rec.param_key, rec.dimension), []).append(rec)
    for series_list in by_series.values():
        series_list.sort(key=lambda r: r.effective_from)

    active_count = 0
    unverified: list[ParameterWindowItem] = [
        ParameterWindowItem(
            param_id=rec.param_id,
            jurisdiction_code=rec.jurisdiction_code,
            param_key=rec.param_key,
            dimension=rec.dimension,
            effective_from=rec.effective_from,
            effective_to=rec.effective_to,
            checked_date=rec.checked_date,
            citation=rec.citation,
            source_url=rec.source_url,
            status="UNVERIFIED",
        )
        for rec in all_params
        if not verify_parameter_against_quote(rec)[0]
    ]
    expiring_soon: list[ParameterWindowItem] = []
    expired: list[ParameterWindowItem] = []
    scheduled_future: list[ParameterWindowItem] = []

    for (_jur, _key, _dim), rows in sorted(by_series.items()):
        dep_dt = deprecated_map.get((_jur, _key, _dim))
        if dep_dt is not None and as_of_date >= dep_dt:
            deprecated_count += 1
            continue
        last = rows[-1]
        ends_by_law = last.effective_to is not None and any(
            marker in last.citation for marker in LAW_ENDS_MARKERS
        )
        if ends_by_law and last.effective_to is not None and as_of_date >= last.effective_to:
            # The law ended this figure, as when a tax schedule drops a bracket.
            deprecated_count += 1
            continue
        has_active_covering_as_of = any(
            r.effective_from <= as_of_date and (r.effective_to is None or as_of_date < r.effective_to)
            for r in rows
        )
        for idx, rec in enumerate(rows):
            if rec.effective_from > as_of_date:
                scheduled_future.append(
                    ParameterWindowItem(
                        param_id=rec.param_id,
                        jurisdiction_code=rec.jurisdiction_code,
                        param_key=rec.param_key,
                        dimension=rec.dimension,
                        effective_from=rec.effective_from,
                        effective_to=rec.effective_to,
                        checked_date=rec.checked_date,
                        citation=rec.citation,
                        source_url=rec.source_url,
                        status="SCHEDULED_FUTURE",
                    )
                )
                continue

            if rec.effective_to is not None and rec.effective_to <= as_of_date:
                if not has_active_covering_as_of and idx == len(rows) - 1:
                    if (_jur, _key, _dim) in pending_keys and as_of_date.year <= 2027:
                        continue
                    expired.append(
                        ParameterWindowItem(
                            param_id=rec.param_id,
                            jurisdiction_code=rec.jurisdiction_code,
                            param_key=rec.param_key,
                            dimension=rec.dimension,
                            effective_from=rec.effective_from,
                            effective_to=rec.effective_to,
                            checked_date=rec.checked_date,
                            citation=rec.citation,
                            source_url=rec.source_url,
                            status="EXPIRED_NO_SUCCESSOR",
                            days_until_expiry=(rec.effective_to - as_of_date).days,
                        )
                    )
                continue

            # Active on as_of_date
            active_count += 1
            if rec.effective_to is not None:
                days_left = (rec.effective_to - as_of_date).days
                has_contiguous_successor = any(
                    nxt.effective_from <= rec.effective_to and nxt.effective_from > rec.effective_from
                    for nxt in rows[idx + 1 :]
                )
                if days_left <= warn_within_days and not has_contiguous_successor:
                    if (_jur, _key, _dim) in pending_keys and as_of_date.year <= 2027:
                        continue
                    if ends_by_law and rec is last:
                        # The law ends the figure on this date; no successor is due.
                        continue
                    expiring_soon.append(
                        ParameterWindowItem(
                            param_id=rec.param_id,
                            jurisdiction_code=rec.jurisdiction_code,
                            param_key=rec.param_key,
                            dimension=rec.dimension,
                            effective_from=rec.effective_from,
                            effective_to=rec.effective_to,
                            checked_date=rec.checked_date,
                            citation=rec.citation,
                            source_url=rec.source_url,
                            status="EXPIRING_SOON_NO_SUCCESSOR",
                            days_until_expiry=days_left,
                        )
                    )

    return ParameterWindowAuditReport(
        as_of_date=as_of_date,
        warn_within_days=warn_within_days,
        total_parameters_checked=len(all_params),
        active_count=active_count,
        expiring_soon_count=len(expiring_soon),
        expired_count=len(expired),
        scheduled_future_count=len(scheduled_future),
        deprecated_retired_count=deprecated_count,
        pending_agency_publication_count=len(pending_pubs),
        pending_agency_publications=pending_pubs,
        unverified_count=len(unverified),
        unverified=unverified,
        expiring_soon=expiring_soon,
        expired=expired,
        scheduled_future=scheduled_future,
    )


def evaluate_ecfr_and_fr_payloads(
    repo: PolicyRepositoryProtocol,
    titles_payload: dict[str, Any],
    fr_docs_by_num: dict[str, dict[str, Any]],
) -> tuple[int, int, list[CfrStalenessFinding], list[FederalRegisterDocumentCheck]]:
    title_map: dict[int, dict[str, Any]] = {
        int(t["number"]): t
        for t in titles_payload.get("titles", [])
        if isinstance(t.get("number"), int)
    }

    checked_cfr = 0
    current_cfr = 0
    stale_findings: list[CfrStalenessFinding] = []

    # 1. Check all CFR-citing SQL parameters
    for rec in repo.list_all_parameter_records():
        m = _CFR_CITATION_RX.search(rec.citation)
        if not m:
            continue
        title_num = int(m.group(1))
        if title_num not in MONITORED_CFR_TITLES:
            continue
        part = m.group(2) or m.group(3) or ""
        sec = f"{m.group(3)}.{m.group(4)}" if m.group(3) and m.group(4) else None
        checked_cfr += 1
        t_info = title_map.get(title_num)
        if not t_info or not t_info.get("latest_amended_on"):
            stale_findings.append(
                CfrStalenessFinding(
                    source_kind="sql_parameter",
                    identifier=f"{rec.jurisdiction_code}:{rec.param_key}:{rec.dimension}",
                    jurisdiction_code=rec.jurisdiction_code,
                    cfr_title=title_num,
                    cfr_part=part,
                    cfr_section=sec,
                    citation=rec.citation,
                    source_url=rec.source_url,
                    last_verified_date=rec.checked_date,
                    status="UNKNOWN_TITLE_FAIL_CLOSED",
                )
            )
            continue
        amended_dt = date.fromisoformat(str(t_info["latest_amended_on"]))
        if amended_dt > rec.checked_date:
            stale_findings.append(
                CfrStalenessFinding(
                    source_kind="sql_parameter",
                    identifier=f"{rec.jurisdiction_code}:{rec.param_key}:{rec.dimension}",
                    jurisdiction_code=rec.jurisdiction_code,
                    cfr_title=title_num,
                    cfr_part=part,
                    cfr_section=sec,
                    citation=rec.citation,
                    source_url=rec.source_url,
                    last_verified_date=rec.checked_date,
                    ecfr_latest_amended_on=amended_dt,
                    ecfr_up_to_date_as_of=t_info.get("up_to_date_as_of"),
                    status="STALE_AUTHORITY_REVIEW_REQUIRED",
                )
            )
        else:
            current_cfr += 1

    # 2. Check Glossary v4.0.0 CFR bindings
    subset = load_verified_glossary_subset()
    entries_by_id = {e["entry_id"]: e for e in subset["entries"]}
    for b in subset["bindings"]:
        if b.get("authority_type") != "cfr" or b.get("cfr_title") is None:
            continue
        title_num = int(b["cfr_title"])
        if title_num not in MONITORED_CFR_TITLES:
            continue
        checked_cfr += 1
        ent = entries_by_id.get(b["entry_id"], {})
        jur_code = str(ent.get("jurisdiction_code", "us"))
        verified_dt = date.fromisoformat(str(b["last_verified_date"]))
        t_info = title_map.get(title_num)
        if not t_info or not t_info.get("latest_amended_on"):
            stale_findings.append(
                CfrStalenessFinding(
                    source_kind="glossary_binding",
                    identifier=str(b["binding_id"]),
                    jurisdiction_code=jur_code,
                    cfr_title=title_num,
                    cfr_part=str(b.get("cfr_part", "")),
                    cfr_section=str(b["cfr_section"]) if b.get("cfr_section") else None,
                    citation=str(b["citation_label"]),
                    source_url=str(b["authority_url"]),
                    last_verified_date=verified_dt,
                    status="UNKNOWN_TITLE_FAIL_CLOSED",
                )
            )
            continue
        amended_dt = date.fromisoformat(str(t_info["latest_amended_on"]))
        if amended_dt > verified_dt:
            stale_findings.append(
                CfrStalenessFinding(
                    source_kind="glossary_binding",
                    identifier=str(b["binding_id"]),
                    jurisdiction_code=jur_code,
                    cfr_title=title_num,
                    cfr_part=str(b.get("cfr_part", "")),
                    cfr_section=str(b["cfr_section"]) if b.get("cfr_section") else None,
                    citation=str(b["citation_label"]),
                    source_url=str(b["authority_url"]),
                    last_verified_date=verified_dt,
                    ecfr_latest_amended_on=amended_dt,
                    ecfr_up_to_date_as_of=t_info.get("up_to_date_as_of"),
                    status="STALE_AUTHORITY_REVIEW_REQUIRED",
                )
            )
        else:
            current_cfr += 1

    # 3. Check Federal Register API v1 document metadata & corrections
    glossary_fr_nums = [
        str(p["fr_document_number"])
        for p in subset.get("parameters", [])
        if p.get("fr_document_number")
    ]
    wanted_fr_nums = sorted(set(TRACKED_FR_DOCUMENT_NUMBERS) | set(glossary_fr_nums))
    fr_checks: list[FederalRegisterDocumentCheck] = []
    for num in wanted_fr_nums:
        doc = fr_docs_by_num.get(num)
        if doc is None:
            fr_checks.append(
                FederalRegisterDocumentCheck(
                    fr_document_number=num,
                    status="MISSING_DOCUMENT_PAYLOAD",
                )
            )
            continue
        corrs = list(doc.get("corrections") or [])
        fr_checks.append(
            FederalRegisterDocumentCheck(
                fr_document_number=num,
                publication_date=doc.get("publication_date"),
                effective_on=doc.get("effective_on"),
                correction_of=doc.get("correction_of"),
                corrections_count=len(corrs),
                status=(
                    "HAS_PUBLISHED_CORRECTIONS_VERIFY_INCORPORATION"
                    if len(corrs) > 0
                    else "CURRENT_INCORPORATED"
                ),
            )
        )

    return checked_cfr, current_cfr, stale_findings, fr_checks


def check_regulatory_sources(
    repo: PolicyRepositoryProtocol,
    as_of_date: date,
    warn_within_days: int = 60,
    http_port: RegulatoryHttpPort | None = None,
    allow_offline_fallback: bool = False,
    record_audit: bool = False,
    live: bool = True,
) -> RegulatoryStalenessReport:
    """
    Runs both the offline SQL parameter window audit and the live eCFR + Federal Register
    staleness check. When allow_offline_fallback=False (CLI check-sources mode), raises
    SourceApiUnavailableError so the CLI exits cleanly with return code 2 when air-gapped.
    When allow_offline_fallback=True (web UI /studio banner mode), returns OFFLINE_SKIPPED.
    """
    windows = audit_sql_parameter_windows(repo, as_of_date=as_of_date, warn_within_days=warn_within_days)
    if not live:
        return RegulatoryStalenessReport(
            as_of_date=as_of_date,
            live_api_status="NOT_REQUESTED",
            offline_detail=(
                "No request was sent to eCFR or the Federal Register. A signed-in administrator "
                "can run the live check."
            ),
            parameter_windows=windows,
        )
    adapter = http_port or UrllibRegulatoryHttpAdapter()
    subset = load_verified_glossary_subset()
    fr_nums = sorted(
        set(TRACKED_FR_DOCUMENT_NUMBERS)
        | {str(p["fr_document_number"]) for p in subset.get("parameters", []) if p.get("fr_document_number")}
    )

    try:
        titles_payload = adapter.fetch_ecfr_titles()
        fr_payloads = adapter.fetch_federal_register_documents(fr_nums)
    except SourceApiUnavailableError as exc:
        if not allow_offline_fallback:
            raise
        return RegulatoryStalenessReport(
            as_of_date=as_of_date,
            live_api_status="OFFLINE_SKIPPED",
            offline_detail=str(exc),
            parameter_windows=windows,
        )

    checked_cfr, current_cfr, stale_findings, fr_checks = evaluate_ecfr_and_fr_payloads(
        repo=repo,
        titles_payload=titles_payload,
        fr_docs_by_num=fr_payloads,
    )
    fr_issues = [c for c in fr_checks if c.status != "CURRENT_INCORPORATED"]

    audit_id: str | None = None
    if record_audit:
        audit_id = repo.record_audit_event(
            workflow_role="policy_editor",
            jurisdiction="us",
            as_of_date=as_of_date,
            as_of_recorded=datetime.now(UTC),
            input_payload={
                "action": "REGULATORY_STALENESS_AUDIT",
                "warn_within_days": warn_within_days,
                "monitored_cfr_titles": list(MONITORED_CFR_TITLES),
            },
            decision_output={
                "live_api_status": "LIVE_VERIFIED",
                "stale_cfr_count": len(stale_findings),
                "fr_review_needed_count": len(fr_issues),
                "expiring_soon_count": windows.expiring_soon_count,
                "expired_count": windows.expired_count,
            },
            citations_used=sorted({f.citation for f in stale_findings[:10]}),
        )

    return RegulatoryStalenessReport(
        as_of_date=as_of_date,
        live_api_status="LIVE_VERIFIED",
        checked_cfr_items=checked_cfr,
        current_cfr_count=current_cfr,
        stale_cfr_count=len(stale_findings),
        stale_cfr_findings=stale_findings,
        checked_fr_documents=len(fr_checks),
        fr_review_needed_count=len(fr_issues),
        federal_register_checks=fr_checks,
        parameter_windows=windows,
        audit_event_id=audit_id,
    )
