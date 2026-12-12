"""Navigation, task cards, source hosts and the glossary come from stored rows.

GitHub main's page tests for these rows (stored sections served as pages) belong to the page
port; this file checks that both repositories read the rows from migrations 012 and 013.
"""

from __future__ import annotations

from policy_system.persistence.repository_document_rules import (
    document_rule_migration_paths,
    parse_document_rule_seed,
)
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository


def test_reference_rows_are_read_in_their_stored_order() -> None:
    data = SeedSqlMemoryRepository().read_app_reference_data()
    assert [section["path"] for section in data.goal_sections] == [
        "/benefits", "/documents-and-income", "/understand-policy", "/case-review",
        "/partner-certifications", "/maintain-policy",
    ]
    assert data.goal_sections[0]["related"] == ["/documents-and-income", "/understand-policy"]
    assert [page["path"] for page in data.staff_pages] == sorted(
        page["path"] for page in data.staff_pages
    )
    assert data.capability_cards[0]["href"] == "/screener"
    assert data.capability_cards[0]["shared_into"] == ["Check documents and income"]
    assert data.workspace_nav[0] == {"path": "/", "label": "Home"}
    assert data.partner_jurisdictions == frozenset(
        {"pa", "phl", "ny", "nyc", "ca", "va", "dc", "nm", "tx", "me"}
    )


def test_a_stored_row_changes_what_the_repository_returns() -> None:
    repo = SeedSqlMemoryRepository()
    repo.ref_goal_sections.append((99, {
        "path": "/new-area", "title": "A stored section", "nav": "Stored section",
        "description": "Added through a stored row.", "related": ["/benefits"],
    }))
    repo.ref_goal_sections[:] = [
        row for row in repo.ref_goal_sections if row[1]["path"] != "/benefits"
    ]
    paths = [section["path"] for section in repo.read_app_reference_data().goal_sections]
    assert paths[-1] == "/new-area"
    assert "/benefits" not in paths


def test_source_hosts_rule_additions_and_glossary_are_stored_data() -> None:
    repo = SeedSqlMemoryRepository()
    hosts = repo.list_approved_source_hosts()
    assert {"www.ecfr.gov", "www.irs.gov"} <= hosts
    assert all(host == host.lower() for host in hosts)
    additions = repo.list_verification_rule_approved_additions()
    rule_ids = {rule.rule_id for rule, _, _ in repo.document_verification_rules}
    assert additions and set(additions) <= rule_ids
    glossary = repo.read_glossary_bundle()
    assert glossary["projection_sha256"]
    assert "projection_sha256" not in glossary["metadata"]
    entry_ids = {entry["entry_id"] for entry in glossary["entries"]}
    assert {binding["entry_id"] for binding in glossary["bindings"]} <= entry_ids
    codes = {item["jurisdiction_code"] for item in glossary["jurisdictions"]}
    assert {entry["jurisdiction_code"] for entry in glossary["entries"]} <= codes


def test_reference_migrations_hold_only_policy_and_navigation_data() -> None:
    names = [path.name for path in document_rule_migration_paths()]
    assert names == [
        "010_document_verification_rules.sql",
        "011_recovered_document_verification_rules.sql",
        "012_app_reference_data.sql",
        "013_reference_data_files.sql",
    ]
    seed = parse_document_rule_seed([path.read_text() for path in document_rule_migration_paths()])
    assert len(seed.rules) == 55
    assert len({rule.rule_id for rule, _, _ in seed.rules}) == 55
    text = "\n".join(path.read_text() for path in document_rule_migration_paths()).lower()
    assert "tenant" not in text
