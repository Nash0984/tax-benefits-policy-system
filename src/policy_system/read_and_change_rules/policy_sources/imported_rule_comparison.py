"""Read-only comparison of packaged imports with revision-pinned repository records."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from typing import Any, Protocol, Self

from policy_system.read_and_change_rules.policy_sources.github_source_repository import (
    MAX_SOURCE_CORPUS_BYTES,
    RepositoryAccessError,
    RepositoryReader,
)
from policy_system.read_and_change_rules.policy_sources.source_evidence import (
    ApprovedSourceRetriever,
    SourceEvidenceError,
    SourceTextRetriever,
    source_contains_exact_excerpt,
)
from policy_system.read_and_change_rules.policy_sources.source_record_evidence import (
    approval_evidence,
    compare_fields,
    record_gaps,
    source_period,
)
from policy_system.read_and_change_rules.policy_sources.source_replacements import (
    evidence_file_lead,
    parse_source_document,
    proposed_reference,
    replacement_evidence,
    source_records,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


class ImportedDocumentRule(Protocol):
    """The fields of a packaged document verification rule that this comparison reads.

    GitHub main stores these rules in document_verification_rules; the documents part
    ports that table and its DocumentVerificationRuleRecord model.
    """

    rule_key: str
    program: str
    jurisdiction_code: str
    effective_from: date
    effective_to: date | None
    rule_definition: dict[str, object]
    source_quote: str
    checked_date: date

    def model_dump(self, *, mode: str = ...) -> dict[str, Any]: ...

    def model_copy(self, *, update: dict[str, Any] | None = ..., deep: bool = ...) -> Self: ...


def imported_rules() -> list[ImportedDocumentRule]:
    """Read all packaged historical periods, not just rules active on today's date.

    Returns an empty list until the packaged document verification rules are installed.
    """
    repo = SeedSqlMemoryRepository()
    stored: list[tuple[Any, Any, Any]] = getattr(repo, "document_verification_rules", [])
    return [
        record.model_copy(deep=True)
        for record, _, _ in stored
        if "project_reference" in record.rule_definition
    ]


def comparison_scope(records: list[ImportedDocumentRule]) -> dict[str, Any]:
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
    records: list[ImportedDocumentRule],
    reader: RepositoryReader,
    authority_reader: SourceTextRetriever | None = None,
    replacement_repositories: list[str] | None = None,
) -> dict[str, Any]:
    report = comparison_scope(records)
    report["replacement_repositories"] = list(dict.fromkeys(replacement_repositories or []))
    targets: dict[str, str | RepositoryAccessError] = {}
    files: dict[tuple[str, str, str], list[dict[str, Any]] | RepositoryAccessError] = {}
    relationships: dict[tuple[str, str, str], str] = {}
    corpora: dict[tuple[str, str], dict[str, str] | RepositoryAccessError] = {}
    parsed_corpora: dict[
        tuple[str, str],
        list[tuple[str, str, Any, list[dict[str, Any]], str | None]]
        | RepositoryAccessError,
    ] = {}
    # Without an explicit reader no host is approved, so no source is fetched.
    authority_reader = authority_reader or ApprovedSourceRetriever(allowed_hosts=frozenset())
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

    def find_replacements(
        finding: dict[str, Any], baseline: dict[str, Any], ref: dict[str, Any],
        repository: str, target: str,
    ) -> None:
        """Search complete source archives at fixed revisions, never execute their code."""
        search: dict[str, Any] = {
            "status": "COMPLETE", "repositories": [],
            "scope": "All repository JSON, SQL, TypeScript and SMT/axiom text files.",
            "limitations": "Other file formats are outside this search. File leads are not "
            "interpreted as equivalent rules or verified legal authority.",
            "files_examined": 0, "file_types_examined": {}, "gaps": [],
        }
        finding["replacement_search"] = search
        for search_repo in dict.fromkeys([repository, *report["replacement_repositories"]]):
            if search_repo not in targets:
                try:
                    targets[search_repo] = reader.resolve_revision(search_repo)
                except RepositoryAccessError as exc:
                    targets[search_repo] = exc
            revision = targets[search_repo]
            if isinstance(revision, RepositoryAccessError):
                search["status"] = "INCOMPLETE"
                search["gaps"].append({"repository": search_repo, "detail": str(revision)})
                continue
            search["repositories"].append({"repository": search_repo, "revision": revision})
            key = search_repo, revision
            if key not in corpora:
                try:
                    loaded = reader.read_sources(*key)
                    existing_bytes = sum(
                        len(text.encode("utf-8"))
                        for corpus in corpora.values() if isinstance(corpus, dict)
                        for text in corpus.values()
                    )
                    if existing_bytes + sum(
                        len(text.encode("utf-8")) for text in loaded.values()
                    ) > MAX_SOURCE_CORPUS_BYTES:
                        raise RepositoryAccessError(
                            "The complete multi-repository source corpus exceeds the memory limit."
                        )
                    corpora[key] = loaded
                except RepositoryAccessError as exc:
                    corpora[key] = exc
            corpus = corpora[key]
            if isinstance(corpus, RepositoryAccessError):
                search["status"] = "INCOMPLETE"
                search["gaps"].append({"repository": search_repo, "detail": str(corpus)})
                continue
            if key not in parsed_corpora:
                parsed: list[tuple[str, str, Any, list[dict[str, Any]], str | None]] = []
                for source_path, source_text in sorted(corpus.items()):
                    document = None
                    error = None
                    try:
                        document = parse_source_document(source_path, source_text)
                    except (json.JSONDecodeError, RecursionError):
                        error = (
                            "Complete JSON could not be interpreted; only file evidence "
                            "leads can be shown for this file."
                        )
                    parsed.append((
                        source_path, source_text, document, source_records(document), error,
                    ))
                parsed_corpora[key] = parsed
            parsed_sources = parsed_corpora[key]
            if isinstance(parsed_sources, RepositoryAccessError):
                search["status"] = "INCOMPLETE"
                search["gaps"].append({"repository": search_repo, "detail": str(parsed_sources)})
                continue
            for path, text, document, rules, parse_error in parsed_sources:
                search["files_examined"] += 1
                suffix = path.rsplit(".", 1)[-1].lower() if "." in path else "no extension"
                search["file_types_examined"][suffix] = (
                    search["file_types_examined"].get(suffix, 0) + 1
                )
                if parse_error:
                    search["status"] = "INCOMPLETE"
                    search["gaps"].append({
                        "repository": search_repo, "path": path, "detail": parse_error,
                    })
                matched = False
                for candidate in rules:
                    evidence = replacement_evidence(baseline, candidate)
                    if evidence is None:
                        continue
                    matched = True
                    add_replacement(finding, baseline, ref, search_repo, revision,
                                    path, candidate, evidence, rules)
                if not matched:
                    lead = evidence_file_lead(baseline, search_repo, revision, path, text, document)
                    if lead:
                        finding["replacement_candidates"].append(lead)
        finding["replacement_ambiguity"] = len(finding["replacement_candidates"]) > 1

    def add_replacement(
        finding: dict[str, Any], baseline: dict[str, Any], ref: dict[str, Any],
        repository: str, target: str, path: str, candidate: dict[str, Any],
        evidence: dict[str, str], rules: list[dict[str, Any]],
    ) -> None:
        gaps = record_gaps(candidate)
        identity = candidate.get("id")
        if not isinstance(identity, str) or not identity.strip():
            gaps.append("The replacement record identifier is missing or invalid.")
        try:
            period = source_period(candidate)
            identities = 0
            for record in rules:
                try:
                    if record.get("id") == identity and source_period(record) == period:
                        identities += 1
                except (ValueError, OverflowError):
                    continue
            if identities != 1:
                gaps.append(
                    "The proposed file, identifier and period do not identify one record."
                )
        except (ValueError, OverflowError):
            pass  # record_gaps already reports the invalid period.
        finding["replacement_candidates"].append({
            "repository": repository, "path": path, "record": candidate, "evidence": evidence,
            "candidate_kind": "STRUCTURED_RECORD_COMPARISON",
            "changes": compare_fields(baseline, candidate), "gaps": gaps,
            "approval_status": "OWNER_CONFIRMATION_REQUIRED",
            "authority_check": authority_check(candidate),
            "proposed_reference": {
                **proposed_reference(ref, target, path, candidate), "repository": repository,
            },
            "export_eligible": not gaps,
        })

    for rule in records:
        ref = rule.rule_definition.get("project_reference")
        finding: dict[str, Any] = {
            "import_key": rule.rule_key, "source_rule_id": None, "repository": None,
            "path": None, "pinned_revision": None, "target_revision": None,
            "status": "SOURCE_GAP", "import_gaps": [], "limitations": [],
            "pinned_record": None, "candidates": [],
            "replacement_candidates": [],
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
                       source_rule_id=source_id, original_reference=dict(ref))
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
            try:
                current = [
                    record for record in read(repository, target, path)
                    if record.get("id") == source_id
                ]
            except RepositoryAccessError as exc:
                current = []
                finding["import_gaps"].append(str(exc))
            if not current:
                finding["import_gaps"].append(
                    "The referenced record is absent at the target revision; a rename or "
                    "removal is unresolved, not proof the requirement was repealed."
                )
                find_replacements(finding, baseline, ref, repository, target)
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
                evidence = approval_evidence(candidate)
                reviewed = bool(evidence.get("verifiedBy") and evidence.get("verifiedAt"))
                substantive = any(
                    change["category"] not in {"record_metadata", "approval_and_review_dates"}
                    for change in changes
                )
                if not changes:
                    approval = "RECORDED_REVIEW_UNCHANGED" if reviewed else "UNAPPROVED_CANDIDATE"
                elif reviewed and approval_evidence(comparison_base) != evidence:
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
            if not finding["import_gaps"] and not any(
                replacement_evidence(baseline, candidate) for candidate in current
            ):
                finding["import_gaps"].append(
                    "The identifier matches but the complete quotation and policy content "
                    "differ; identifier matching alone does not establish record continuity."
                )
                finding["status"] = "SOURCE_GAP"
                find_replacements(finding, baseline, ref, repository, target)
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
