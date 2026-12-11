"""Read-only, source-linked public glossary from the v3 reference bundle."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from policy_system.repository import PolicyRepositoryProtocol

_UPSTREAM_BUNDLE_SHA256 = (
    "1b23b735b9a93dc2236052d13815960f638fed8a3c7043fd205c96571ddab96b"
)
_UPSTREAM_SUBSET_SHA256 = (
    "be7c2b188442aa10ff4468d3c9786d6a81041782d989da8e1138ab7c74a234c3"
)
_SOURCE_FILE_SHA256 = (
    "8e97e554dde03b0d2f2f3eb6fa2924abbd5c352eaa13d7137647ed84c31be48a"
)
_OFFICIAL_HOST_EXCEPTIONS = {"palegis.us"}


class GlossarySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: str = Field(default="us", min_length=2, max_length=12)
    q: str = Field(default="", max_length=100)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10000)


class UnknownGlossaryJurisdiction(ValueError):
    """Raised when a request is outside the packaged glossary jurisdictions."""

    def __init__(self, code: str, covered: list[str] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.covered = covered or []


def _is_official_https_source(url: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(host)
        and parsed.username is None
        and parsed.password is None
        and port in {None, 443}
        and (
            host.endswith(".gov")
            or host.endswith(".mil")
            or host in _OFFICIAL_HOST_EXCEPTIONS
            or host.endswith(".palegis.us")
        )
    )


def load_glossary_bundle(repo: PolicyRepositoryProtocol) -> dict[str, Any]:
    """Read the glossary rows and use them only after verifying their checksum."""
    raw = repo.read_glossary_bundle()

    metadata = raw.get("metadata")
    if not isinstance(metadata, dict) or (
        metadata.get("format_version") != "1"
        or metadata.get("upstream_package") != "plain-language-public-benefits-glossary-v3"
        or metadata.get("upstream_schema_version") != "3.0.0"
        or metadata.get("upstream_bundle_sha256") != _UPSTREAM_BUNDLE_SHA256
        or metadata.get("upstream_subset_sha256") != _UPSTREAM_SUBSET_SHA256
        or metadata.get("source_file_sha256") != _SOURCE_FILE_SHA256
    ):
        raise RuntimeError("The stored public glossary source or schema version changed.")

    expected_sha = raw.get("projection_sha256")
    check_copy = {key: value for key, value in raw.items() if key != "projection_sha256"}
    canonical = json.dumps(
        check_copy, indent=2, sort_keys=True, ensure_ascii=True
    ).encode("utf-8")
    actual_sha = hashlib.sha256(canonical).hexdigest()
    if not isinstance(expected_sha, str) or actual_sha != expected_sha:
        raise RuntimeError("The stored public glossary failed its SHA-256 check.")

    entries = raw.get("entries")
    bindings = raw.get("bindings")
    jurisdictions = raw.get("jurisdictions")
    if (
        not isinstance(entries, list)
        or not isinstance(bindings, list)
        or not isinstance(jurisdictions, list)
    ):
        raise RuntimeError("The stored public glossary has an invalid structure.")

    entry_ids = [entry.get("entry_id") for entry in entries if isinstance(entry, dict)]
    if len(entry_ids) != len(entries) or len(set(entry_ids)) != len(entry_ids):
        raise RuntimeError("The stored public glossary contains invalid or duplicate entries.")
    known_ids = set(entry_ids)
    if any(
        not isinstance(binding, dict) or binding.get("entry_id") not in known_ids
        for binding in bindings
    ):
        raise RuntimeError("The stored public glossary contains an unmatched source binding.")

    jurisdiction_codes = {
        item.get("jurisdiction_code"): item
        for item in jurisdictions
        if isinstance(item, dict) and isinstance(item.get("jurisdiction_code"), str)
    }
    if len(jurisdiction_codes) != len(jurisdictions):
        raise RuntimeError("The stored public glossary contains invalid jurisdictions.")
    if any(
        entry.get("jurisdiction_code") not in jurisdiction_codes
        for entry in entries
    ):
        raise RuntimeError("A glossary entry refers to an unknown jurisdiction.")
    return raw


def list_glossary_terms(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    query: str = "",
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Return public-facing terms with government source links; never expose staff notes."""
    bundle = load_glossary_bundle(repo)
    code = jurisdiction.strip().lower()
    jurisdiction_rows = {
        row["jurisdiction_code"]: row for row in bundle["jurisdictions"]
    }
    if code not in jurisdiction_rows:
        raise UnknownGlossaryJurisdiction(
            code,
            [
                f"{row.get('select_label') or row_code} ({row_code})"
                for row_code, row in jurisdiction_rows.items()
            ],
        )
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Glossary pagination values are outside the supported range.")

    chain: list[str] = []
    current: str | None = code
    while current:
        if current in chain or current not in jurisdiction_rows:
            raise RuntimeError("The glossary jurisdiction hierarchy is invalid.")
        chain.append(current)
        current = jurisdiction_rows[current].get("parent_code")

    entries = bundle["entries"]
    bindings_by_entry: dict[str, list[dict[str, Any]]] = {}
    for binding in bundle["bindings"]:
        bindings_by_entry.setdefault(binding["entry_id"], []).append(binding)

    replacement_by_base: dict[str, tuple[int, dict[str, Any]]] = {}
    for entry in entries:
        replacement_target = entry.get("replaces_entry_id")
        entry_jurisdiction = entry.get("jurisdiction_code")
        if not replacement_target or entry_jurisdiction not in chain or entry_jurisdiction == "us":
            continue
        rank = chain.index(entry_jurisdiction)
        previous = replacement_by_base.get(replacement_target)
        if previous is None or rank < previous[0]:
            replacement_by_base[replacement_target] = (rank, entry)

    normalized_query = query.strip().casefold()
    visible: list[dict[str, Any]] = []
    for entry in entries:
        entry_id = entry["entry_id"]
        entry_jurisdiction = entry["jurisdiction_code"]
        if entry_jurisdiction not in chain:
            continue
        if code in entry.get("not_used_in", []):
            continue
        if entry_id in replacement_by_base:
            continue

        sources = []
        for binding in bindings_by_entry.get(entry_id, []):
            url = binding.get("url", "")
            citation = binding.get("citation", "")
            if citation and _is_official_https_source(url):
                sources.append({"citation": citation, "url": url})
        if not sources:
            continue
        sources.sort(key=lambda source: (source["citation"].casefold(), source["url"]))

        public_entry = {
            "entry_id": entry_id,
            "term": entry.get("term", ""),
            "plain_term": entry.get("resident_plain_term", ""),
            "definition": entry.get("resident_definition", ""),
            "example": entry.get("resident_example", ""),
            "jurisdiction_code": entry_jurisdiction,
            "jurisdiction_label": jurisdiction_rows[entry_jurisdiction]["select_label"],
            "sources": sources,
        }
        if (
            not public_entry["term"]
            or not public_entry["plain_term"]
            or not public_entry["definition"]
        ):
            continue
        searchable = " ".join(
            (public_entry["term"], public_entry["plain_term"],
             public_entry["definition"], public_entry["example"])
        ).casefold()
        if normalized_query and normalized_query not in searchable:
            continue
        visible.append(public_entry)

    visible.sort(key=lambda item: (item["term"].casefold(), item["jurisdiction_label"].casefold()))
    return {
        "jurisdiction": code,
        "query": query.strip(),
        "total": len(visible),
        "limit": limit,
        "offset": offset,
        "items": visible[offset:offset + limit],
    }
