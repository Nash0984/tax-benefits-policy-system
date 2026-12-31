"""Moved-source discovery must preserve evidence, ambiguity and historical pins."""

from __future__ import annotations

import copy
import json
from unittest.mock import patch

import pytest
from test_imported_policy_sources import Authority, Reader
from test_imported_policy_sources import pair as source_pair  # noqa: F401

from policy_system.read_and_change_rules.policy_sources.github_source_repository import (
    GitHubRepositoryReader,
)
from policy_system.read_and_change_rules.policy_sources.imported_rule_comparison import (
    RepositoryAccessError,
    compare_imports,
)


@pytest.fixture
def pair(request):
    return request.getfixturevalue("source_pair")


class FileReader(Reader):
    def __init__(self, original, files):
        super().__init__([original])
        self.files = files

    def read_sources(self, repository, revision):
        self.calls.append(("inventory", repository, revision))
        result = {}
        for path, value in self.files.items():
            if isinstance(value, Exception):
                raise value
            result[path] = value if isinstance(value, str) else json.dumps({"rules": value})
        return result

    def read_rules(self, repository, revision, path):
        if revision != "b" * 40:
            return self.pinned
        self.calls.append((repository, revision, path))
        value = self.files.get(path, RepositoryAccessError("File unavailable."))
        if isinstance(value, Exception):
            raise value
        return value


def discover(imported, original, files):
    return compare_imports(
        [imported], FileReader(original, files), Authority(None),
    )["findings"][0]


def test_moved_file_and_renamed_record_are_proposals_without_mutating_pins(pair):
    imported, original = pair
    before = imported.model_dump_json()
    candidate = {**copy.deepcopy(original), "id": "renamed"}
    finding = discover(imported, original, {"settings/rules/new.json": [candidate]})
    assert finding["status"] == "SOURCE_GAP"
    assert finding["replacement_search"]["status"] == "COMPLETE"
    assert finding["replacement_search"]["files_examined"] == 1
    assert "files" not in finding["replacement_search"]
    assert finding["replacement_search"]["file_types_examined"] == {"json": 1}
    assert finding["pinned_record"] == original
    replacement, = finding["replacement_candidates"]
    assert replacement["record"] == candidate
    assert set(replacement["evidence"].values()) == {"MATCH"}
    assert replacement["approval_status"] == "OWNER_CONFIRMATION_REQUIRED"
    assert replacement["export_eligible"] is True
    assert replacement["proposed_reference"]["revision"] == "b" * 40
    assert replacement["proposed_reference"]["path"] == "settings/rules/new.json"
    assert finding["original_reference"] == imported.rule_definition["project_reference"]
    assert imported.model_dump_json() == before


def test_misleading_identifier_never_counts_as_replacement_evidence(pair):
    imported, original = pair
    unrelated = copy.deepcopy(original)
    unrelated["source"]["snippet"] = "Entirely unrelated quotation."
    unrelated["value"] = 999
    unrelated["notes"] = "Unrelated conditions."
    moved = {**copy.deepcopy(original), "id": "real-move"}
    old_path = imported.rule_definition["project_reference"]["path"]
    finding = discover(imported, original, {
        old_path: [unrelated], "settings/rules/moved.json": [moved],
    })
    assert finding["status"] == "SOURCE_GAP"
    assert [c["record"]["id"] for c in finding["replacement_candidates"]] == ["real-move"]


def test_duplicate_quotations_and_different_periods_remain_ambiguous(pair):
    imported, original = pair
    duplicate = {**copy.deepcopy(original), "id": "duplicate"}
    later = copy.deepcopy(duplicate)
    later["effective"] = {"from": "2030-01-01", "to": "2030-12-31"}
    finding = discover(imported, original, {
        "settings/rules/first.json": [duplicate, duplicate],
        "settings/rules/later.json": [later],
    })
    assert finding["replacement_ambiguity"] is True
    assert len(finding["replacement_candidates"]) == 3
    assert not finding["replacement_candidates"][0]["export_eligible"]
    assert not finding["replacement_candidates"][1]["export_eligible"]
    assert finding["replacement_candidates"][2]["export_eligible"]
    assert finding["replacement_candidates"][-1]["evidence"]["effective_period"] == "CONFLICT"
    assert finding["pinned_record"]["effective"] == original["effective"]
    assert finding["status"] == "SOURCE_GAP"


def test_same_content_can_find_amended_quote_but_flags_the_whole_quote(pair):
    imported, original = pair
    candidate = {**copy.deepcopy(original), "id": "renamed"}
    candidate["source"]["snippet"] = "A different full quotation."
    finding = discover(imported, original, {"settings/rules/new.json": [candidate]})
    replacement, = finding["replacement_candidates"]
    assert replacement["evidence"]["complete_excerpt"] == "CONFLICT"
    assert replacement["record"]["source"]["snippet"] == "A different full quotation."
    assert replacement["export_eligible"] is False  # Stored hash no longer agrees.


def test_nested_boolean_is_not_equivalent_to_numeric_condition(pair):
    imported, original = pair
    original["conditions"] = {"values": [1]}
    candidate = {**copy.deepcopy(original), "id": "renamed"}
    candidate["conditions"] = {"values": [True]}
    finding = discover(imported, original, {"settings/rules/new.json": [candidate]})
    assert finding["replacement_candidates"][0]["evidence"][
        "conditions_values_and_limitations"
    ] == "CONFLICT"
    assert any(
        c["field"] == "conditions.values[0]"
        for c in finding["replacement_candidates"][0]["changes"]
    )


@pytest.mark.parametrize("field,value,group", [
    ("unit", "dollars", "unit"),
    ("notes", "Changed conditions.", "conditions_values_and_limitations"),
    ("value", 0, "conditions_values_and_limitations"),
    ("new_condition", {"only_after_interview": True}, "conditions_values_and_limitations"),
    ("effective", {"from": "invalid"}, "effective_period"),
])
def test_full_quote_does_not_hide_conflicting_content(pair, field, value, group):
    imported, original = pair
    candidate = {**copy.deepcopy(original), "id": "renamed", field: value}
    finding = discover(imported, original, {"settings/rules/new.json": [candidate]})
    replacement, = finding["replacement_candidates"]
    assert replacement["evidence"][group] == "CONFLICT"
    assert any(change["field"].startswith(field) for change in replacement["changes"])
    assert replacement["record"]["source"]["snippet"] == imported.source_quote
    assert replacement["authority_check"]["checks"][0]["status"] == "UNAVAILABLE"
    if field == "effective":
        assert replacement["export_eligible"] is False


def test_review_dates_and_quotation_hash_remain_visible(pair):
    imported, original = pair
    candidate = {**copy.deepcopy(original), "id": "renamed"}
    candidate["source"]["verifiedAt"] = "2030-01-01"
    candidate["source"]["snippetHash"] = "broken"
    finding = discover(imported, original, {"settings/rules/new.json": [candidate]})
    replacement, = finding["replacement_candidates"]
    assert replacement["evidence"]["review_dates"] == "CONFLICT"
    assert replacement["evidence"]["quotation_hash"] == "CONFLICT"
    assert replacement["export_eligible"] is False


def test_partial_quotation_is_not_matched_by_substring_or_identifier(pair):
    imported, original = pair
    partial = copy.deepcopy(original)
    partial["source"]["snippet"] = original["source"]["snippet"][:20]
    partial["notes"] = "Changed condition so the complete policy content also differs."
    finding = discover(imported, original, {"settings/rules/new.json": [partial]})
    assert finding["replacement_candidates"] == []


def test_unreadable_json_without_quotation_is_not_a_lead_and_search_is_incomplete(pair):
    imported, original = pair
    finding = discover(imported, original, {
        "settings/rules/missing.json": "{not complete JSON",
        "settings/rules/new.json": [{**original, "id": "renamed"}],
    })
    assert finding["replacement_search"]["status"] == "INCOMPLETE"
    assert finding["replacement_search"]["gaps"][0]["path"] == "settings/rules/missing.json"
    replacement, = finding["replacement_candidates"]
    assert replacement["candidate_kind"] == "STRUCTURED_RECORD_COMPARISON"
    assert replacement["path"] == "settings/rules/new.json"
    assert finding["status"] == "SOURCE_GAP"


def test_each_file_keeps_its_own_quotation_evidence_when_repository_is_reused(pair):
    imported, original = pair
    # The last parsed document contains the quotation, but unrelated earlier files do not.
    files = {
        "settings/rules/a-unrelated.json": json.dumps({"text": "Entirely unrelated."}),
        "settings/rules/b-unreadable.json": "{not complete JSON",
        "settings/rules/c-evidence.json": json.dumps({"text": original["source"]["snippet"]}),
    }
    reader = FileReader(original, files)
    second = imported.model_copy(deep=True, update={"rule_key": imported.rule_key + "_second"})
    findings = compare_imports([imported, second], reader, Authority(None))["findings"]
    assert len(findings) == 2
    assert len([call for call in reader.calls if call[0] == "inventory"]) == 1
    for finding in findings:
        lead, = finding["replacement_candidates"]
        assert lead["path"] == "settings/rules/c-evidence.json"
        assert lead["candidate_kind"] == "EVIDENCE_FILE_LEAD"
        assert lead["record"]["file_text"] == files[lead["path"]]
        assert lead["export_eligible"] is True
        assert finding["replacement_search"]["files_examined"] == 3
        assert finding["replacement_search"]["status"] == "INCOMPLETE"


def test_unavailable_inventory_retains_gap_and_baseline(pair):
    imported, original = pair
    reader = FileReader(original, {})
    with patch.object(reader, "read_sources", side_effect=RepositoryAccessError("Unavailable.")):
        finding = compare_imports([imported], reader)["findings"][0]
    assert finding["pinned_record"] == original
    assert finding["replacement_search"]["status"] == "INCOMPLETE"
    assert finding["replacement_search"]["gaps"][0]["detail"] == "Unavailable."


@pytest.mark.parametrize("path,wrapper", [
    ("database/rules.sql", lambda q: "INSERT INTO evidence (quote) VALUES ('" + q + "');"),
    ("moved/pa.rules.ts", lambda q: "export const AXIOMS = [{description: `" + q + "`}];"),
    ("moved/rules.smt2", lambda q: "; " + q + "\n(assert (> income 0))"),
    ("outside/rules.json", lambda q: json.dumps([{"hasText": q, "effectiveDate": "FY2026"}])),
])
def test_sql_axiom_and_other_json_shapes_are_complete_file_leads(pair, path, wrapper):
    imported, original = pair
    text = wrapper(original["source"]["snippet"])
    finding = discover(imported, original, {path: text})
    lead, = finding["replacement_candidates"]
    assert lead["candidate_kind"] == "EVIDENCE_FILE_LEAD"
    assert lead["record"]["file_text"] == text
    assert lead["evidence"]["effective_period"] == "UNRESOLVED"
    assert lead["evidence"]["conditions_values_and_limitations"] == "UNRESOLVED"
    assert lead["proposed_reference"]["reference_kind"] == "EVIDENCE_FILE_ONLY"
    assert "rule_id" not in lead["proposed_reference"]
    assert lead["export_eligible"] is True
    assert finding["status"] == "SOURCE_GAP"


def test_sql_quotation_escaping_is_matched_without_executing_statements(pair):
    imported, original = pair
    original["source"]["snippet"] = "The household's full source quotation."
    finding = discover(imported, original, {
        "seeds/evidence.sql": (
            "DROP DATABASE anything; SELECT 'The household''s full source quotation.'"
        ),
    })
    lead, = finding["replacement_candidates"]
    assert lead["candidate_kind"] == "EVIDENCE_FILE_LEAD"
    assert "DROP DATABASE" in lead["record"]["file_text"]


def test_additional_repository_is_pinned_and_cannot_overwrite_original_reference(pair):
    imported, original = pair
    reader = FileReader(original, {})
    with patch.object(reader, "read_sources", side_effect=lambda repo, revision: (
        {"elsewhere/rules.json": json.dumps([dict(original, id="renamed")])}
        if repo == "owner/axioms" else {}
    )):
        report = compare_imports(
            [imported], reader, Authority(None), replacement_repositories=["owner/axioms"],
        )
    finding = report["findings"][0]
    candidate, = finding["replacement_candidates"]
    assert candidate["repository"] == "owner/axioms"
    assert candidate["proposed_reference"]["repository"] == "owner/axioms"
    assert candidate["proposed_reference"]["revision"] == "b" * 40
    assert finding["original_reference"]["repository"] != "owner/axioms"
    assert finding["pinned_record"] == original
    assert report["replacement_repositories"] == ["owner/axioms"]
    assert "files" not in finding["replacement_search"]


def test_unavailable_archive_never_presents_a_partial_corpus_as_complete(pair):
    imported, original = pair
    finding = discover(imported, original, {
        "database/denied.sql": RepositoryAccessError("Archive unavailable."),
    })
    assert finding["replacement_search"]["status"] == "INCOMPLETE"
    assert finding["replacement_candidates"] == []


def test_source_archive_search_rejects_unpinned_revisions_before_network():
    reader = GitHubRepositoryReader()
    with patch("policy_system.read_and_change_rules.policy_sources.github_source_repository.build_opener") as network:
        with pytest.raises(RepositoryAccessError):
            reader.read_sources("owner/repo", "main")
        network.assert_not_called()
