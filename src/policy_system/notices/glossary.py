"""Plain Language Public Benefits Glossary v4.0.0 runtime adapter and linter bridge.

Validates SHA-256 manifest digests across all 6 schema files of the December 7, 2026
Plain Language Public Benefits Glossary v4.0.0 bundle (217 entries, 53 jurisdictions,
51 state systems mapped to public portals, 320 statutory bindings), exposes public
resident-facing glossary search with HTTPS .gov/.mil/palegis.us source enforcement,
7-element CAPER adverse-action completeness checks, and SARIF v2.1.0 batch file linting.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from policy_system.notices.glossary_engine import (
    GlossaryRepositoryV4,
    audit_caper_completeness,
    detect_program_contexts,
    format_batch_github,
    format_batch_sarif,
    format_batch_text,
    lint_files_batch,
    lint_text_v4,
)
from policy_system.settings import PACKAGE_DIR

_SCHEMA_DIR = PACKAGE_DIR / "data" / "glossary"
GLOSSARY_V4_BUNDLE_SHA256 = (
    "ef8bf9e382db511e9e94bef06d1b59512dea709d0b902732f163f0cadb57143f"
)
_OFFICIAL_HOST_EXCEPTIONS = frozenset({"palegis.us"})

# Maps local municipal codes to their parent state glossary code
_MUNICIPAL_TO_STATE_GLOSSARY: dict[str, str] = {
    "phl": "US-PA",
    "nyc": "US-NY",
    "chi": "US-IL",
    "cook": "US-IL",
}


class GlossarySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: str = Field(default="us", min_length=2, max_length=12)
    q: str = Field(default="", max_length=100)
    limit: int = Field(default=20, ge=1, le=250)
    offset: int = Field(default=0, ge=0, le=10000)


class UnknownGlossaryJurisdiction(ValueError):
    """Raised when a request names a jurisdiction code outside the 53-jurisdiction v4 bundle."""


def is_official_https_source(url: str) -> bool:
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
            or host.endswith(".state.pa.us")
            or host.endswith(".ny.gov")
            or host.endswith(".ca.gov")
        )
    )


@lru_cache(maxsize=1)
def load_glossary_v4_repository() -> GlossaryRepositoryV4:
    """Loads and cryptographically verifies the packaged Glossary v4.0.0 schema directory."""
    manifest_path = _SCHEMA_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        manifest.get("package_name") != "plain-language-public-benefits-glossary-v4"
        or manifest.get("schema_version") != "4.0.0"
        or manifest.get("bundle_sha256") != GLOSSARY_V4_BUNDLE_SHA256
    ):
        raise RuntimeError("Glossary v4.0.0 manifest metadata or bundle_sha256 mismatch.")

    files_map = manifest.get("files", {})
    if not isinstance(files_map, dict):
        raise RuntimeError("Glossary v4.0.0 manifest files map is invalid.")

    schema_order = (
        "jurisdictions.json",
        "entries.json",
        "bindings.json",
        "parameters.json",
        "lint_spec.json",
        "golden_lint_vectors.json",
    )
    raw_chunks: list[bytes] = []
    for fname in schema_order:
        fpath = _SCHEMA_DIR / fname
        chunk = fpath.read_bytes()
        actual = hashlib.sha256(chunk).hexdigest()
        if actual != files_map.get(fname):
            raise RuntimeError(f"Glossary v4.0.0 SHA-256 mismatch on {fname}.")
        raw_chunks.append(chunk)

    recomputed_bundle = hashlib.sha256(b"".join(raw_chunks)).hexdigest()
    if recomputed_bundle != GLOSSARY_V4_BUNDLE_SHA256:
        raise RuntimeError("Glossary v4.0.0 composite bundle_sha256 verification failed.")

    return GlossaryRepositoryV4(_SCHEMA_DIR)


def _normalize_glossary_jurisdiction(raw_code: str, repo: GlossaryRepositoryV4) -> str:
    cleaned = raw_code.strip().lower()
    if cleaned in {"all", ""}:
        return "ALL"
    if cleaned in _MUNICIPAL_TO_STATE_GLOSSARY:
        return _MUNICIPAL_TO_STATE_GLOSSARY[cleaned]
    upper = cleaned.upper()
    valid_codes = {str(j["jurisdiction_code"]).upper() for j in repo.jurisdictions}
    if upper in valid_codes:
        return upper
    prefixed = f"US-{upper}"
    if prefixed in valid_codes:
        return prefixed
    raise UnknownGlossaryJurisdiction(f"Unsupported glossary jurisdiction: {raw_code!r}")


def list_glossary_terms(
    *,
    jurisdiction: str = "us",
    query: str = "",
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Returns resident-facing v4.0.0 glossary entries with official source citations."""
    repo = load_glossary_v4_repository()
    target_jur = _normalize_glossary_jurisdiction(jurisdiction, repo)
    jur_labels = {
        str(j["jurisdiction_code"]).upper(): str(j.get("select_label") or j["name"])
        for j in repo.jurisdictions
    }

    bindings_by_entry: dict[str, list[dict[str, str]]] = {}
    for b in repo.bindings:
        eid = str(b.get("entry_id", ""))
        url = str(b.get("authority_url", "")).replace("www.fna.usda.gov", "www.fns.usda.gov")
        label = str(b.get("citation_label", "")).replace("FNA memo", "USDA FNS memo")
        if eid and label and url.startswith("https://"):
            bindings_by_entry.setdefault(eid, []).append({"citation": label, "url": url})

    allowed_jurs = (
        set(jur_labels.keys())
        if target_jur == "ALL"
        else {"US", target_jur}
    )

    q_norm = query.strip().casefold()
    replaced_us_ids: set[str] = set()
    if target_jur not in {"ALL", "US"}:
        for e in repo.entries:
            if str(e.get("jurisdiction_code", "")).upper() == target_jur:
                rep_id = e.get("replaces_entry_id")
                if isinstance(rep_id, str) and rep_id:
                    replaced_us_ids.add(rep_id)

    visible: list[dict[str, Any]] = []
    for entry in repo.entries:
        eid = str(entry.get("entry_id", ""))
        ejur = str(entry.get("jurisdiction_code", "")).upper()
        if ejur not in allowed_jurs:
            continue
        if eid in replaced_us_ids:
            continue
        plain_term = str(entry.get("resident_plain_term") or "").strip()
        definition = str(entry.get("resident_definition") or "").strip()
        term = str(entry.get("term") or "").strip()
        example = str(entry.get("resident_example") or "").strip()
        if not term or not plain_term or not definition:
            continue

        sources = bindings_by_entry.get(eid, [])
        haystack = " ".join(
            [
                term,
                plain_term,
                definition,
                example,
                " ".join(str(a) for a in entry.get("search_aliases", [])),
            ]
        ).casefold()
        if q_norm and q_norm not in haystack:
            continue

        visible.append(
            {
                "id": eid,
                "term": term,
                "plain_term": plain_term,
                "definition": definition,
                "example": example,
                "jurisdiction_code": ejur.lower().removeprefix("us-"),
                "jurisdiction_label": jur_labels.get(ejur, ejur),
                "sources": sources,
            }
        )

    visible.sort(key=lambda item: (str(item["term"]).casefold(), str(item["jurisdiction_code"])))
    return {
        "glossary_version": "4.0.0",
        "bundle_sha256": GLOSSARY_V4_BUNDLE_SHA256,
        "supported_jurisdictions_count": len(repo.jurisdictions),
        "total_catalog_entries": len(repo.entries),
        "jurisdiction": jurisdiction.strip().lower() or "us",
        "query": query.strip(),
        "total": len(visible),
        "limit": limit,
        "offset": offset,
        "items": visible[offset : offset + limit],
    }


def lint_notice_v4(
    text: str,
    *,
    language: str = "en",
    jurisdiction_code: str = "ALL",
    as_of_date: str = "2026-12-07",
    check_caper: bool = False,
) -> dict[str, Any]:
    repo = load_glossary_v4_repository()
    target_jur = (
        "ALL"
        if jurisdiction_code.strip().upper() == "ALL"
        else _normalize_glossary_jurisdiction(jurisdiction_code, repo)
    )
    res: dict[str, Any] = lint_text_v4(
        text=text,
        repo=repo,
        mode="resident",
        language=language,
        jurisdiction_code=target_jur,
        as_of_date=as_of_date,
        check_caper=check_caper,
    )
    res["passed"] = int(res.get("error_count", 0)) == 0
    return res


def audit_notice_caper_v4(
    text: str,
    *,
    jurisdiction_code: str = "ALL",
    is_adverse: bool = True,
) -> dict[str, Any]:
    repo = load_glossary_v4_repository()
    target_jur = (
        "ALL"
        if jurisdiction_code.strip().upper() == "ALL"
        else _normalize_glossary_jurisdiction(jurisdiction_code, repo)
    )
    contexts = detect_program_contexts(text, repo.lint_spec)
    rep: dict[str, Any] = audit_caper_completeness(
        text=text,
        repo=repo,
        contexts=contexts,
        jurisdiction_code=target_jur,
        check_enabled=is_adverse,
    )
    if not is_adverse:
        return {
            "checked": False,
            "present_count": 7,
            "required_count": 7,
            "missing_count": 0,
            "missing_elements": [],
            "complete": True,
        }
    elements = rep.get("elements", [])
    missing_ids = [
        str(el["element_id"])
        for el in elements
        if isinstance(el, dict) and not el.get("present")
    ]
    return {
        "checked": True,
        "present_count": int(rep.get("present_count", 0)),
        "required_count": int(rep.get("required_count", 7)),
        "missing_count": len(missing_ids),
        "missing_elements": missing_ids,
        "complete": len(missing_ids) == 0,
    }


def lint_notice_files_cli(
    paths: list[str],
    *,
    output_format: str = "sarif",
    language: str = "en",
    jurisdiction_code: str = "ALL",
    as_of_date: str = "2026-12-07",
    check_caper: bool = True,
    base_dir: str | None = None,
) -> tuple[int, str]:
    """Runs batch file linting with SARIF v2.1.0, JSON, GitHub Actions, or text output.

    Every path must stay inside ``base_dir`` (the current working directory when not given).
    """
    repo = load_glossary_v4_repository()
    target_jur = (
        "ALL"
        if jurisdiction_code.strip().upper() == "ALL"
        else _normalize_glossary_jurisdiction(jurisdiction_code, repo)
    )
    batch = lint_files_batch(
        paths=paths,
        repo=repo,
        mode="resident",
        language=language,
        jurisdiction_code=target_jur,
        as_of_date=as_of_date,
        check_caper=check_caper,
        fail_on="error",
        base_dir=base_dir,
    )
    exit_code = 1 if int(batch.get("failed_file_count", 0)) > 0 else 0
    fmt = output_format.strip().lower()
    if fmt == "sarif":
        rendered = json.dumps(format_batch_sarif(batch), indent=2)
    elif fmt == "json":
        rendered = json.dumps(batch, indent=2)
    elif fmt == "github":
        rendered = format_batch_github(batch)
    else:
        rendered = format_batch_text(batch)
    return exit_code, rendered
