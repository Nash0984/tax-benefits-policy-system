"""Evidence-only suggestions for moved records; never edits source references."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from policy_system.read_and_change_rules.policy_sources.source_evidence import (
    source_contains_exact_excerpt,
)


def source_records(value: Any) -> list[dict[str, Any]]:
    """Find records in complete JSON without assuming that they live under 'rules'."""
    records = []
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if isinstance(item.get("source"), dict) and "id" in item:
                records.append(item)
            else:
                pending.extend(reversed(list(item.values())))
        elif isinstance(item, list):
            pending.extend(reversed(item))
    return records


def evidence_file_lead(
    baseline: dict[str, Any], repository: str, revision: str, path: str, text: str,
    document: Any = None,
) -> dict[str, Any] | None:
    source = baseline.get("source")
    excerpt = source.get("snippet") if isinstance(source, dict) else None
    if not isinstance(excerpt, str) or not excerpt.strip():
        return None
    # JSON strings can be escaped in the file. Match each complete string separately,
    # never join unrelated records into an apparent quotation.
    strings = [text]
    pending = [document]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            strings.append(item)
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    if not any(source_contains_exact_excerpt(value, excerpt) for value in strings):
        # SQL's doubled apostrophes are literal escaping, not policy interpretation.
        if not path.lower().endswith(".sql") or not source_contains_exact_excerpt(
            text, excerpt.replace("'", "''"),
        ):
            return None
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return {
        "repository": repository, "path": path, "candidate_kind": "EVIDENCE_FILE_LEAD",
        "record": {"file_text": text, "file_sha256": digest, "matched_excerpt": excerpt},
        "evidence": {
            "complete_excerpt": "PRESENT_NOT_PROOF_OF_EQUIVALENCE",
            "effective_period": "UNRESOLVED",
            "review_dates": "UNRESOLVED",
            "unit": "UNRESOLVED",
            "conditions_values_and_limitations": "UNRESOLVED",
        },
        "changes": [],
        "gaps": [
            "This is a complete-file evidence lead, not a parsed equivalent policy rule.",
            "Dates, conditions, units and period applicability require Owner review. "
            "Upstream SQL and axiom code have not been executed.",
        ],
        "approval_status": "OWNER_CONFIRMATION_REQUIRED",
        "authority_check": {"status": "NOT_ESTABLISHED_FROM_FILE_LEAD"},
        "proposed_reference": {
            "reference_kind": "EVIDENCE_FILE_ONLY", "repository": repository,
            "revision": revision, "path": path, "file_sha256": digest,
            "matched_excerpt": excerpt,
        },
        "export_eligible": True,
    }


def parse_source_document(path: str, text: str) -> Any:
    return json.loads(text) if path.lower().endswith(".json") else None


def _same(before: Any, after: Any) -> bool:
    if type(before) is not type(after):
        return False
    if isinstance(before, dict):
        return before.keys() == after.keys() and all(
            _same(before[key], after[key]) for key in before
        )
    if isinstance(before, list):
        return len(before) == len(after) and all(
            _same(left, right) for left, right in zip(before, after, strict=True)
        )
    return bool(before == after)


def replacement_evidence(
    baseline: dict[str, Any], candidate: dict[str, Any],
) -> dict[str, str] | None:
    """An identifier alone is not evidence of continuity."""
    old_source = baseline.get("source")
    new_source = candidate.get("source")
    if not isinstance(old_source, dict) or not isinstance(new_source, dict):
        return None
    excerpt = old_source.get("snippet")
    exact_excerpt = (
        isinstance(excerpt, str) and bool(excerpt.strip())
        and excerpt == new_source.get("snippet")
    )
    content_keys = (baseline.keys() | candidate.keys()) - {"id", "title", "source"}
    complete_content = bool(content_keys) and all(
        key in baseline and key in candidate
        and _same(baseline[key], candidate[key])
        for key in content_keys
    )
    if not exact_excerpt and not complete_content:
        return None
    groups = {
        "complete_excerpt": (old_source.get("snippet"), new_source.get("snippet")),
        "quotation_hash": (old_source.get("snippetHash"), new_source.get("snippetHash")),
        "effective_period": (baseline.get("effective"), candidate.get("effective")),
        "unit": (baseline.get("unit"), candidate.get("unit")),
        "review_dates": (
            {k: old_source.get(k) for k in ("verifiedAt", "governing")},
            {k: new_source.get(k) for k in ("verifiedAt", "governing")},
        ),
        "conditions_values_and_limitations": (
            {k: baseline[k] for k in content_keys - {"effective", "unit"} if k in baseline},
            {k: candidate[k] for k in content_keys - {"effective", "unit"} if k in candidate},
        ),
    }
    return {
        name: "MATCH" if _same(before, after) else "CONFLICT"
        for name, (before, after) in groups.items()
    }


def proposed_reference(
    reference: dict[str, Any], revision: str, path: str, record: dict[str, Any],
) -> dict[str, Any]:
    """Return a new proposal, retaining the original reference separately in the report."""
    return {
        **reference, "revision": revision, "path": path, "rule_id": record.get("id"),
        "source_effective_from": (
            record["effective"].get("from") if isinstance(record.get("effective"), dict) else None
        ),
        "source_effective_to_inclusive": (
            record["effective"].get("to") if isinstance(record.get("effective"), dict) else None
        ),
    }
