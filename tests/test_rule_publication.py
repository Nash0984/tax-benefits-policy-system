"""Loading the corpus and publishing one rule; test authorities are not legal evidence."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.repository import PolicyRepository
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.rules.household_units import PersonFact
from policy_system.rules_corpus.published_rule_contracts import PublishedRuleFact
from policy_system.rules_corpus.rule_publication import (
    RuleActivationRequest,
    RulePublicationConflict,
    RulePublicationService,
)
from policy_system.rules_corpus.source_rule_corpus import (
    get_rules_corpus_item,
    rules_corpus_records,
)
from policy_system.security.staff_principal import StaffPrincipal, require_staff_principal

SOURCE_ID = "axiomData/pa:fr_pa_tanf_lifetime_limit"
OWNER = StaffPrincipal("test-owner", "owner", "test-owner-org")
AUTHORITY_TEXT = "Technical fixture: this sentence tests exact source retrieval only."


class TestAuthorityRetriever:
    __test__ = False

    def retrieve_text(self, url: str) -> str:
        assert url == "https://example.gov/technical-activation-test"
        return AUTHORITY_TEXT


def activation_request(**updates: object) -> RuleActivationRequest:
    item = get_rules_corpus_item("registered", SOURCE_ID)
    assert item is not None
    values: dict[str, object] = {
        "collection": "registered", "source_item_id": SOURCE_ID,
        "expected_source_digest": item["source_record_digest"],
        "effective_from": "2025-10-01",
        "executable_expression": item["z3_logic"],
        "transformation_explanation": (
            "Technical fixture only: source expression unchanged; "
            "this does not approve or validate the policy."
        ),
        "bindings": [{
            "symbol": "tanfCountableMonths", "sort": "Int", "unit": "months",
            "source": "program_fact", "fact_key": "tanf_countable_months",
            "household_unit": "test_tanf_unit",
            "period_start": "2026-11-01", "period_end": "2026-12-01",
        }],
        "authorities": [{
            "url": "https://example.gov/technical-activation-test", "quote": AUTHORITY_TEXT,
        }],
    }
    values.update(updates)
    return RuleActivationRequest.model_validate(values)


@pytest.fixture(autouse=True)
def owner_configuration(monkeypatch):
    monkeypatch.setenv("AUTH0_OWNER_ORGANIZATION_ID", "test-owner-org")


def test_full_import_keeps_all_representation_identities_and_raw_files():
    records = rules_corpus_records()
    assert len(records) == len({(row["collection"], row["item_id"]) for row in records}) == 3047
    files = [row for row in records if row["collection"] == "source_files"]
    assert len(files) == 305
    assert all("content" in row["source_file"] for row in files)
    high_gap = [
        row for row in records if row["collection"] == "alternate_rules"
        and row["export_name"] == "HIGH_GAP_AXIOMS"
    ]
    assert len(high_gap) == 12  # Two export contexts, not twelve distinct source rules.
    assert len({row["source_record_digest"] for row in high_gap}) == 6


def test_repeat_import_is_idempotent_and_differing_stored_content_stops_whole_load():
    store = SeedSqlMemoryRepository().published_rule_store()
    initial = store.import_corpus()
    assert initial["stored_records"] == initial["inserted_records"] == 3047
    assert store.import_corpus()["inserted_records"] == 0
    key = next(iter(store.imported))
    store.imported[key]["citation"] = "Different stored content"
    before = dict(store.imported)
    with pytest.raises(RulePublicationConflict, match="differs"):
        store.import_corpus()
    assert store.imported == before


def test_import_is_not_activation_and_only_owner_can_prepare_activation():
    repo = SeedSqlMemoryRepository()
    repo.published_rule_store().import_corpus()
    assert repo.published_rules == []
    service = RulePublicationService(repo, TestAuthorityRetriever())
    for principal in (
        StaffPrincipal("reviewer", "reviewer", "test-owner-org"),
        StaffPrincipal("wrong-org-owner", "owner", "other"),
    ):
        with pytest.raises(PermissionError):
            service.prepare(activation_request(), principal)
    assert repo.published_rules == []


def test_source_digest_expression_and_authority_failures_do_not_activate():
    repo = SeedSqlMemoryRepository()
    repo.published_rule_store().import_corpus()
    service = RulePublicationService(repo, TestAuthorityRetriever())
    for changes in (
        {"expected_source_digest": "sha256:" + "0" * 64},
        {"executable_expression": "(check-sat)"},
        {"executable_expression": "(assert (> unknownSymbol 0))"},
        {"authorities": [{
            "url": "https://example.gov/technical-activation-test",
            "quote": "Text not present in the source",
        }]},
    ):
        report = service.activate(activation_request(**changes), OWNER)
        assert not report.valid and report.issues
        assert repo.published_rules == []


def test_real_activation_enters_existing_engine_and_preserves_recorded_history():
    repo = SeedSqlMemoryRepository()
    service = RulePublicationService(repo, TestAuthorityRetriever())
    missing = service.activate(activation_request(), OWNER)
    assert not missing.valid and "Load" in missing.issues[0]
    repo.published_rule_store().import_corpus()
    before = datetime.now(UTC)
    report = service.activate(activation_request(), OWNER)
    rule = report.published_revision
    assert report.valid and rule is not None
    assert rule.approved_by == OWNER.subject and rule.authority_evidence[0].quote == AUTHORITY_TEXT
    assert repo.list_published_rules("pa", date(2026, 11, 29), before) == []
    fact = PublishedRuleFact(
        sort="Int", unit="months", household_unit="test_tanf_unit",
        period_start=date(2026, 11, 1), period_end=date(2026, 12, 1),
        member_ids=["person"], value=60,
    )
    members = [PersonFact(person_id="person", age=35)]
    for value, expected in ((60, "SAT"), (61, "UNMET_CONDITION")):
        case = DwellingAndCaseFacts(
            jurisdiction="pa", as_of_date=date(2026, 11, 29),
            published_rule_facts={"pa_tanf": {
                "tanf_countable_months": fact.model_copy(update={"value": value}),
            }},
        )
        result = MultiProgramEvaluator(repo).evaluate_all(members, case)
        assert result.published_rule_evaluation is not None
        assert result.published_rule_evaluation.checks[0].status == expected
        assert not result.published_rule_evaluation.complete_eligibility_proof
    after_first = datetime.now(UTC)
    repeated = service.activate(activation_request(), OWNER)
    assert not repeated.valid and any("conflict" in issue for issue in repeated.issues)
    replacement = service.activate(activation_request(
        expected_previous_revision_id=rule.local_revision_id,
    ), OWNER).published_revision
    assert replacement is not None and replacement.version == 2
    historical = repo.list_published_rules("pa", date(2026, 11, 29), after_first)
    assert [row.local_revision_id for row in historical] == [rule.local_revision_id]
    assert repo.published_rules[0].recorded_to == replacement.recorded_from
    assert repo.audit_log == []


def test_cross_rule_conflict_rolls_back_replacement_and_stale_owner_revision_is_rejected():
    repo = SeedSqlMemoryRepository()
    repo.published_rule_store().import_corpus()
    service = RulePublicationService(repo, TestAuthorityRetriever())
    first = service.activate(activation_request(), OWNER).published_revision
    assert first is not None
    invalid = service.activate(activation_request(
        expected_previous_revision_id=first.local_revision_id,
        executable_expression="(assert (< tanfCountableMonths tanfCountableMonths))",
    ), OWNER)
    assert not invalid.valid and any("conflict" in issue for issue in invalid.issues)
    assert len(repo.published_rules) == 1
    assert repo.published_rules[0].recorded_to is None
    stale = service.activate(activation_request(
        expected_previous_revision_id="not-the-reviewed-revision",
    ), OWNER)
    assert not stale.valid and any("no longer current" in issue for issue in stale.issues)


def test_load_and_activation_routes_are_owner_only_and_not_mcp_tools():
    original_source_records = rules_corpus_records()
    service = PolicyService(SeedSqlMemoryRepository())
    app, mcp = create_app_and_mcp(lambda: service)
    paths = [
        "/api/v1/studio/axiom-corpus/storage",
        "/api/v1/studio/axiom-corpus/load",
        "/api/v1/studio/axiom-corpus/check",
        "/api/v1/studio/axiom-corpus/activate",
    ]
    with TestClient(app) as client:
        for path in paths:
            response = client.get(path) if path.endswith("/storage") else client.post(
                path, json=activation_request().model_dump(mode="json"),
            )
            assert response.status_code in (401, 503)
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "reviewer", "reviewer", "test-owner-org",
        )
        for path in paths:
            response = client.get(path) if path.endswith("/storage") else client.post(
                path, json=activation_request().model_dump(mode="json"),
            )
            assert response.status_code == 403
        app.dependency_overrides[require_staff_principal] = lambda: OWNER
        loaded = client.post(paths[1])
        assert loaded.status_code == 200 and loaded.json()["stored_records"] == 3047
        assert loaded.headers["cache-control"] == "no-store, private"
        with patch(
            "policy_system.rules_corpus.rule_publication.ApprovedSourceRetriever",
            return_value=TestAuthorityRetriever(),
        ):
            checked = client.post(paths[2], json=activation_request().model_dump(mode="json"))
            assert checked.status_code == 200 and checked.json()["valid"]
            activated = client.post(paths[3], json=activation_request().model_dump(mode="json"))
            assert activated.status_code == 200 and activated.json()["published_revision"]
        page = client.get("/api/v1/studio/axiom-corpus", params={"query": SOURCE_ID}).json()
        item = next(item for item in page["items"] if item["item_id"] == SOURCE_ID)
        assert item["local_status"] == "locally_activated"
        assert page["summary"]["working_eligibility_coverage"]["locally_published_rules"] == 1
        assert page["summary"]["all_imported_policy_rule_and_parameter_records_pending"] is False
        assert rules_corpus_records() == original_source_records
        reloaded = client.post(paths[1])
        assert reloaded.status_code == 200 and reloaded.json()["inserted_records"] == 0
        source_item = get_rules_corpus_item("registered", SOURCE_ID)
        assert source_item is not None and source_item["local_status"] == "pending_owner_review"
        assert "local_publication" not in source_item
    # These operations are registered only as protected HTTP routes.
    import asyncio

    tool_names = {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert not any("activate" in name or "publish" in name or "load_rules_corpus" in name
                   for name in tool_names)


def test_atomic_load_activation_and_replay_in_isolated_postgresql():
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        pytest.skip("PostgreSQL server tools are required for isolated publication checks.")
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    with tempfile.TemporaryDirectory(prefix="rule-publication-pg-") as temporary:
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
            ) as conn:
                for name in (
                    "001_schema.sql", "002_seed_programs.sql",
                    "007_published_rules.sql",
                    "008_imported_rule_records.sql",
                    "009_rule_source_collection_and_approved_source_hosts.sql",
                    # db-sync runs the numbered migrations on every sync.
                    "007_published_rules.sql",
                    "008_imported_rule_records.sql",
                    "009_rule_source_collection_and_approved_source_hosts.sql",
                ):
                    conn.execute((migrations / name).read_text(), prepare=False)
                repo = PolicyRepository(conn)
                store = repo.published_rule_store()
                assert store.import_corpus()["inserted_records"] == 3047
                assert store.import_corpus()["inserted_records"] == 0
                counts = conn.execute("""
                    SELECT collection, count(*) FROM imported_rule_records GROUP BY collection
                """).fetchall()
                assert dict(counts) == Counter(row["collection"] for row in rules_corpus_records())
                service = RulePublicationService(repo, TestAuthorityRetriever())
                first = service.activate(activation_request(), OWNER).published_revision
                assert first is not None
                assert not service.activate(activation_request(), OWNER).valid
                assert store.status()["current_published_rules"] == 1
                source_snapshot = rules_corpus_records()
                app, _ = create_app_and_mcp(lambda: PolicyService(repo))
                app.dependency_overrides[require_staff_principal] = lambda: OWNER
                with TestClient(app) as client:
                    page = client.get(
                        "/api/v1/studio/axiom-corpus", params={"query": SOURCE_ID},
                    )
                    assert page.status_code == 200
                    item = next(
                        row for row in page.json()["items"] if row["item_id"] == SOURCE_ID
                    )
                    assert item["local_status"] == "locally_activated"
                    reloaded = client.post("/api/v1/studio/axiom-corpus/load")
                    assert reloaded.status_code == 200
                    assert reloaded.json()["inserted_records"] == 0
                assert rules_corpus_records() == source_snapshot
                historical_at = datetime.now(UTC)
                second = service.activate(activation_request(
                    expected_previous_revision_id=first.local_revision_id,
                ), OWNER).published_revision
                assert second is not None and second.version == 2
                assert repo.list_published_rules(
                    "phl", date(2026, 11, 29), historical_at,
                )[0].local_revision_id == first.local_revision_id
                invalid = service.activate(activation_request(
                    expected_previous_revision_id=second.local_revision_id,
                    executable_expression=(
                        "(assert (< tanfCountableMonths tanfCountableMonths))"
                    ),
                ), OWNER)
                assert not invalid.valid
                assert store.status()["current_published_rules"] == 1
                current = repo.list_published_rules(
                    "pa", date(2026, 11, 29), datetime.now(UTC),
                )
                assert current[0].local_revision_id == second.local_revision_id
                # Tampering is detected before insertion, and the entire load is unchanged.
                key = conn.execute("""
                    SELECT source_revision, collection, item_id, source_record
                    FROM imported_rule_records ORDER BY collection, item_id LIMIT 1
                """).fetchone()
                changed = {**key[3], "citation": "different existing record"}
                conn.execute("""
                    UPDATE imported_rule_records SET source_record=%s,item_digest=%s
                    WHERE source_revision=%s AND collection=%s AND item_id=%s
                """, (Jsonb(changed), "sha256:" + "0" * 64, key[0], key[1], key[2]))
                with pytest.raises(RulePublicationConflict):
                    store.import_corpus()
                assert store.status()["stored_records"] == 3047
        finally:
            subprocess.run(
                [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True, capture_output=True,
            )
