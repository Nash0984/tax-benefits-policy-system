"""Published-rule checks in the shared evaluator; test fixtures are not legal approvals."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from policy_system.interfaces.http_api import EvaluationRequest, PolicyService
from policy_system.persistence.repository import PolicyRepository
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.rules.household_units import PersonFact
from policy_system.rules_corpus.published_rule_checks import (
    check_published_rule,
    validate_assertion_commands,
)
from policy_system.rules_corpus.published_rule_contracts import (
    PublishedRuleBinding,
    PublishedRuleFact,
    PublishedRuleRecord,
)

POLICY_DATE = date(2026, 11, 29)
RECORDED = datetime(2026, 12, 1, tzinfo=UTC)


def rule_fixture(**changes: object) -> PublishedRuleRecord:
    values: dict[str, object] = {
        "local_revision_id": "technical-fixture-revision",
        "publication_id": "technical-fixture-publication",
        "rule_id": "technical-resource-check",
        "version": 1,
        "program_code": "technical_test",
        "calculation_program": "SNAP",
        "jurisdiction_code": "pa",
        "source_repository": "technical-test-only",
        "source_record_id": "technical-resource-expression",
        "source_collection": "registered",
        "source_revision": "0" * 40,
        "source_digest": "sha256:" + "0" * 64,
        "source_owner_product": "jawn_iee",
        "source_expression": "(assert (>= resources 0))",
        "executable_expression": "(assert (>= resources 0))",
        "transformation_explanation": "No transformation; technical execution fixture only.",
        "bindings": [{
            "symbol": "resources",
            "sort": "Int",
            "unit": "cents",
            "source": "case_fact",
            "fact_key": "countable_resources_cents",
        }],
        "effective_from": date(2026, 1, 1),
        "recorded_from": datetime(2026, 1, 2, tzinfo=UTC),
        "citations": ["Technical execution fixture; not policy authority"],
        "authority_source_urls": ["https://example.gov/technical-test-only"],
        "authority_evidence_digest": "sha256:" + "0" * 64,
        "approved_by": "technical-test-only",
        "approved_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    values.update(changes)
    return PublishedRuleRecord.model_validate(values)


def check_fixture(
    rule: PublishedRuleRecord | None = None, *, values: dict[str, object] | None = None,
    facts: dict[str, PublishedRuleFact] | None = None,
):
    return check_published_rule(
        rule or rule_fixture(), SeedSqlMemoryRepository(),
        jurisdiction="pa", policy_date=POLICY_DATE, recorded_at=RECORDED,
        case_fields=values or {}, program_facts=facts or {}, member_ids={"adult"},
    )


def case_fixture(**changes: object) -> DwellingAndCaseFacts:
    return DwellingAndCaseFacts.model_validate({
        "jurisdiction": "pa",
        "as_of_date": POLICY_DATE,
        "as_of_recorded": RECORDED,
        **changes,
    })


def test_real_z3_execution_distinguishes_boundary_missing_and_unmet():
    boundary = check_fixture(values={"countable_resources_cents": 0})
    assert (boundary.status, boundary.solver_outcome) == ("SAT", "SAT")
    assert boundary.complete_eligibility_proof is False
    negative = check_fixture(values={"countable_resources_cents": -1})
    assert (negative.status, negative.solver_outcome) == ("UNMET_CONDITION", "UNSAT")
    missing = check_fixture()
    assert (missing.status, missing.solver_outcome) == ("MISSING_FACT", "NOT_RUN")
    assert missing.missing_facts == ["countable_resources_cents"]
    assert check_fixture(values={"countable_resources_cents": False}).status == "INVALID_BINDING"


def test_inconsistent_rule_is_not_household_ineligibility():
    conflict = rule_fixture(executable_expression="(assert (< resources resources))")
    result = check_fixture(conflict)
    assert result.status == "RULE_CONFLICT"
    assert result.solver_outcome == "UNSAT"
    assert result.missing_facts == []


@pytest.mark.parametrize("expression", [
    "(check-sat)",
    '(include "/etc/passwd")',
    "(declare-const resources Int)(assert (>= resources 0))",
    "(set-option :timeout 0)(assert true)",
    "(reset)(assert true)",
    "(assert true))",
    "(assert true) extra",
])
def test_forbidden_commands_and_declaration_collisions_never_execute(expression: str):
    result = check_fixture(rule_fixture(executable_expression=expression))
    assert result.status == "UNSUPPORTED_EXPRESSION"
    assert result.solver_outcome == "NOT_RUN"


def test_parser_rejects_unknown_symbols_and_quantifiers_without_guessing_types():
    for expression in [
        "(assert (>= undeclared 0))",
        "(assert (forall ((x Int)) (>= resources x)))",
    ]:
        assert check_fixture(
            rule_fixture(executable_expression=expression)
        ).status == "UNSUPPORTED_EXPRESSION"
    validate_assertion_commands("; (check-sat) is only a comment\n(assert true)")


def test_missing_parameter_and_real_parameter_version_trace_are_distinct():
    repo = SeedSqlMemoryRepository()
    binding = PublishedRuleBinding(
        symbol="limit", source="parameter", sort="Int", unit="bps",
        parameter_key="snap_gross_limit_bps", parameter_dimension="default",
    )
    rule = rule_fixture(
        executable_expression="(assert (> limit 0))", bindings=[binding],
    )
    result = check_fixture(rule)
    assert result.status == "SAT"
    trace = result.parameters[0]
    actual = repo.resolve_parameters(
        "pa", POLICY_DATE, [("snap_gross_limit_bps", "default")],
        as_of_recorded=RECORDED,
    )[("snap_gross_limit_bps", "default")]
    assert trace.parameter_id == actual.param_id
    assert trace.quote_sha256 == actual.quote_sha256

    missing = rule_fixture(bindings=[binding.model_copy(update={
        "parameter_key": "nonexistent_parameter",
    })], executable_expression="(assert (> limit 0))")
    assert check_fixture(missing).status == "MISSING_PARAMETER"


def test_program_facts_require_exact_type_unit_period_and_known_members():
    binding = PublishedRuleBinding(
        symbol="resources", source="program_fact", sort="Int", unit="cents",
        fact_key="resources", household_unit="test-program-unit",
        period_start=date(2026, 11, 1), period_end=date(2026, 12, 1),
    )
    rule = rule_fixture(bindings=[binding])
    fact = PublishedRuleFact(
        sort="Int", unit="cents", household_unit="test-program-unit",
        period_start=date(2026, 11, 1), period_end=date(2026, 12, 1),
        member_ids=["adult"], value=0,
    )
    assert check_fixture(rule, facts={"resources": fact}).status == "SAT"
    for changes in [
        {"unit": "dollars"},
        {"household_unit": "unrelated-household-unit"},
        {"period_start": date(2026, 10, 1)},
        {"member_ids": ["unknown-member"]},
    ]:
        assert check_fixture(rule, facts={
            "resources": fact.model_copy(update=changes),
        }).status == "INVALID_BINDING"
    with pytest.raises(ValidationError):
        PublishedRuleFact.model_validate({**fact.model_dump(), "value": True})


def test_shared_evaluator_does_not_execute_pending_corpus_or_change_base_results():
    repo = SeedSqlMemoryRepository()
    evaluator = MultiProgramEvaluator(repo)
    evaluation = evaluator.evaluate_all([], case_fixture())
    assert evaluation.published_rule_evaluation is not None
    assert evaluation.published_rule_evaluation.status == "NO_PUBLISHED_RULES"
    assert evaluation.published_rule_evaluation.imported_source_records == 581
    assert evaluation.published_rule_evaluation.checks == []
    assert evaluation.published_rule_evaluation.executed_rule_count == 0


def test_published_rule_checks_reach_shared_service_and_reconcile_existing_calculator(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("POLICY_SYSTEM_AUDIT_LOGGING", "1")
    repo = SeedSqlMemoryRepository()
    repo.published_rules.append(rule_fixture())
    service = PolicyService(repo)
    request = EvaluationRequest(
        members=[PersonFact(person_id="adult", age=35)],
        case=case_fixture(countable_resources_cents=-1),
    )
    # Navigator 4.4.0 has no audit-free evaluation, so this checks the audited one.
    response = service.evaluate_household(request)
    assert response.published_rule_evaluation is not None
    assert response.published_rule_evaluation.checks[0].status == "UNMET_CONDITION"
    snap = next(card for card in response.program_cards if card.program == "SNAP")
    assert snap.status == "RULE_REVIEW_REQUIRED"
    assert snap.monthly_display == "$0.00"
    recorded_case = repo.audit_log[-1]["input_payload"]["case"]
    assert "published_rule_facts" not in recorded_case


def test_effective_and_recorded_time_select_the_same_local_revision():
    repo = SeedSqlMemoryRepository()
    repo.published_rules.append(rule_fixture(
        effective_to=date(2027, 1, 1),
        recorded_to=datetime(2026, 12, 2, tzinfo=UTC),
    ))
    assert len(repo.list_published_rules("pa", POLICY_DATE, RECORDED)) == 1
    assert repo.list_published_rules(
        "pa", date(2027, 1, 1), RECORDED,
    ) == []
    assert repo.list_published_rules(
        "pa", POLICY_DATE, datetime(2026, 12, 2, tzinfo=UTC),
    ) == []


def test_joint_conflict_is_reported_even_when_individual_rules_are_satisfiable():
    repo = SeedSqlMemoryRepository()
    repo.published_rules.extend([
        rule_fixture(executable_expression="(assert (> resources 0))"),
        rule_fixture(
            local_revision_id="second-technical-revision", rule_id="second-technical-rule",
            executable_expression="(assert (< resources 0))",
        ),
    ])
    evaluation = MultiProgramEvaluator(repo).evaluate_all([], case_fixture(
        countable_resources_cents=0,
    ))
    assert evaluation.published_rule_evaluation is not None
    assert {check.status for check in evaluation.published_rule_evaluation.checks} == {"RULE_CONFLICT"}


def test_operational_solver_failure_is_not_missing_facts_or_unsat():
    with patch("policy_system.rules_corpus.published_rule_checks._solver", side_effect=RuntimeError("private detail")):
        result = check_fixture(values={"countable_resources_cents": 0})
    assert (result.status, result.solver_outcome) == ("OPERATIONAL_ERROR", "ERROR")
    assert "private detail" not in result.explanation


def test_published_rule_storage_integrity_and_replay_in_isolated_postgresql():
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        pytest.skip("PostgreSQL server tools are required for isolated published-rule storage checks.")
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    with tempfile.TemporaryDirectory(prefix="published-rules-pg-") as temporary:
        root = Path(temporary)
        data = root / "data"
        subprocess.run(
            [initdb, "-D", str(data), "-U", "rules_test", "--auth-local=trust",
             "--auth-host=reject", "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True,
        )
        subprocess.run(
            [pg_ctl, "-D", str(data), "-l", str(root / "server.log"),
             "-o", f"-F -k {root} -p 55449 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True,
        )
        try:
            with psycopg.connect(
                host=str(root), port=55449, dbname="postgres",
                user="rules_test", autocommit=True,
            ) as connection:
                for name in (
                    "001_schema.sql", "002_seed_programs.sql", "007_published_rules.sql",
                ):
                    connection.execute((migrations / name).read_text(), prepare=False)
                repo = PolicyRepository(connection)
                assert repo.list_published_rules("pa", POLICY_DATE, RECORDED) == []
                rule = rule_fixture()
                insert = """
                    INSERT INTO published_rules (
                        local_revision_id, rule_id, program_code, jurisdiction_code,
                        version, effective_period, recorded_period, rule_record
                    ) VALUES (%s, %s, %s, %s, %s,
                              daterange(%s, %s, '[)'), tstzrange(%s, %s, '[)'), %s)
                """

                def insert_record(record: PublishedRuleRecord) -> None:
                    connection.execute(insert, (
                        record.local_revision_id, record.rule_id, record.program_code,
                        record.jurisdiction_code, record.version,
                        record.effective_from, record.effective_to,
                        record.recorded_from, record.recorded_to,
                        Jsonb(record.model_dump(mode="json")),
                    ))

                insert_record(rule)
                current = repo.list_published_rules("phl", POLICY_DATE, RECORDED)
                assert [record.local_revision_id for record in current] == [
                    rule.local_revision_id,
                ]
                assert repo.list_published_rules(
                    "pa", date(2025, 12, 31), RECORDED,
                ) == []
                with pytest.raises(psycopg.errors.ExclusionViolation):
                    insert_record(rule_fixture(local_revision_id="overlapping-revision"))
                with pytest.raises(psycopg.errors.CheckViolation):
                    invalid = rule.model_dump(mode="json")
                    invalid["approved_by"] = None
                    connection.execute(
                        "UPDATE published_rules SET rule_record = %s",
                        (Jsonb(invalid),),
                    )
                assert repo.list_published_rules("pa", POLICY_DATE, RECORDED) == [rule]
        finally:
            subprocess.run(
                [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True, capture_output=True,
            )
