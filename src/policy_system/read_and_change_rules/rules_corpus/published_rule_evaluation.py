"""Checks locally published corpus rules inside the shared multi-program evaluation."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date, datetime

from policy_system.read_and_change_rules.published_rules_repository import (
    PublishedRulesRepositoryProtocol,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_checks import (
    UnsupportedRuleExpression,
    check_published_rule,
    rule_set_conflict,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleEvaluation,
    PublishedRuleFact,
)
from policy_system.read_and_change_rules.rules_corpus.source_rule_corpus import rules_corpus_summary
from policy_system.stored_records.repository_models import PolicyRepositoryProtocol

logger = logging.getLogger(__name__)


def evaluate_published_rules(
    repo: PolicyRepositoryProtocol,
    *,
    jurisdiction: str,
    policy_date: date,
    recorded_at: datetime,
    case_fields: Mapping[str, object],
    program_facts: Mapping[str, Mapping[str, PublishedRuleFact]],
    member_ids: set[str],
) -> PublishedRuleEvaluation:
    import_summary = rules_corpus_summary()["import_completeness"]
    representation_counts = {
        "registered_rules": import_summary["registered_records"],
        "alternate_rule_export_records": import_summary["alternate_rule_records"],
        "high_gap_representation_records": import_summary["high_gap_representation_records"],
        "legacy_rule_representations": import_summary["legacy_imported_records"],
        "formal_adapter_records": import_summary["formal_adapter_records"],
        "parameter_records": import_summary["parameter_records"],
        "program_catalog_records": import_summary["program_catalog_rows"],
        "parameter_source_files": import_summary["parameter_source_file_count"],
        "pinned_source_files": import_summary["pinned_repository_source_files"],
    }
    result = PublishedRuleEvaluation(
        status="UNAVAILABLE",
        imported_source_records=import_summary["registered_records"],
        imported_source_representations=sum(representation_counts.values()),
        source_representation_counts=representation_counts,
        published_rule_count=0,
        executed_rule_count=0,
        policy_date=policy_date,
        recorded_at=recorded_at,
        explanation=(
            "Imported-rule coverage could not be verified. Existing program calculations "
            "are separate from imported-rule coverage."
        ),
    )
    if not isinstance(repo, PublishedRulesRepositoryProtocol):
        # A wrapped or simulated repository without corpus storage cannot report coverage.
        return result
    try:
        rules = repo.list_published_rules(
            jurisdiction=jurisdiction, as_of=policy_date, as_of_recorded=recorded_at,
        )
    except Exception:
        logger.error("published_rule_evaluation_unavailable")
        return result
    if not rules:
        result.status = "NO_PUBLISHED_RULES"
        result.explanation = (
            "No locally published imported rules apply at this policy snapshot. "
            "Pending source records do not change existing calculations or establish "
            "eligibility for additional programs."
        )
        return result
    result.published_rule_count = len(rules)
    result.checks = [
        check_published_rule(
            rule, repo,
            jurisdiction=jurisdiction, policy_date=policy_date, recorded_at=recorded_at,
            case_fields=case_fields,
            program_facts=program_facts.get(rule.program_code, {}),
            member_ids=member_ids,
        )
        for rule in rules
    ]
    for program in {rule.program_code for rule in rules}:
        group = [rule for rule in rules if rule.program_code == program]
        checks = [check for check in result.checks if check.program_code == program]
        if any(check.status in {
            "UNSUPPORTED_EXPRESSION", "OPERATIONAL_ERROR", "TIMEOUT", "UNKNOWN",
        } for check in checks):
            continue
        try:
            if rule_set_conflict(group):
                for check in checks:
                    check.status = "RULE_CONFLICT"
                    check.solver_outcome = "UNSAT"
                    check.explanation = (
                        "Applicable rules have conflicting identities, bindings, or assertions. "
                        "This is not household ineligibility."
                    )
        except UnsupportedRuleExpression:
            for check in checks:
                check.status = "UNSUPPORTED_EXPRESSION"
                check.solver_outcome = "NOT_RUN"
                check.explanation = "Joint rule validation encountered an unsupported expression."
        except Exception:
            for check in checks:
                check.status = "UNKNOWN"
                check.solver_outcome = "UNKNOWN"
                check.explanation = "Joint rule consistency could not be established."
    result.executed_rule_count = sum(
        check.solver_outcome in {"SAT", "UNSAT", "UNKNOWN"} for check in result.checks
    )
    result.status = (
        "CHECKED"
        if all(check.status in {"SAT", "UNMET_CONDITION"} for check in result.checks)
        else "INCOMPLETE"
    )
    result.explanation = (
        "Locally published imported rules were checked using explicit typed inputs "
        "and effective-dated parameters. A satisfiable rule subset is not complete "
        "program eligibility or a benefit calculation."
    )
    return result
