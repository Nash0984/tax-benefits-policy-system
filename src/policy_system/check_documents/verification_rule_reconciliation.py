"""Explicit, read-only comparison of the packaged document verification rules with PostgreSQL.

Run it with `policy-system check-verification-rules`. It reads migrations 010 and 011, compares
every packaged rule with the visible database record, and never writes, replaces or falls back
to seed data.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import UTC, date, datetime

import psycopg

from policy_system.check_documents.repository_document_rules import (
    DocumentVerificationRuleRecord,
    parse_document_rule_seed,
)
from policy_system.settings import REPO_ROOT_DIR
from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

PACKAGED_RULE_MIGRATION_NUMBERS = (10, 11)


def _packaged_rules() -> dict[str, tuple[str, DocumentVerificationRuleRecord]]:
    directory = REPO_ROOT_DIR / "migrations"
    rules: dict[str, tuple[str, DocumentVerificationRuleRecord]] = {}
    for number in PACKAGED_RULE_MIGRATION_NUMBERS:
        paths = sorted(directory.glob(f"{number:03d}_*.sql"))
        if len(paths) != 1:
            raise ValueError("Expected exactly one packaged migration per number.")
        path = paths[0]
        seed = parse_document_rule_seed([path.read_text(encoding="utf-8")])
        if not seed.rules:
            raise ValueError("Packaged migration contains no parsed verification rules.")
        for rule, _, _ in seed.rules:
            if rule.rule_id in rules:
                raise ValueError("Packaged verification rule IDs must be unique.")
            rules[rule.rule_id] = (path.name, rule)
    return rules


def _paths(expected: object, actual: object, path: str) -> list[str]:
    """Compare JSON recursively, preserving array order and JSON scalar types."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        differences: list[str] = []
        for key in sorted(expected.keys() | actual.keys()):
            child = f"{path}[{json.dumps(key, ensure_ascii=True)}]"
            if key not in expected:
                differences.append(f"ADDED {child}")
            elif key not in actual:
                differences.append(f"MISSING {child}")
            else:
                differences.extend(_paths(expected[key], actual[key], child))
        return differences
    if isinstance(expected, list) and isinstance(actual, list):
        differences = []
        for index in range(max(len(expected), len(actual))):
            child = f"{path}[{index}]"
            if index >= len(expected):
                differences.append(f"ADDED {child}")
            elif index >= len(actual):
                differences.append(f"MISSING {child}")
            else:
                differences.extend(_paths(expected[index], actual[index], child))
        return differences
    # bool is an int subclass in Python, but is not a JSON number.
    if (isinstance(expected, bool) != isinstance(actual, bool)) or expected != actual:
        return [f"CHANGED {path}"]
    return []


def _safe(value: object) -> str:
    """Escape terminal control characters in policy identifiers and metadata."""
    return json.dumps(value, ensure_ascii=True, default=str)


def _visibility_issues(repo: PolicyRepository) -> list[str]:
    """Use PostgreSQL's effective-role checks, not policy-expression guesses."""
    issues = []
    for table in ("document_verification_rules", "jurisdictions"):
        with repo._checkout() as conn:
            row = conn.execute("""
                SELECT c.relkind, c.relrowsecurity, c.relforcerowsecurity,
                       pg_catalog.row_security_active(c.oid),
                       pg_catalog.has_table_privilege(c.oid, 'SELECT')
                FROM pg_catalog.pg_class c
                WHERE c.oid = pg_catalog.to_regclass(%s)
            """, (table,)).fetchone()
        if row is None:
            issues.append(f"{table}: required policy table is missing or not visible.")
            continue
        kind, enabled, forced, active, readable = row
        if kind not in ("r", "p"):
            issues.append(
                f"{table}: resolved relation is not a base or partitioned table; "
                "unrestricted record visibility cannot be established."
            )
        if not readable:
            issues.append(f"{table}: database role lacks required read permission (SELECT).")
        if active:
            issues.append(
                f"{table}: row-level security applies to the effective role "
                f"(enabled={enabled}, forced={forced}); records may be hidden. "
                "This does not establish whether any rows are actually hidden."
            )
    return issues


def reconcile_verification_rules(
    repo: PolicyRepository, as_of: date, jurisdiction: str | None = None,
) -> tuple[str, int]:
    issues = _visibility_issues(repo)
    if issues:
        return "\n".join([
            "Result: INCOMPLETE_COVERAGE",
            "Check incomplete: unrestricted database coverage could not be established.",
            *issues,
            "No record comparisons were performed; unseen IDs are not verified absent.",
            "No changes were made. An authorized database operator must review visibility; "
            "this check never changes grants, policies, credentials, or policy records.",
        ]), 2
    packaged = _packaged_rules()
    approved = repo.list_verification_rule_approved_additions()
    recorded_at = datetime.now(UTC)
    rows = repo.document_verification_inventory(recorded_at)
    actual_by_id = {row["rule_id"]: row for row in rows}
    counts: Counter[str] = Counter()
    lines = [
        "Packaged verification-rule coverage (migrations 010 and 011)",
        "Read-only comparison of visible policy records; NOT migration execution history.",
        "Visibility: required tables are readable and row-level security is not active "
        "for the effective role.",
        "No household data, writes, record replacement, or runtime fallback values.",
        f"Policy query date: {as_of.isoformat()}",
        f"Recorded-time query snapshot: {recorded_at.isoformat()}",
        "Policy periods include their start and exclude their end.",
        "Recorded periods reflect database insertion/history, not packaged legal dates.",
        "Recorded-period starts are not compared with the seed parser's test timestamp.",
    ]
    for rule_id, (migration, expected) in packaged.items():
        actual = actual_by_id.get(rule_id)
        label = f"{rule_id} {_safe(expected.rule_key)} ({migration})"
        window = (
            f"[{expected.effective_from}, {expected.effective_to or 'unbounded'})"
        )
        lines.append(
            f"\n{label}\n"
            f"  Packaged query scope: program={_safe(expected.program)}, "
            f"jurisdiction={_safe(expected.jurisdiction_code)}, "
            f"purpose={_safe(expected.verification_purpose)}, "
            f"stage={_safe(expected.case_stage)}, period={window}"
        )
        if actual is None:
            counts["MISSING_RECORD"] += 1
            lines.append("  MISSING_RECORD: this ID is absent from visible database records.")
            continue
        expected_fields = expected.model_dump(mode="json")
        actual_fields = {
            key: (value.isoformat() if isinstance(value, date) else value)
            for key, value in actual.items() if key in expected_fields
        }
        additions: list[str] = []
        definition = actual_fields["rule_definition"]
        if isinstance(definition, dict):
            definition = definition.copy()
            actual_fields["rule_definition"] = definition
            for key, value in approved.get(rule_id, {}).items():
                if key not in expected.rule_definition and (
                    key in definition and not _paths(value, definition[key], key)
                ):
                    del definition[key]
                    additions.append(key)
        differences = _paths(expected_fields, actual_fields, "record")
        expected_period = f"[{expected.effective_from},{expected.effective_to or ''})"
        if actual["effective_period"] != expected_period:
            differences.append("CHANGED record.effective_period")
        if differences:
            counts["CHANGED_DEFINITION"] += 1
            lines.append("  CHANGED_DEFINITION (review required):")
            lines.extend(f"    {difference}" for difference in differences)
        elif additions:
            counts["APPROVED_ADDITIONS"] += 1
        else:
            counts["EXACT_MATCH"] += 1
            lines.append("  EXACT_MATCH")
        if additions:
            lines.append(
                "  APPROVED_ADDITIONS preserved: " + ", ".join(_safe(k) for k in additions)
            )
            lines.append(
                "  The stored source_scope takes display precedence over source_boundary; "
                "this is not an exact display match."
            )
        if not actual["currently_recorded"]:
            counts["NOT_CURRENTLY_RECORDED"] += 1
            lines.append(
                "  NOT_CURRENTLY_RECORDED: the ID exists but is excluded from current queries."
            )
        lines.append(
            f"  Stored policy period={_safe(actual['effective_period'])}; "
            f"recorded period={_safe(actual['recorded_period'])}"
        )
    extra_ids = actual_by_id.keys() - packaged.keys()
    for rule_id in sorted(extra_ids):
        counts["ADDITIONAL_RECORD"] += 1
        lines.append(f"\nADDITIONAL_RECORD (review required): {_safe(rule_id)}")

    seed = SeedSqlMemoryRepository()
    known = {j.code for j in repo.list_jurisdictions()}
    if jurisdiction is not None and jurisdiction not in known:
        raise ValueError("The requested jurisdiction is not present in the database.")
    scopes = (
        {(jurisdiction, rule.program) for _, rule in packaged.values()}
        if jurisdiction is not None else
        {(rule.jurisdiction_code, rule.program) for _, rule in packaged.values()}
    )
    lines.extend([
        "\nQuery implications",
        "Jurisdiction queries include the requested jurisdiction and its ancestors only.",
        "They do not include sibling or child jurisdictions. Stage 'any' also matches.",
        "Rule presence does not establish legal completeness or the first legal effective date.",
        "Scope: requested jurisdiction." if jurisdiction else
        "Scope: each packaged rule's native jurisdiction/program pair; "
        "use --jurisdiction for a specific descendant such as a municipality.",
    ])
    # Check all shared jurisdiction chains, not only native rule jurisdictions.
    for code in sorted(known & seed.jurisdictions.keys()):
        actual_chain = repo.jurisdiction_chain(code)
        expected_chain = seed.jurisdiction_chain(code)
        if actual_chain != expected_chain:
            counts["JURISDICTION_DIFFERENCE"] += 1
            lines.append(
                f"  JURISDICTION_DIFFERENCE {_safe(code)}: "
                f"packaged={_safe(expected_chain)}, stored={_safe(actual_chain)}"
            )
    for code in sorted(seed.jurisdictions.keys() - known):
        counts["JURISDICTION_DIFFERENCE"] += 1
        lines.append(f"  JURISDICTION_DIFFERENCE: packaged jurisdiction {_safe(code)} absent.")
    if jurisdiction is not None:
        lines.append(f"  Requested chain: {_safe(repo.jurisdiction_chain(jurisdiction))}")
        if jurisdiction not in seed.jurisdictions:
            counts["JURISDICTION_DIFFERENCE"] += 1
            lines.append(
                "  JURISDICTION_DIFFERENCE: requested jurisdiction has no packaged ancestry; "
                "expected query coverage cannot be established."
            )
    for code, program in sorted(scopes):
        expected_ids = {
            rule.rule_id for _, rule in packaged.values()
            if rule.program == program and rule.jurisdiction_code in seed.jurisdiction_chain(code)
            and rule.effective_from <= as_of
            and (rule.effective_to is None or as_of < rule.effective_to)
        }
        actual_ids = {
            rule.rule_id for rule in repo.list_document_verification_rules(
                program, code, as_of, as_of_recorded=recorded_at,
            )
        }
        missing = sorted(expected_ids - actual_ids)
        added = sorted(actual_ids - expected_ids)
        lines.append(
            f"  {_safe(code)} / {_safe(program)}: "
            f"packaged={len(expected_ids)}, returned={len(actual_ids)}"
        )
        if missing or added:
            counts["QUERY_DIFFERENCE"] += 1
            lines.append(f"    QUERY_DIFFERENCE: missing={_safe(missing)}, added={_safe(added)}")
    lines.append(f"\nPackaged records: {len(packaged)}; visible database records: {len(rows)}")
    lines.extend(f"{status}: {count}" for status, count in sorted(counts.items()))
    needs_review = any(
        count for status, count in counts.items()
        if status not in {"EXACT_MATCH", "APPROVED_ADDITIONS"}
    )
    lines.append("Result: REVIEW_REQUIRED" if needs_review else "Result: COVERAGE_MATCH")
    return "\n".join(lines), 1 if needs_review else 0


def run_verification_rule_check(as_of: date, jurisdiction: str | None = None) -> int:
    """Own and close a read-only, repeatable PostgreSQL snapshot; never use seed fallback."""
    url = (
        os.environ.get("POLICY_SYSTEM_DATABASE_URL", "").strip()
        or os.environ.get("DATABASE_URL", "").strip()
    )
    if not url:
        print(
            "Check incomplete: configure POLICY_SYSTEM_DATABASE_URL or DATABASE_URL. "
            "SQL-seed development mode is not supported for this check.",
            file=sys.stderr,
        )
        return 2
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=10) as connection:
            with connection.transaction():
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                connection.execute("SET LOCAL statement_timeout = '30s'")
                # PostgreSQL raises rather than silently filtering if RLS changes mid-check.
                # This setting does not bypass RLS or change any policy.
                connection.execute("SET LOCAL row_security = off")
                report, code = reconcile_verification_rules(
                    # The check compares what is stored at this moment, so it reads no snapshot
                    # kept from earlier.
                    PolicyRepository(connection, snapshot_check_seconds=0), as_of, jurisdiction,
                )
        print(report)
        return code
    except psycopg.Error as exc:
        # Driver messages can contain the DSN, passwords, or server-supplied payloads.
        reason = {
            "42P01": "required policy table is missing",
            "42703": "required policy column is missing",
            "42501": "database role lacks required read permission",
            "57014": "database read exceeded its time limit or was cancelled",
            "25006": "database attempted a write during the read-only check",
        }.get(exc.sqlstate or "", "database connection or policy query failed")
        print(f"Check incomplete: {reason}. No changes were made.", file=sys.stderr)
        return 2
    except (ValueError, OSError, KeyError, TypeError):
        print(
            "Check incomplete: requested jurisdiction is unknown, policy data is invalid, "
            "or packaged-rule parsing failed. No changes were made.",
            file=sys.stderr,
        )
        return 2
