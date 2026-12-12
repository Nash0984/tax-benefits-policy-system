"""Complete field differences, evidence gaps and effective periods for source records."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Any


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
    elif isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for index, (left, right) in enumerate(zip(before, after, strict=True)):
            changes.extend(compare_fields(left, right, f"{prefix}[{index}]"))
    elif type(before) is not type(after) or before != after:
        changes.append({
            "field": prefix, "before": before, "after": after, "category": _category(prefix),
        })
    return changes


def approval_evidence(record: dict[str, Any]) -> dict[str, Any]:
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
