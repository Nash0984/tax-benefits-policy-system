"""Read-only comparison of packaged imports with revision-pinned repository records."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
from collections import Counter
from datetime import date, timedelta
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from policy_system.repository import DocumentVerificationRuleRecord
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.source_evidence import (
    ApprovedSourceRetriever,
    SourceEvidenceError,
    SourceTextRetriever,
    source_contains_exact_excerpt,
)


class RepositoryAccessError(Exception):
    """A safe, non-secret repository failure suitable for the comparison report."""


class RepositoryReader(Protocol):
    def resolve_revision(self, repository: str) -> str: ...

    def revision_relationship(self, repository: str, pinned: str, target: str) -> str: ...

    def read_rules(self, repository: str, revision: str, path: str) -> list[dict[str, Any]]: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class GitHubRepositoryReader:
    """Only GETs validated repository metadata, commits and referenced JSON files."""

    def _get(self, path: str) -> Any:
        token = os.environ.get("POLICY_SOURCE_GITHUB_TOKEN", "").strip()
        if not token:
            raise RepositoryAccessError("Repository read access is not configured.")
        request = Request(
            "https://api.github.com" + path,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "policy-source-comparison",
            },
            method="GET",
        )
        try:
            with build_opener(_NoRedirect()).open(request, timeout=15) as response:
                # Reject over-limit files explicitly, never compare partial JSON.
                raw = response.read(8_000_001)
                if len(raw) > 8_000_000:
                    raise RepositoryAccessError(
                        "Repository response exceeded the comparison limit."
                    )
                return json.loads(raw)
        except HTTPError as exc:
            messages = {
                401: "Repository authentication was rejected.",
                403: "Repository access was denied or the API rate limit was reached.",
                404: "Repository, revision, or referenced file is unavailable to this credential.",
                429: "Repository API rate limit was reached.",
            }
            raise RepositoryAccessError(
                messages.get(exc.code, "Repository request did not complete.")
            ) from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise RepositoryAccessError(
                "Repository response could not be retrieved or read."
            ) from exc

    @staticmethod
    def _repository(repository: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise RepositoryAccessError("The imported repository reference is invalid.")
        return repository

    def resolve_revision(self, repository: str) -> str:
        repository = self._repository(repository)
        metadata = self._get(f"/repos/{repository}")
        branch = metadata.get("default_branch") if isinstance(metadata, dict) else None
        if not isinstance(branch, str) or not branch:
            raise RepositoryAccessError("Repository default branch was not reported.")
        commit = self._get(f"/repos/{repository}/commits/{quote(branch, safe='')}")
        revision = commit.get("sha") if isinstance(commit, dict) else None
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise RepositoryAccessError("Repository revision could not be pinned.")
        return revision

    def revision_relationship(self, repository: str, pinned: str, target: str) -> str:
        repository = self._repository(repository)
        if not all(re.fullmatch(r"[0-9a-f]{40}", ref) for ref in (pinned, target)):
            raise RepositoryAccessError("Repository comparison revisions are invalid.")
        if pinned == target:
            return "identical"
        comparison = self._get(f"/repos/{repository}/compare/{pinned}...{target}")
        status = comparison.get("status") if isinstance(comparison, dict) else None
        if status not in {"ahead", "behind", "diverged", "identical"}:
            raise RepositoryAccessError("Repository revision ancestry could not be established.")
        return str(status)

    def read_rules(self, repository: str, revision: str, path: str) -> list[dict[str, Any]]:
        repository = self._repository(repository)
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise RepositoryAccessError("The imported revision must be a full commit hash.")
        if (
            not path.startswith("settings/rules/")
            or not path.endswith(".json")
            or any(part in {"", ".", ".."} for part in path.split("/"))
            or "\\" in path
        ):
            raise RepositoryAccessError("The imported rule-file path is invalid.")
        payload = self._get(
            f"/repos/{repository}/contents/{quote(path, safe='/')}?ref={revision}"
        )
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            raise RepositoryAccessError("The complete referenced rule file was not returned.")
        content = payload.get("content")
        if not isinstance(content, str):
            raise RepositoryAccessError("The referenced rule file has no readable content.")
        try:
            document = json.loads(base64.b64decode("".join(content.split()), validate=True))
        except (ValueError, binascii.Error, UnicodeError) as exc:
            raise RepositoryAccessError(
                "The referenced rule file is not valid complete JSON."
            ) from exc
        rules = document.get("rules") if isinstance(document, dict) else None
        if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
            raise RepositoryAccessError(
                "The referenced file does not contain a complete rule list."
            )
        return rules


def imported_rules() -> list[DocumentVerificationRuleRecord]:
    """Read all packaged historical periods, not just rules active on today's date."""
    repo = SeedSqlMemoryRepository()
    return [
        record.model_copy(deep=True)
        for record, _, _ in repo.document_verification_rules
        if "project_reference" in record.rule_definition
    ]


def source_period(record: dict[str, Any]) -> tuple[date, date | None]:
    effective = record.get("effective")
    if not isinstance(effective, dict) or not isinstance(effective.get("from"), str):
        raise ValueError("Source effective start is missing.")
    start = date.fromisoformat(effective["from"])
    end = effective.get("to")
    if end is not None and not isinstance(end, str):
        raise ValueError("Source effective end is invalid.")
    inclusive_end = date.fromisoformat(end) if end else None
    if inclusive_end and inclusive_end < start:
        raise ValueError("Source effective end precedes its start.")
    return start, inclusive_end + timedelta(days=1) if inclusive_end else None


def record_gaps(record: dict[str, Any]) -> list[str]:
    gaps: list[str] = []
    try:
        source_period(record)
    except (ValueError, OverflowError):
        gaps.append("The source effective period is missing or invalid.")
    source = record.get("source")
    if not isinstance(source, dict):
        return [*gaps, "Source evidence is missing."]
    snippet = source.get("snippet")
    if not isinstance(snippet, str) or not snippet.strip():
        gaps.append("Source quotation is missing.")
    elif source.get("snippetHash") != hashlib.sha256(snippet.encode()).hexdigest():
        gaps.append("Source quotation hash is missing or does not match.")
    if not source.get("verifiedBy") or not source.get("verifiedAt"):
        gaps.append("Recorded approval/review evidence is incomplete.")
    governing = source.get("governing")
    if not isinstance(governing, list) or not governing:
        gaps.append("Primary authority references are missing.")
    else:
        for authority in governing:
            if not isinstance(authority, dict) or not all(
                authority.get(key) for key in ("url", "sha256", "reviewedBy", "retrievedAt")
            ):
                gaps.append("A primary authority reference lacks its stored evidence or review.")
    if not record.get("unit"):
        gaps.append("The source unit is missing.")
    if not record.get("program") or not record.get("jurisdiction"):
        gaps.append("The source program or jurisdiction is missing.")
    if record.get("kind") == "parameter" and "value" not in record:
        gaps.append("The source parameter value is missing.")
    if record.get("kind") == "test" and "expr" not in record:
        gaps.append("The source conditions are missing.")
    return gaps


def _category(field: str) -> str:
    root = field.split(".")[0]
    if field.endswith(("verifiedBy", "reviewedBy", "verifiedAt", "retrievedAt")):
        return "approval_and_review_dates"
    if root == "effective":
        return "effective_period"
    if root == "source":
        return "source_evidence"
    if root in {"notes", "expr", "inputs", "conditions", "status", "program", "jurisdiction"}:
        return "conditions_and_limitations"
    if root in {"unit", "value", "kind"}:
        return "value_and_unit"
    return "record_metadata" if root in {"id", "title"} else "other_record_content"


def compare_fields(before: Any, after: Any, prefix: str = "") -> list[dict[str, Any]]:
    """Compare every field, including unfamiliar additions, not only identifiers."""
    changes: list[dict[str, Any]] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            field = f"{prefix}.{key}" if prefix else key
            if key not in before or key not in after:
                changes.append({
                    "field": field, "before": before.get(key), "after": after.get(key),
                    "category": _category(field),
                })
            else:
                changes.extend(compare_fields(before[key], after[key], field))
    elif type(before) is not type(after) or before != after:
        changes.append({
            "field": prefix, "before": before, "after": after, "category": _category(prefix),
        })
    return changes


def _approval_evidence(record: dict[str, Any]) -> dict[str, Any]:
    source = record.get("source")
    if not isinstance(source, dict):
        return {}
    return {
        "verifiedBy": source.get("verifiedBy"),
        "verifiedAt": source.get("verifiedAt"),
        "governing": [
            {key: item.get(key) for key in ("reviewedBy", "retrievedAt")}
            for item in source.get("governing", []) if isinstance(item, dict)
        ] if isinstance(source.get("governing", []), list) else [],
    }


def comparison_scope(records: list[DocumentVerificationRuleRecord]) -> dict[str, Any]:
    imports = []
    for rule in records:
        ref = rule.rule_definition.get("project_reference")
        if isinstance(ref, dict):
            imports.append({
                "import_key": rule.rule_key,
                **{key: ref.get(key) for key in ("repository", "path", "revision", "rule_id")},
                "pinned_revision": ref.get("revision"),
            })
    return {
        "scope": (
            "Read-only comparison of packaged imported policy records and their pinned source "
            "records with the named repositories' default-branch revisions. Recorded review "
            "claims are evidence, not independent proof of Owner approval or legal currency. "
            "No policy, historical period, approval, or database record is changed. "
            "Private repository access occurs only on an explicit Owner request."
        ),
        "imports": imports,
        "repositories": [],
        "findings": [],
    }


def compare_imports(
    records: list[DocumentVerificationRuleRecord],
    reader: RepositoryReader,
    authority_reader: SourceTextRetriever | None = None,
) -> dict[str, Any]:
    report = comparison_scope(records)
    targets: dict[str, str | RepositoryAccessError] = {}
    files: dict[tuple[str, str, str], list[dict[str, Any]] | RepositoryAccessError] = {}
    relationships: dict[tuple[str, str, str], str] = {}
    authority_reader = authority_reader or ApprovedSourceRetriever()
    authority_text: dict[str, str | None] = {}

    def authority_check(candidate: dict[str, Any]) -> dict[str, Any]:
        source = candidate.get("source")
        if not isinstance(source, dict):
            return {"status": "SOURCE_GAP", "detail": "No recorded authority to consult."}
        urls = [source.get("url")]
        governing = source.get("governing", [])
        if isinstance(governing, list):
            urls.extend(item.get("url") for item in governing if isinstance(item, dict))
        checks = []
        for url in dict.fromkeys(value for value in urls if isinstance(value, str) and value):
            # The existing source retriever enforces exact reviewed hosts and public HTTPS.
            fetch_url = url.split("#", 1)[0]
            if fetch_url not in authority_text:
                try:
                    authority_text[fetch_url] = authority_reader.retrieve_text(fetch_url)
                except SourceEvidenceError:
                    authority_text[fetch_url] = None
            text = authority_text[fetch_url]
            snippet = source.get("snippet")
            checks.append({
                "url": url,
                "status": (
                    "UNAVAILABLE" if text is None else
                    "EXCERPT_PRESENT" if isinstance(snippet, str)
                    and source_contains_exact_excerpt(text, snippet) else "EXCERPT_NOT_FOUND"
                ),
            })
        return {
            "status": "CONSULTED" if checks else "SOURCE_GAP",
            "checks": checks,
            "detail": "Excerpt presence does not establish legal applicability or Owner approval.",
        }

    def read(repository: str, revision: str, path: str) -> list[dict[str, Any]]:
        key = repository, revision, path
        if key not in files:
            try:
                files[key] = reader.read_rules(*key)
            except RepositoryAccessError as exc:
                files[key] = exc
        result = files[key]
        if isinstance(result, RepositoryAccessError):
            raise result
        return result

    for rule in records:
        ref = rule.rule_definition.get("project_reference")
        finding: dict[str, Any] = {
            "import_key": rule.rule_key, "source_rule_id": None, "repository": None,
            "path": None, "pinned_revision": None, "target_revision": None,
            "status": "SOURCE_GAP", "import_gaps": [], "limitations": [],
            "pinned_record": None, "candidates": [],
        }
        report["findings"].append(finding)
        scope = rule.rule_definition.get("source_scope")
        if isinstance(scope, str):
            finding["limitations"].append(scope)
        if not isinstance(ref, dict) or not all(
            isinstance(ref.get(key), str) and ref[key]
            for key in ("repository", "revision", "path", "rule_id")
        ):
            finding["import_gaps"].append("The packaged import reference is incomplete.")
            continue
        repository, revision, path, source_id = (
            ref[key] for key in ("repository", "revision", "path", "rule_id")
        )
        finding.update(repository=repository, path=path, pinned_revision=revision,
                       source_rule_id=source_id)
        try:
            pinned = [
                record for record in read(repository, revision, path)
                if record.get("id") == source_id
            ]
            matches = []
            for record in pinned:
                try:
                    if source_period(record) == (rule.effective_from, rule.effective_to):
                        matches.append(record)
                except (ValueError, OverflowError):
                    continue
            if len(matches) != 1:
                finding["import_gaps"].append(
                    "Pinned source identity and effective period do not identify one record."
                )
                continue
            baseline = matches[0]
            finding["pinned_record"] = baseline
            finding["import_gaps"].extend(record_gaps(baseline))
            source = baseline.get("source", {})
            if not isinstance(source, dict):
                source = {}
            if source.get("snippet") != rule.source_quote:
                finding["import_gaps"].append(
                    "The imported quotation differs from the pinned source quotation."
                )
            if baseline.get("program") != rule.program or str(
                baseline.get("jurisdiction", "")
            ).lower() != rule.jurisdiction_code:
                finding["import_gaps"].append(
                    "The imported program or jurisdiction differs from the pinned record."
                )
            source_end = ref.get("source_effective_to_inclusive")
            effective = baseline.get("effective", {})
            if source_end is not None and (
                not isinstance(effective, dict) or effective.get("to") != source_end
            ):
                finding["import_gaps"].append(
                    "The imported inclusive end-date reference differs from the pinned source."
                )
            if source.get("verifiedAt") != rule.checked_date.isoformat():
                finding["import_gaps"].append(
                    "The imported checked date differs from the source verification date."
                )
            parameters = rule.rule_definition.get("policy_parameters")
            if baseline.get("kind") == "parameter" and (
                not isinstance(parameters, dict) or baseline.get("value") not in parameters.values()
            ):
                finding["import_gaps"].append(
                    "The pinned parameter value is not represented in the imported "
                    "policy parameters."
                )
            # The imported scanner rule is an adaptation, not an executable copy of a rule pack.
            finding["imported_record"] = rule.model_dump(mode="json")
            finding["limitations"].append(
                "The imported document-review adaptation and complete source record are shown "
                "separately; matching does not certify that all source conditions are implemented."
            )
            if repository not in targets:
                try:
                    targets[repository] = reader.resolve_revision(repository)
                except RepositoryAccessError as exc:
                    targets[repository] = exc
            target = targets[repository]
            if isinstance(target, RepositoryAccessError):
                raise target
            finding["target_revision"] = target
            relationship_key = repository, revision, target
            if relationship_key not in relationships:
                relationships[relationship_key] = reader.revision_relationship(*relationship_key)
            relationship = relationships[relationship_key]
            finding["revision_relationship"] = relationship
            if relationship not in {"ahead", "identical"}:
                finding["import_gaps"].append(
                    "The default branch is not a later descendant of the pinned revision. "
                    "Differences are candidates, not established later policy versions."
                )
            current = [
                record for record in read(repository, target, path)
                if record.get("id") == source_id
            ]
            if not current:
                finding["import_gaps"].append(
                    "The referenced record is absent at the target revision; a rename or "
                    "removal is unresolved, not proof the requirement was repealed."
                )
                continue
            unchanged = 0
            for candidate in current:
                # Only the same historical period is the continuation of this import.
                try:
                    same_period = source_period(candidate) == source_period(baseline)
                except (ValueError, OverflowError):
                    same_period = False
                old_period = []
                for old in pinned:
                    try:
                        if source_period(old) == source_period(candidate):
                            old_period.append(old)
                    except (ValueError, OverflowError):
                        continue
                comparison_base = old_period[0] if len(old_period) == 1 else baseline
                changes = compare_fields(comparison_base, candidate)
                gaps = record_gaps(candidate)
                evidence = _approval_evidence(candidate)
                reviewed = bool(evidence.get("verifiedBy") and evidence.get("verifiedAt"))
                substantive = any(
                    change["category"] not in {"record_metadata", "approval_and_review_dates"}
                    for change in changes
                )
                if not changes:
                    approval = "RECORDED_REVIEW_UNCHANGED" if reviewed else "UNAPPROVED_CANDIDATE"
                elif reviewed and _approval_evidence(comparison_base) != evidence:
                    approval = "RECORDED_REVIEW_CHANGED_REQUIRES_CONFIRMATION"
                else:
                    approval = "UNAPPROVED_CANDIDATE" if substantive else "REVIEW_NOT_RECONFIRMED"
                if same_period and not changes:
                    unchanged += 1
                finding["candidates"].append({
                    "record": candidate, "approval_status": approval, "changes": changes,
                    "gaps": gaps, "period_relationship": (
                        "SAME_PERIOD" if same_period else "SEPARATE_OR_AMENDED_PERIOD"
                    ),
                    "authority_check": (
                        authority_check(candidate)
                        if not any(candidate == old for old in pinned) else {
                            "status": "RECORDED_EVIDENCE_UNCHANGED",
                            "detail": "Existing source quotation and primary-authority "
                            "references are retained; no new review was requested.",
                        }
                    ),
                })
            # Other periods already present in the pinned file are history, not new changes.
            actual_changes = [
                candidate for candidate in current
                if not any(candidate == old for old in pinned)
            ]
            finding["status"] = (
                "CHANGES_DETECTED" if actual_changes else
                "UNCHANGED" if unchanged == 1 else "SOURCE_GAP"
            )
            if relationship not in {"ahead", "identical"}:
                finding["status"] = "SOURCE_GAP"
            if not any(
                source_period(candidate) == source_period(baseline)
                for candidate in current if not record_gaps(candidate)
            ):
                finding["import_gaps"].append(
                    "The imported historical period is missing, amended, or not fully evidenced "
                    "at the target revision. Its stored period has not been overwritten."
                )
        except RepositoryAccessError as exc:
            finding["status"] = "UNAVAILABLE"
            finding["import_gaps"].append(str(exc))
    report["repositories"] = [
        {
            "repository": repository,
            "pinned_revision": sorted({
                finding["pinned_revision"] for finding in report["findings"]
                if finding["repository"] == repository and finding["pinned_revision"]
            }),
            "target_revision": None if isinstance(target, RepositoryAccessError) else target,
            "status": "UNAVAILABLE" if isinstance(target, RepositoryAccessError) else "PINNED",
            "detail": str(target) if isinstance(target, RepositoryAccessError)
            else "Default branch resolved to a fixed commit for this comparison.",
        }
        for repository, target in targets.items()
    ]
    report["counts"] = dict(Counter(item["status"] for item in report["findings"]))
    return report
