"""Read-only policy-window checks and explicit, advisory source-change checks."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from http.client import HTTPException as HttpProtocolError
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from policy_system.repository import (
    ParameterRecord,
    PolicyRepositoryProtocol,
    verify_parameter_against_quote,
)


class ParameterWindow(BaseModel):
    param_id: str
    jurisdiction: str
    key: str
    dimension: str
    effective_from: date
    effective_to: date | None
    quote_verified: bool
    status: Literal[
        "ACTIVE",
        "EXPIRING_SOON_NO_SUCCESSOR",
        "EXPIRED_NO_SUCCESSOR",
        "SCHEDULED_FUTURE",
        "HISTORICAL",
        "UNVERIFIED",
    ]


class WindowReport(BaseModel):
    as_of_date: date
    warn_within_days: int
    counts: dict[str, int]
    parameters: list[ParameterWindow]
    verification_scope: str = (
        "Quote checks test stored evidence integrity and value attestation, "
        "not whether the source remains legally current."
    )


def audit_parameter_windows(
    repo: PolicyRepositoryProtocol, as_of: date, warn_days: int = 60
) -> WindowReport:
    return _audit_parameter_records(repo.list_parameter_versions(), as_of, warn_days)


def _audit_parameter_records(
    records: list[ParameterRecord], as_of: date, warn_days: int
) -> WindowReport:
    if not 0 <= warn_days <= 3660:
        raise ValueError("Warning horizon must be between 0 and 3660 days.")
    series: dict[tuple[str, str, str], list[ParameterRecord]] = defaultdict(list)
    for parameter in records:
        series[
            (parameter.jurisdiction_code, parameter.param_key, parameter.dimension)
        ].append(parameter)
    windows = []
    for records in series.values():
        verified = {p.param_id: verify_parameter_against_quote(p)[0] for p in records}
        active_exists = any(
            verified[p.param_id]
            and p.effective_from <= as_of
            and (p.effective_to is None or as_of < p.effective_to)
            for p in records
        )
        latest_past_end = max(
            (p.effective_to for p in records if p.effective_to and p.effective_to <= as_of),
            default=None,
        )
        for p in records:
            status: Any
            if not verified[p.param_id]:
                status = "UNVERIFIED"
            elif p.effective_from > as_of:
                status = "SCHEDULED_FUTURE"
            elif p.effective_to is not None and p.effective_to <= as_of:
                status = (
                    "EXPIRED_NO_SUCCESSOR"
                    if not active_exists and p.effective_to == latest_past_end
                    else "HISTORICAL"
                )
            elif (
                p.effective_to is not None
                and (p.effective_to - as_of).days <= warn_days
                and not any(
                    verified[n.param_id] and n.effective_from == p.effective_to for n in records
                )
            ):
                status = "EXPIRING_SOON_NO_SUCCESSOR"
            else:
                status = "ACTIVE"
            windows.append(
                ParameterWindow(
                    param_id=p.param_id,
                    jurisdiction=p.jurisdiction_code,
                    key=p.param_key,
                    dimension=p.dimension,
                    effective_from=p.effective_from,
                    effective_to=p.effective_to,
                    quote_verified=verified[p.param_id],
                    status=status,
                )
            )
    return WindowReport(
        as_of_date=as_of,
        warn_within_days=warn_days,
        counts=dict(Counter(p.status for p in windows)),
        parameters=windows,
    )


class SourceApiUnavailableError(Exception):
    """An official source could not be checked; never equivalent to current."""


class RegulatoryHttpPort(Protocol):
    def get_json(self, url: str) -> dict[str, Any]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


class UrllibRegulatoryHttpAdapter:
    def get_json(self, url: str) -> dict[str, Any]:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc not in {"www.ecfr.gov", "www.federalregister.gov"}
            or parsed.username is not None
            or parsed.fragment
        ):
            raise ValueError("Only official regulatory API addresses are allowed.")
        request = urllib.request.Request(
            url, headers={"Accept": "application/json", "User-Agent": "PolicySourceMonitor/1.0"}
        )
        try:
            opener = urllib.request.build_opener(_NoRedirect())
            with opener.open(request, timeout=8) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise SourceApiUnavailableError(
                        "Official API response exceeded the size limit."
                    )
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise SourceApiUnavailableError(
                        "Official API returned an unexpected format."
                    )
                return payload
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, HttpProtocolError) as exc:
            raise SourceApiUnavailableError(
                "Official regulatory API could not be checked."
            ) from exc


class SourceFinding(BaseModel):
    source: str
    citation: str
    checked_date: date
    latest_change: date | None = None
    up_to_date_as_of: date | None = None
    status: Literal["REVIEW_REQUIRED", "NO_NEWER_CHANGE_REPORTED", "UNAVAILABLE", "NOT_CHECKED"]
    affected_parameter_ids: list[str] = Field(default_factory=list)
    detail: str


class SourceReport(BaseModel):
    scanned_at: datetime
    live_api_status: Literal["COMPLETE", "PARTIAL", "OFFLINE_SKIPPED", "NOT_REQUESTED"]
    parameter_windows: WindowReport
    findings: list[SourceFinding]
    unmonitored_parameter_ids: list[str] = Field(default_factory=list)
    scope: str = (
        "CFR-title changes are broad review signals, not proof that a particular rule changed. "
        "Owning chapter references use the linked parameter's stored verification date. "
        "State/local sources and unrecognized federal citations are not checked by this monitor. "
        "This report never publishes rules or changes eligibility results."
    )


def _api_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def check_regulatory_sources(
    repo: PolicyRepositoryProtocol,
    as_of: date,
    warn_days: int = 60,
    *,
    live: bool = False,
    http: RegulatoryHttpPort | None = None,
) -> SourceReport:
    records = repo.list_parameter_versions()
    chapters = {c.chapter_id: c for c in repo.list_chapter_versions()}
    groups: dict[tuple[str, str, date], list[str]] = defaultdict(list)
    for p in records:
        chapter = chapters.get(p.chapter_id)
        citation = p.citation + ("; " + chapter.citation if chapter else "")
        source_urls = [p.source_url] + ([chapter.source_url] if chapter else [])
        for title in re.findall(r"\b(\d+)\s+C\.?F\.?R\.?\b", citation, re.IGNORECASE):
            groups[("ecfr", title, p.checked_date)].append(p.param_id)
        for url in source_urls:
            for doc in re.findall(r"/documents/\d{4}/\d{2}/\d{2}/(\d{4}-\d+)/", url + "/"):
                groups[("fr", doc, p.checked_date)].append(p.param_id)
    client = http or UrllibRegulatoryHttpAdapter()
    cache: dict[str, dict[str, Any] | None] = {}
    failures = 0
    successes = 0
    findings = []
    for (kind, key, checked), ids in sorted(groups.items()):
        url = (
            "https://www.ecfr.gov/api/versioner/v1/titles.json"
            if kind == "ecfr"
            else f"https://www.federalregister.gov/api/v1/documents/{key}.json"
        )
        changed = None
        up_to_date = None
        status: Any = "NOT_CHECKED"
        detail = "Live source check was not requested."
        if live:
            if url not in cache:
                try:
                    cache[url] = client.get_json(url)
                    successes += 1
                except SourceApiUnavailableError:
                    cache[url] = None
                    failures += 1
            payload = cache[url]
            if payload is None:
                status = "UNAVAILABLE"
                detail = "Official API could not be checked; currency is unknown."
            elif kind == "ecfr":
                titles = payload.get("titles")
                title_row = next(
                    (row for row in titles if isinstance(row, dict)
                     and str(row.get("number")) == key),
                    None,
                ) if isinstance(titles, list) else None
                changed = _api_date(title_row.get("latest_amended_on")) if title_row else None
                up_to_date = _api_date(title_row.get("up_to_date_as_of")) if title_row else None
                if changed is None:
                    status = "UNAVAILABLE"
                    detail = "The API did not provide a valid amendment date for this title."
                elif changed <= checked and (up_to_date is None or up_to_date < checked):
                    status = "UNAVAILABLE"
                    detail = "API coverage does not reach the stored verification date."
                else:
                    status = "REVIEW_REQUIRED" if changed > checked else "NO_NEWER_CHANGE_REPORTED"
                    detail = (
                        "Title-level signal only; inspect the cited section "
                        "before changing a rule."
                    )
            else:
                corrections = payload.get("corrections", [])
                dates = [_api_date(payload.get("publication_date"))]
                if isinstance(corrections, list):
                    dates.extend(
                        _api_date(row.get("publication_date"))
                        for row in corrections if isinstance(row, dict)
                    )
                changed = max((day for day in dates if day is not None), default=None)
                if changed is None:
                    status = "UNAVAILABLE"
                    detail = "The API did not provide a valid publication or correction date."
                else:
                    status = "REVIEW_REQUIRED" if changed > checked else "NO_NEWER_CHANGE_REPORTED"
                    detail = (
                        "Review the published document and any corrections "
                        "against the stored rule."
                    )
        findings.append(SourceFinding(
            source=url,
            citation=f"{key} CFR" if kind == "ecfr" else f"Federal Register {key}",
            checked_date=checked,
            latest_change=changed,
            up_to_date_as_of=up_to_date,
            status=status,
            affected_parameter_ids=sorted(set(ids)),
            detail=detail,
        ))
    unavailable = any(f.status == "UNAVAILABLE" for f in findings)
    live_status: Any = "NOT_REQUESTED"
    if live:
        live_status = (
            "OFFLINE_SKIPPED" if failures and not successes
            else "PARTIAL" if unavailable
            else "COMPLETE"
        )
    return SourceReport(
        scanned_at=datetime.now(UTC),
        live_api_status=live_status,
        parameter_windows=_audit_parameter_records(records, as_of, warn_days),
        findings=findings,
        unmonitored_parameter_ids=sorted(
            {p.param_id for p in records}
            - {param_id for ids in groups.values() for param_id in ids}
        ),
    )
