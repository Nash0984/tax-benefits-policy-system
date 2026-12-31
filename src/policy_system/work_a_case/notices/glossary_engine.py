#!/usr/bin/env python3
"""Plain Language Public Benefits Glossary v4: engine, validator, and CLI.

Reads the normalized v4 tables in schema/ (jurisdictions, entries, bindings,
parameters) and the shared checker rules in lint_spec.json. Eliminates bespoke
jurisdiction override tables and prose-baked parameter numbers, and adds
jurisdiction-aware and effective-date-aware text checking plus multi-source
staleness verification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from policy_system.work_a_case.notices.glossary_decoder import (
    decode_received_text_v4,
)
from policy_system.work_a_case.notices.glossary_linter import (
    audit_caper_completeness,
    compute_readability_v4,
    detect_program_contexts,
    lint_text_v4,
    normalize_text,
)
from policy_system.work_a_case.notices.glossary_repo import (
    AUDIENCES,
    ENGINE_NAME,
    HERE,
    PAGE_INTERNAL_FIELDS,
    PAGE_NAME,
    SCHEMA_FILES,
    EcfrUnavailableError,
    GlossaryRepositoryV4,
    SourceApiUnavailableError,
)

# ---------------------------------------------------------------------------
# Build & Live Source Checkers
# ---------------------------------------------------------------------------

ENGINE_START = "/* BEGIN lint_engine.js */"
ENGINE_END = "/* END lint_engine.js */"
DATA_START = "/* BEGIN schema data */"
DATA_END = "/* END schema data */"


def rebuild_manifest(schema_dir: Path) -> dict[str, Any]:
    manifest_path = schema_dir / "manifest.json"
    manifest: dict[str, Any] = dict(json.loads(manifest_path.read_text(encoding="utf-8")))
    files: dict[str, str] = {}
    bundle = hashlib.sha256()
    for fname in SCHEMA_FILES:
        raw = (schema_dir / fname).read_bytes()
        files[fname] = hashlib.sha256(raw).hexdigest()
        bundle.update(raw)
    manifest["files"] = files
    manifest["bundle_sha256"] = bundle.hexdigest()
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return manifest


def page_data(schema_dir: Path) -> dict[str, Any]:
    names = {
        "jurisdictions": "jurisdictions.json",
        "entries": "entries.json",
        "bindings": "bindings.json",
        "parameters": "parameters.json",
        "lint_spec": "lint_spec.json",
        "manifest": "manifest.json",
    }
    data = {k: json.loads((schema_dir / v).read_text(encoding="utf-8")) for k, v in names.items()}
    for table in ("entries", "parameters"):
        for row in data[table]:
            for field in PAGE_INTERNAL_FIELDS:
                row.pop(field, None)
    return data


def _replace_between(doc: str, start_marker: str, end_marker: str, body: str) -> str:
    i = doc.index(start_marker) + len(start_marker)
    j = doc.index(end_marker, i)
    return doc[:i] + body + doc[j:]


def build_page(base_dir: Path) -> None:
    schema_dir = base_dir / "schema"
    page_path = base_dir / PAGE_NAME
    doc = page_path.read_text(encoding="utf-8")
    engine = (base_dir / ENGINE_NAME).read_text(encoding="utf-8")
    data_json = json.dumps(page_data(schema_dir), separators=(",", ":"), ensure_ascii=True).replace("</", "<\\/")
    doc = _replace_between(doc, ENGINE_START, ENGINE_END, "\n" + engine)
    doc = _replace_between(doc, DATA_START, DATA_END, data_json)
    page_path.write_text(doc, encoding="utf-8")


def _fetch_json(url: str, timeout: float = 8.0, err_cls: type[SourceApiUnavailableError] = SourceApiUnavailableError, err_msg: str = "Could not reach live source APIs; staleness not checked") -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "plain-language-benefits-glossary/4.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return dict(json.loads(resp.read().decode("utf-8")))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
        raise err_cls(err_msg) from None


def fetch_live_ecfr_titles(timeout: float = 8.0) -> dict[str, Any]:
    return _fetch_json(
        "https://www.ecfr.gov/api/versioner/v1/titles.json",
        timeout=timeout,
        err_cls=EcfrUnavailableError,
        err_msg="Could not reach eCFR; staleness not checked",
    )


def fetch_live_federal_register_docs(doc_numbers: list[str], timeout: float = 8.0) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for num in sorted(set(doc_numbers)):
        out[num] = _fetch_json(
            f"https://www.federalregister.gov/api/v1/documents/{urllib.parse.quote(num)}.json",
            timeout=timeout,
        )
    return out



_LINTABLE_SUFFIXES = (".txt", ".md", ".html")


def resolve_inside_base(raw_path: str | Path, base_dir: str | Path | None = None) -> Path:
    """Resolve a path the caller typed and refuse it unless it stays inside the base folder.

    The base folder is the current working directory unless the caller names another one.
    Relative paths are read from the base folder. Symbolic links and ".." are resolved first,
    so neither can reach a file outside the base folder.
    """
    base = os.path.realpath(base_dir if base_dir is not None else os.getcwd())
    candidate = os.path.realpath(os.path.join(base, os.fspath(raw_path)))
    if os.path.commonpath([base, candidate]) != base:
        raise PermissionError(f"Path is outside the allowed folder {base}: {raw_path}")
    return Path(candidate)


def _collect_lint_targets(paths: list[str], base_dir: str | Path | None = None) -> list[Path]:
    out: list[Path] = []
    seen: set[Path] = set()
    for raw_p in paths:
        p = resolve_inside_base(raw_p, base_dir)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix.lower() in _LINTABLE_SUFFIXES:
                    if child.name.lower() == "readme.md":
                        continue
                    # A symbolic link inside the folder can still point outside it.
                    rp = resolve_inside_base(child, base_dir)
                    if rp not in seen:
                        seen.add(rp)
                        out.append(rp)
        elif p.is_file():
            if p not in seen:
                seen.add(p)
                out.append(p)
        else:
            raise FileNotFoundError(f"Path not found: {raw_p}")
    return out


def _to_repo_relative_uri(target: Path, base_dir: Path | None = None) -> tuple[str, bool]:
    anchor = (base_dir or Path.cwd()).resolve()
    if not target.is_absolute():
        posix = target.as_posix()
        while posix.startswith("./"):
            posix = posix[2:]
        return posix, not posix.startswith("../")
    resolved = target.resolve()
    try:
        rel = resolved.relative_to(anchor).as_posix()
        return rel, True
    except ValueError:
        return target.as_posix(), False


def _offset_to_line_col(text: str, offset: int) -> tuple[int, int]:
    clamped = max(0, min(len(text), offset))
    line = text.count("\n", 0, clamped) + 1
    last_nl = text.rfind("\n", 0, clamped)
    col = clamped + 1 if last_nl == -1 else (clamped - last_nl)
    return line, col


def _line_text_at(text: str, line_no: int) -> str:
    lines = text.splitlines()
    if 1 <= line_no <= len(lines):
        return lines[line_no - 1]
    return ""


def _default_doc_region(text: str) -> dict[str, Any]:
    first_line = _line_text_at(text, 1)
    end_col = max(2, len(first_line) + 1)
    reg: dict[str, Any] = {
        "startLine": 1,
        "startColumn": 1,
        "endLine": 1,
        "endColumn": end_col,
    }
    if first_line:
        reg["snippet"] = {"text": first_line}
    return reg


def _locate_finding_region(text: str, finding: dict[str, Any], search_cursors: dict[str, int] | None = None) -> dict[str, Any]:
    matched = str(finding.get("matched") or "")
    if matched and not matched.startswith("Missing: "):
        key = f"{finding.get('category', '')}::{matched.lower()}"
        start_from = (search_cursors or {}).get(key, 0)
        idx = text.find(matched, start_from)
        if idx == -1:
            idx = text.lower().find(matched.lower(), start_from)
        if idx == -1 and start_from > 0:
            idx = text.find(matched)
            if idx == -1:
                idx = text.lower().find(matched.lower())
        if idx != -1:
            if search_cursors is not None:
                search_cursors[key] = idx + max(1, len(matched))
            s_line, s_col = _offset_to_line_col(text, idx)
            e_line, e_col = _offset_to_line_col(text, idx + len(matched))
            if e_line == s_line and e_col <= s_col:
                e_col = s_col + 1
            reg: dict[str, Any] = {
                "startLine": s_line,
                "startColumn": s_col,
                "endLine": e_line,
                "endColumn": e_col,
            }
            line_str = _line_text_at(text, s_line)
            if line_str:
                reg["snippet"] = {"text": line_str}
            return reg
    return _default_doc_region(text)


def lint_files_batch(
    paths: list[str],
    repo: GlossaryRepositoryV4,
    mode: str = "resident",
    language: str = "en",
    jurisdiction_code: str = "ALL",
    as_of_date: str = "2026-12-01",
    check_caper: bool = False,
    fail_on: str = "error",
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Lint every notice file under ``paths``.

    Each path must stay inside ``base_dir`` (the current working directory when not given).
    """
    base_root = Path(os.path.realpath(base_dir if base_dir is not None else os.getcwd())).resolve()
    targets = _collect_lint_targets(paths, base_root)
    file_entries: list[dict[str, Any]] = []
    total_errors = 0
    total_warnings = 0
    total_infos = 0
    failed_files = 0

    for target in targets:
        resolved_target = target.resolve()
        if not resolved_target.is_relative_to(base_root):
            raise PermissionError(f"Path is outside the allowed folder {base_root}: {target}")
        raw = normalize_text(resolved_target.read_text(encoding="utf-8"))
        rep = lint_text_v4(raw, repo, mode, language, None, jurisdiction_code, as_of_date, check_caper=check_caper)
        total_errors += rep["error_count"]
        total_warnings += rep["warning_count"]
        total_infos += rep["info_count"]

        cursors: dict[str, int] = {}
        regions = [_locate_finding_region(raw, f, cursors) for f in rep["findings"]]
        doc_region = _default_doc_region(raw)
        if fail_on == "none":
            passed = True
        elif fail_on == "warning":
            passed = (
                rep["error_count"] == 0
                and rep["warning_count"] == 0
                and (not rep["readability"]["target_applies"] or rep["readability"]["meets_plain_target"])
            )
        else:
            passed = rep["error_count"] == 0

        if not passed:
            failed_files += 1
        uri, is_rel = _to_repo_relative_uri(target, Path(base_dir) if base_dir is not None else None)
        file_entries.append({
            "file": uri,
            "is_repo_relative": is_rel,
            "passed": passed,
            "report": rep,
            "regions": regions,
            "doc_region": doc_region,
        })

    return {
        "schema_version": repo.lint_spec["schema_version"],
        "jurisdiction_code": jurisdiction_code or "ALL",
        "as_of_date": as_of_date or "2026-12-01",
        "mode": mode,
        "language": "es" if language.lower().startswith("es") else "en",
        "check_caper": bool(check_caper),
        "fail_on": fail_on,
        "file_count": len(file_entries),
        "passed_file_count": len(file_entries) - failed_files,
        "failed_file_count": failed_files,
        "total_errors": total_errors,
        "total_warnings": total_warnings,
        "total_infos": total_infos,
        "files": file_entries,
    }


def format_batch_sarif(batch: dict[str, Any]) -> dict[str, Any]:
    rules_by_id: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    sev_to_sarif = {"error": "error", "warning": "warning", "info": "note"}

    for f_entry in batch["files"]:
        uri = f_entry["file"]
        art_loc: dict[str, str] = {"uri": uri}
        if f_entry.get("is_repo_relative", not uri.startswith("/")):
            art_loc["uriBaseId"] = "%SRCROOT%"
        rep = f_entry["report"]
        for finding, region in zip(rep["findings"], f_entry["regions"], strict=False):
            cat = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(finding["category"]))
            rule_id = f"PLG4/{cat}"
            sarif_level = sev_to_sarif.get(finding["severity"], "warning")
            if rule_id not in rules_by_id:
                rule_obj: dict[str, Any] = {
                    "id": rule_id,
                    "shortDescription": {"text": f"Plain-language benefits rule: {finding['category']}"},
                    "fullDescription": {
                        "text": f"Checks resident and staff benefit communications for {finding['category']} compliance."
                    },
                    "defaultConfiguration": {"level": sarif_level},
                }
                if finding.get("url"):
                    rule_obj["helpUri"] = finding["url"]
                    cite_lbl = finding.get("citation") or finding["url"]
                    rule_obj["help"] = {
                        "text": f"Primary authority: {cite_lbl} ({finding['url']})",
                        "markdown": f"Primary authority: [{cite_lbl}]({finding['url']})",
                    }
                rules_by_id[rule_id] = rule_obj

            cite_suffix = f" ({finding['citation']}: {finding['url']})" if finding.get("citation") and finding.get("url") else ""
            results.append({
                "ruleId": rule_id,
                "level": sarif_level,
                "message": {"text": f"{finding['message']} Suggestion: {finding['suggestion']}{cite_suffix}"},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": dict(art_loc),
                            "region": region,
                        }
                    }
                ],
            })

        r_meta = rep["readability"]
        if r_meta["words"] > 0 and r_meta["target_applies"] and not r_meta["meets_plain_target"]:
            r_id = "PLG4/readability_target"
            if r_id not in rules_by_id:
                rules_by_id[r_id] = {
                    "id": r_id,
                    "shortDescription": {"text": "Resident readability target (grade 6.0 / score 60 or 20 words per sentence)"},
                    "fullDescription": {
                        "text": "Checks that resident notices meet a Flesch-Kincaid grade of 6.0 or lower (or Fernandez-Huerta score of 60 or higher in Spanish) and average 20 words or fewer per sentence."
                    },
                    "defaultConfiguration": {"level": "warning"},
                    "helpUri": "https://digital.gov/guides/plain-language/writing",
                    "help": {
                        "text": "Primary authority: Plain Language Guide Series (https://digital.gov/guides/plain-language/writing)",
                        "markdown": "Primary authority: [Plain Language Guide Series](https://digital.gov/guides/plain-language/writing)",
                    },
                }
            target_desc = "score 60 or higher" if r_meta["language"] == "es" else "grade 6.0 or lower"
            results.append({
                "ruleId": r_id,
                "level": "warning",
                "message": {
                    "text": f"Readability score is {r_meta['score']} with {r_meta['avg_sentence_words']} words per sentence (target: {target_desc} and 20 words or fewer per sentence)."
                },
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": dict(art_loc),
                            "region": f_entry.get("doc_region") or {"startLine": 1, "startColumn": 1, "endLine": 1, "endColumn": 2},
                        }
                    }
                ],
            })

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Plain Language Public Benefits Glossary v4",
                        "version": batch["schema_version"],
                        "informationUri": "https://digital.gov/guides/plain-language/writing",
                        "rules": [rules_by_id[k] for k in sorted(rules_by_id)],
                    }
                },
                "results": results,
            }
        ],
    }


def _gh_escape_msg(val: str) -> str:
    return val.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _gh_escape_prop(val: str) -> str:
    return _gh_escape_msg(val).replace(":", "%3A").replace(",", "%2C")


def format_batch_github(batch: dict[str, Any]) -> str:
    lines: list[str] = []
    sev_to_cmd = {"error": "error", "warning": "warning", "info": "notice"}
    for f_entry in batch["files"]:
        uri = _gh_escape_prop(f_entry["file"])
        rep = f_entry["report"]
        for finding, reg in zip(rep["findings"], f_entry["regions"], strict=False):
            cmd = sev_to_cmd.get(finding["severity"], "warning")
            cat = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(finding["category"]))
            title = _gh_escape_prop(f"PLG4/{cat}")
            cite_suffix = f" ({finding['citation']}: {finding['url']})" if finding.get("citation") and finding.get("url") else ""
            msg = _gh_escape_msg(f"{finding['message']} Suggestion: {finding['suggestion']}{cite_suffix}")
            lines.append(
                f"::{cmd} file={uri},line={reg['startLine']},endLine={reg['endLine']},col={reg['startColumn']},endColumn={reg['endColumn']},title={title}::{msg}"
            )
        r_meta = rep["readability"]
        if r_meta["words"] > 0 and r_meta["target_applies"] and not r_meta["meets_plain_target"]:
            dreg = f_entry.get("doc_region") or {"startLine": 1, "startColumn": 1, "endLine": 1, "endColumn": 2}
            target_desc = "score 60 or higher" if r_meta["language"] == "es" else "grade 6.0 or lower"
            msg = _gh_escape_msg(
                f"Readability score is {r_meta['score']} with {r_meta['avg_sentence_words']} words per sentence (target: {target_desc} and 20 words or fewer per sentence)."
            )
            lines.append(
                f"::warning file={uri},line={dreg['startLine']},endLine={dreg['endLine']},col={dreg['startColumn']},endColumn={dreg['endColumn']},title=PLG4/readability_target::{msg}"
            )
    return "\n".join(lines)


def format_batch_text(batch: dict[str, Any]) -> str:
    lines: list[str] = []
    for f_entry in batch["files"]:
        uri = f_entry["file"]
        rep = f_entry["report"]
        for finding, reg in zip(rep["findings"], f_entry["regions"], strict=False):
            lvl = finding["severity"].upper()
            lines.append(
                f"{uri}:{reg['startLine']}:{reg['startColumn']}: [{lvl}] {finding['category']} ({finding['matched']}): {finding['message']} -> {finding['suggestion']}"
            )
    lines.append(
        f"Checked {batch['file_count']} file(s): {batch['passed_file_count']} passed, {batch['failed_file_count']} failed "
        f"({batch['total_errors']} errors, {batch['total_warnings']} warnings, {batch['total_infos']} notes)."
    )
    return "\n".join(lines)

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plain Language Public Benefits Glossary v4 CLI")
    parser.add_argument("--schema-dir", default=None, help="Path to the schema/ directory")
    parser.add_argument("--as-of", default="2026-12-01", help="ISO date (YYYY-MM-DD) for temporal window checks")
    parser.add_argument("--build", action="store_true", help="Rebuild manifest hashes and the inlined page")
    parser.add_argument("--validate", action="store_true", help="Validate schema, citations, templates, and manifest")
    parser.add_argument("--stats", action="store_true", help="Print normalized v4 table counts")
    parser.add_argument("--check-windows", action="store_true", help="Audit parameter effective windows offline")
    parser.add_argument("--check-ecfr", action="store_true", help="Query live eCFR API v1 for CFR staleness")
    parser.add_argument("--check-sources", action="store_true", help="Query live eCFR + Federal Register APIs and parameter windows")
    parser.add_argument("--decode", default=None, help="Decode a received letter string (or @path/to/file.txt) into JSON")
    parser.add_argument("--jur", default="ALL", help="Jurisdiction code (e.g. US-PA, US-PR, ALL) for --decode")
    parser.add_argument("--lang", default="en", help="Language (en or es) for --decode")
    parser.add_argument("--lint-files", nargs="+", default=None, help="Lint one or more files or directories for CI")
    parser.add_argument("--format", choices=("json", "sarif", "text", "github"), default="json", help="Output format for --lint-files")
    parser.add_argument("--output", default=None, help="Optional file path to write --lint-files output")
    parser.add_argument(
        "--base-dir",
        default=None,
        help="Folder that --lint-files, --decode @file and --output must stay inside (default: current folder)",
    )
    parser.add_argument("--mode", choices=AUDIENCES, default="resident", help="Audience mode for --lint-files")
    parser.add_argument("--caper", action="store_true", help="Enforce 7-element adverse-action CAPER completeness in --lint-files")
    parser.add_argument("--fail-on", choices=("error", "warning", "none"), default="error", help="CI failure threshold for --lint-files")
    args = parser.parse_args(argv)

    schema_dir = Path(args.schema_dir) if args.schema_dir else HERE / "schema"
    if args.build:
        rebuild_manifest(schema_dir)
        build_page(schema_dir.parent)
        print("Built manifest and page.")

    repo = GlossaryRepositoryV4(schema_dir)
    if args.validate:
        errs = repo.validate_all()
        if errs:
            for e in errs:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        local_count = sum(1 for e in repo.entries if e["jurisdiction_code"] != "US")
        print(
            f"OK: {len(repo.entries)} entries ({len(repo.entries) - local_count} federal, {local_count} local), "
            f"{len(repo.bindings)} bindings, {len(repo.parameters)} parameters, "
            f"bundle {repo.manifest['bundle_sha256'][:12]} verified."
        )
    if args.stats:
        local_count = sum(1 for e in repo.entries if e["jurisdiction_code"] != "US")
        print(
            json.dumps(
                {
                    "schema_version": repo.lint_spec["schema_version"],
                    "bundle_sha256": repo.manifest["bundle_sha256"],
                    "jurisdictions": len(repo.jurisdictions),
                    "entries": len(repo.entries),
                    "federal_entries": len(repo.entries) - local_count,
                    "local_jurisdiction_entries": local_count,
                    "bindings": len(repo.bindings),
                    "parameters": len(repo.parameters),
                },
                indent=2,
            )
        )
    if args.check_windows:
        print(json.dumps(repo.evaluate_parameter_windows(args.as_of), indent=2))
    if args.decode is not None:
        if args.decode.startswith('@'):
            base_root = Path(os.path.realpath(args.base_dir if args.base_dir is not None else os.getcwd())).resolve()
            decode_path = resolve_inside_base(args.decode[1:], base_root).resolve()
            if not decode_path.is_relative_to(base_root):
                raise PermissionError(f"Path is outside the allowed folder {base_root}: {decode_path}")
            raw_in = decode_path.read_text(encoding='utf-8')
        else:
            raw_in = args.decode
        print(json.dumps(decode_received_text_v4(raw_in, repo, args.lang, args.jur, args.as_of), indent=2, ensure_ascii=True))
    if args.lint_files:
        batch = lint_files_batch(
            args.lint_files, repo, mode=args.mode, language=args.lang,
            jurisdiction_code=args.jur, as_of_date=args.as_of,
            check_caper=args.caper, fail_on=args.fail_on, base_dir=args.base_dir,
        )
        if args.format == 'sarif':
            rendered_out = json.dumps(format_batch_sarif(batch), indent=2, ensure_ascii=True)
        elif args.format == 'github':
            rendered_out = format_batch_github(batch)
        elif args.format == 'text':
            rendered_out = format_batch_text(batch)
        else:
            clean_batch = dict(batch, files=[{k: v for k, v in fe.items() if k not in ('regions', 'doc_region', 'is_repo_relative')} for fe in batch['files']])
            rendered_out = json.dumps(clean_batch, indent=2, ensure_ascii=True)
        if args.output:
            base_root = Path(os.path.realpath(args.base_dir if args.base_dir is not None else os.getcwd())).resolve()
            out_file = resolve_inside_base(args.output, base_root).resolve()
            if not out_file.is_relative_to(base_root):
                raise PermissionError(f"Path is outside the allowed folder {base_root}: {out_file}")
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text((rendered_out + "\n") if rendered_out and not rendered_out.endswith("\n") else rendered_out, encoding="utf-8")
        elif rendered_out:
            print(rendered_out)
        if batch['failed_file_count'] > 0:
            return 1
    if args.check_ecfr:
        try:
            payload = fetch_live_ecfr_titles()
        except EcfrUnavailableError as exc:
            print(str(exc))
            return 2
        print(json.dumps(repo.evaluate_ecfr_staleness(payload), indent=2))
    if args.check_sources:
        try:
            ecfr_payload = _fetch_json("https://www.ecfr.gov/api/versioner/v1/titles.json")
            fr_nums = [p["fr_document_number"] for p in repo.parameters if p.get("fr_document_number")]
            fr_payloads = fetch_live_federal_register_docs(fr_nums)
        except SourceApiUnavailableError as exc:
            print(str(exc))
            return 2
        print(
            json.dumps(
                {
                    "ecfr": repo.evaluate_ecfr_staleness(ecfr_payload),
                    "federal_register": repo.evaluate_federal_register_documents(fr_payloads),
                    "parameter_windows": repo.evaluate_parameter_windows(args.as_of),
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "GlossaryRepositoryV4",
    "audit_caper_completeness",
    "build_page",
    "compute_readability_v4",
    "decode_received_text_v4",
    "detect_program_contexts",
    "lint_text_v4",
    "rebuild_manifest",
]
