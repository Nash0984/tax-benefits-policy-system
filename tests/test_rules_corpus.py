"""Checks for the pinned source rules corpus, which stays inactive, and its Owner-only API."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.read_and_change_rules.rules_corpus.source_rule_corpus import (
    get_rules_corpus_source_file,
    list_rules_corpus,
    rules_corpus_summary,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.staff_principal import StaffPrincipal, require_staff_principal


def test_pinned_corpus_integrity_and_separate_coverage_accounting():
    summary = rules_corpus_summary()

    assert summary["source"]["revision"] == "09dbfa5f05ddbaca0f592a195bbfb7e6e6534947"
    assert summary["import_completeness"]["registered_families"] == 56
    assert summary["import_completeness"]["registered_records"] == 581
    assert summary["import_completeness"]["alternate_rule_records"] == 1_061
    assert summary["import_completeness"]["legacy_rule_rows"] == 219
    assert summary["import_completeness"]["parameter_yaml_value_rows"] == 314
    assert summary["import_completeness"]["parameter_index_claimed_rows"] == 238

    coverage = summary["working_eligibility_coverage"]
    assert coverage["locally_approved_rules"] == 0
    assert coverage["locally_published_rules"] == 0
    assert coverage["corpus_rules_executed_by_this_application"] == 0
    assert summary["all_imported_policy_rule_and_parameter_records_pending"] is True
    assert summary["source_files_and_program_catalog_are_nonoperative"] is True

    gaps = summary["source_runtime_gaps"]
    assert gaps["registered_records_without_explicit_effective_date"] == 168
    assert gaps["registered_records_without_structured_source_evidence"] == 580
    assert gaps["registered_records_with_empty_expression"] == 1
    assert len(gaps["repeated_id_groups_with_different_payloads"]) == 6


def test_all_source_collections_preserve_rows_and_repeated_provenance():
    expected_totals = {
        "registered": 581,
        "alternate_rules": 1_069,
        "legacy_axioms": 277,
        "formal_adapter": 219,
        "parameters": 347,
        "program_catalog": 233,
        "parameter_files": 16,
        "source_files": 305,
    }

    for collection, expected_total in expected_totals.items():
        page = list_rules_corpus(collection, limit=100)
        assert page["collection"] == collection
        assert page["total"] == expected_total
        assert len(page["items"]) == min(expected_total, 100)
        assert len({item["item_id"] for item in page["items"]}) == len(page["items"])
        if collection in {
            "registered",
            "alternate_rules",
            "legacy_axioms",
            "formal_adapter",
            "parameters",
        }:
            assert all(
                item["local_status"] == "pending_owner_review"
                for item in page["items"]
            )
        elif collection in {"source_files", "parameter_files"}:
            assert all(
                item["local_status"] == "source_evidence_only_not_published"
                for item in page["items"]
            )
        else:
            assert all(
                item["local_status"] == "source_metadata_only_not_published"
                for item in page["items"]
            )

    registered = list_rules_corpus("registered", query="fr_pa_tanf_lifetime_limit")
    assert registered["total"] == 3
    assert {item["source_classification"] for item in registered["items"]} == {
        "pending_divergent_identity_group"
    }
    registered_ids = {item["item_id"] for item in registered["items"]}
    assert all(
        registered_ids <= {related["item_id"] for related in item["related_items"]}
        for item in registered["items"]
    )

    formal = list_rules_corpus("formal_adapter", query="fr_fed_snap_gross_income")
    assert formal["total"] == 1
    assert formal["items"][0]["period"] == {
        "effectiveDate": None,
        "expirationDate": None,
    }

    upstream_claim = list_rules_corpus(
        "parameters", query="aca_aptc.medicaid_fpl_floor_pct"
    )
    assert upstream_claim["total"] == 1
    assert upstream_claim["items"][0]["source_claimed_status"] == "approved"
    assert upstream_claim["items"][0]["local_status"] == "pending_owner_review"


def test_source_file_lookup_returns_exact_pinned_content_without_path_resolution():
    source = get_rules_corpus_source_file(
        "source/api/db/authority/sources/seedZ3FormalRules.ts"
    )
    assert source is not None
    assert "export const FEDERAL_AXIOMS" in source["content"]
    assert source["sha256"].startswith("sha256:")
    assert get_rules_corpus_source_file("../../etc/passwd") is None


def test_corpus_inventory_requires_owner_and_returns_uncached_read_only_data():
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    inventory_path = "/api/v1/studio/axiom-corpus"

    with TestClient(app) as client:
        assert client.get(inventory_path).status_code in (401, 503)

        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "reader", "reviewer", "owner-org"
        )
        with patch.dict("os.environ", {"PLATFORM_OWNER_ORGANIZATION_ID": "owner-org"}):
            assert client.get(inventory_path).status_code == 403

            app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
                "owner", "owner", "owner-org", aal_level="AAL3",
            )
            response = client.get(inventory_path, params={"collection": "registered"})
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store, private"
            assert response.json()["total"] == 581

            assert client.get(inventory_path, params={"collection": "unknown"}).status_code == 422
            assert client.get(inventory_path, params={"limit": 101}).status_code == 422
            assert client.post(inventory_path).status_code == 405

            source_file_response = client.get(
                "/api/v1/studio/axiom-corpus/source-file",
                params={
                    "source_path": (
                        "source/api/db/authority/sources/seedZ3FormalRules.ts"
                    )
                },
            )
            assert source_file_response.status_code == 200
            assert source_file_response.json()["sha256"].startswith("sha256:")
            assert "export const FEDERAL_AXIOMS" in source_file_response.json()["content"]
            assert (
                client.get(
                    "/api/v1/studio/axiom-corpus/source-file",
                    params={"source_path": "../../etc/passwd"},
                ).status_code
                == 404
            )

    assert service._repo.audit_log == []
