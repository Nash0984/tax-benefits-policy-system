"""Behavioral checks for the read-only imported policy source comparison."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.read_and_change_rules.policy_sources.github_source_repository import (
    GitHubRepositoryReader,
)
from policy_system.read_and_change_rules.policy_sources.imported_rule_comparison import (
    RepositoryAccessError,
    compare_imports,
    comparison_scope,
    imported_rules,
    source_period,
)
from policy_system.read_and_change_rules.policy_sources.source_evidence import SourceEvidenceError
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.staff_principal import StaffPrincipal, require_staff_principal


class ImportedRuleFixture(BaseModel):
    """The shape of GitHub main's DocumentVerificationRuleRecord, which the documents part ports.

    The values are one real packaged row from GitHub main migration 009 (SNAP
    recertification income change, 7 CFR 273.2(f)(8)(i)(A)).
    """

    rule_id: str
    rule_key: str
    program: str
    jurisdiction_code: str
    verification_purpose: str
    case_stage: str
    effective_from: date
    effective_to: date | None = None
    rule_definition: dict[str, object]
    citation: str
    source_quote: str
    source_url: str
    checked_date: date
    quote_sha256: str


_FIXTURE_QUOTE = (
    "At recertification the State agency shall verify a change in income if the source "
    "has changed or the amount has changed by more than $50."
)
FIXTURE_RULE = ImportedRuleFixture(
    rule_id="90000000-0000-4000-8000-000000000001",
    rule_key="snap-recertification-income-change",
    program="SNAP",
    jurisdiction_code="us",
    verification_purpose="gross_nonexempt_income",
    case_stage="recertification",
    effective_from=date(2016, 12, 22),
    rule_definition={
        "project_reference": {
            "repository": "Nash0984/qc_platform",
            "revision": "ac9b975e07e9293f039276e93d41f3503158d44d",
            "path": "settings/rules/snap-procedure.json",
            "rule_id": "snap.verif.income_change_threshold_cents",
        },
        "policy_parameters": {"income_change_threshold_cents": 5000},
        "source_scope": (
            "Federal recertification rule, not an unconditional request for new income "
            "documents. State options and the individual case remain for review."
        ),
    },
    citation="7 CFR 273.2(f)(8)(i)(A)",
    source_quote=_FIXTURE_QUOTE,
    source_url="https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(8)(i)(A)",
    checked_date=date(2026, 10, 12),
    quote_sha256=hashlib.sha256(_FIXTURE_QUOTE.encode("utf-8")).hexdigest(),
)


def first_imported_rule():
    """The first packaged import, or the fixture row until the documents part installs them."""
    packaged = imported_rules()
    return (packaged[0] if packaged else FIXTURE_RULE).model_copy(deep=True)


class Reader:
    def __init__(self, pinned: list[dict], target: list[dict] | None = None):
        self.pinned = pinned
        self.target = target if target is not None else copy.deepcopy(pinned)
        self.calls: list[tuple] = []

    def resolve_revision(self, repository):
        self.calls.append(("resolve", repository))
        return "b" * 40

    def revision_relationship(self, repository, pinned, target):
        return "ahead"

    def read_rules(self, repository, revision, path):
        self.calls.append((repository, revision, path))
        return self.target if revision == "b" * 40 else self.pinned

    def read_sources(self, repository, revision):
        return {"settings/rules/rules.json": json.dumps({"rules": self.target})}


class Authority:
    def __init__(self, text: str | None):
        self.text = text
        self.calls: list[str] = []

    def retrieve_text(self, url):
        self.calls.append(url)
        if self.text is None:
            raise SourceEvidenceError("SOURCE_FETCH_FAILED", "Source unavailable.")
        return self.text


@pytest.fixture
def pair():
    imported = first_imported_rule()
    ref = imported.rule_definition["project_reference"]
    assert isinstance(ref, dict)
    source = {
        "id": ref["rule_id"], "program": imported.program,
        "jurisdiction": imported.jurisdiction_code.upper(), "kind": "parameter",
        "unit": "cents", "value": 5000, "status": "active",
        "effective": {"from": imported.effective_from.isoformat()},
        "notes": "Do not reverify unchanged-source income changed by $50 or less unless "
        "incomplete, inaccurate, inconsistent or outdated.",
        "source": {
            "snippet": imported.source_quote, "snippetHash": imported.quote_sha256,
            "verifiedAt": imported.checked_date.isoformat(),
            "verifiedBy": "Owner approval on record",
            "url": imported.source_url,
            "governing": [{
                "url": imported.source_url, "sha256": "sha256:" + "a" * 64,
                "reviewedBy": "Owner approval on record", "retrievedAt": "2026-10-12",
            }],
        },
    }
    return imported, source


def test_inclusive_end_dates_convert_once_including_leap_day():
    assert source_period({"effective": {"from": "2024-02-01", "to": "2024-02-29"}}) == (
        date(2024, 2, 1), date(2024, 3, 1),
    )
    assert source_period({"effective": {"from": "2025-10-01", "to": "2029-09-30"}}) == (
        date(2025, 10, 1), date(2029, 10, 1),
    )
    for effective in ({}, {"from": "2025-03-01", "to": "2025-02-28"}):
        with pytest.raises(ValueError):
            source_period({"effective": effective})


def test_unchanged_complete_record_never_fetches_authority_or_mutates_import(pair):
    imported, original = pair
    before = imported.model_dump_json()
    reader = Reader([original])
    authority = Authority(None)
    report = compare_imports([imported], reader, authority)
    finding = report["findings"][0]
    assert finding["status"] == "UNCHANGED"
    assert finding["import_gaps"] == []
    assert finding["candidates"][0]["approval_status"] == "RECORDED_REVIEW_UNCHANGED"
    assert not finding["candidates"][0]["changes"]
    assert not authority.calls
    assert before == imported.model_dump_json()


def test_amended_quotation_is_detected_even_with_same_title_id_and_amount(pair):
    imported, original = pair
    candidate = copy.deepcopy(original)
    quote = "At recertification verify every change in income."
    candidate["source"].update(
        snippet=quote, snippetHash=hashlib.sha256(quote.encode()).hexdigest(),
    )
    authority = Authority(quote)
    result = compare_imports([imported], Reader([original], [candidate]), authority)
    finding = result["findings"][0]
    assert finding["status"] == "CHANGES_DETECTED"
    latest = finding["candidates"][0]
    assert any(change["field"] == "source.snippet" for change in latest["changes"])
    assert latest["approval_status"] == "UNAPPROVED_CANDIDATE"
    assert latest["authority_check"]["checks"][0]["status"] == "EXCERPT_PRESENT"
    assert authority.calls


@pytest.mark.parametrize("field,value", [
    ("unit", "dollars"), ("value", 51), ("notes", "Reverify unchanged income."),
    ("expr", {"op": "gt", "args": [{"fact": "income"}, 5000]}),
    ("effective", {"from": "2025-10-01", "to": "2029-09-30"}),
])
def test_units_values_conditions_and_periods_are_compared(pair, field, value):
    imported, original = pair
    candidate = copy.deepcopy(original)
    candidate[field] = value
    finding = compare_imports(
        [imported], Reader([original], [candidate]), Authority(None),
    )["findings"][0]
    assert finding["status"] == "CHANGES_DETECTED"
    assert any(c["field"].startswith(field) for c in finding["candidates"][0]["changes"])
    assert finding["candidates"][0]["approval_status"] == "UNAPPROVED_CANDIDATE"
    assert finding["candidates"][0]["authority_check"]["checks"][0]["status"] == "UNAVAILABLE"


def test_new_recorded_review_is_not_claimed_to_be_proven_owner_approval(pair):
    imported, original = pair
    candidate = copy.deepcopy(original)
    candidate["value"] = 6000
    candidate["source"]["verifiedBy"] = "Later approval recorded"
    result = compare_imports([imported], Reader([original], [candidate]), Authority(None))
    assert result["findings"][0]["candidates"][0]["approval_status"] == (
        "RECORDED_REVIEW_CHANGED_REQUIRES_CONFIRMATION"
    )


def test_existing_separate_period_is_not_a_new_change_and_new_period_is_not_overwrite(pair):
    imported, original = pair
    historical = copy.deepcopy(original)
    historical["effective"] = {"from": "2010-01-01", "to": "2016-12-21"}
    reader = Reader([historical, original])
    finding = compare_imports([imported], reader, Authority(None))["findings"][0]
    assert finding["status"] == "UNCHANGED"
    assert all(not candidate["changes"] for candidate in finding["candidates"])
    future = copy.deepcopy(original)
    future["effective"] = {"from": "2030-01-01"}
    reader.target.append(future)
    finding = compare_imports([imported], reader, Authority(None))["findings"][0]
    assert finding["status"] == "CHANGES_DETECTED"
    assert finding["candidates"][-1]["period_relationship"] == "SEPARATE_OR_AMENDED_PERIOD"
    assert imported.effective_from == date(2016, 12, 22)


def test_unavailable_access_retains_pinned_evidence_and_is_not_unchanged(pair):
    imported, original = pair
    reader = Reader([original])
    with patch.object(
        reader, "resolve_revision", side_effect=RepositoryAccessError("Access denied."),
    ):
        finding = compare_imports([imported], reader)["findings"][0]
    assert finding["status"] == "UNAVAILABLE"
    assert finding["pinned_record"] == original
    assert "Access denied." in finding["import_gaps"]


def test_unavailable_pinned_file_and_missing_or_ambiguous_periods_are_explicit(pair):
    imported, original = pair
    for source in ([], [original, original]):
        finding = compare_imports([imported], Reader(source))["findings"][0]
        assert finding["status"] == "SOURCE_GAP"
        assert finding["import_gaps"]
    reader = Reader([original])
    with patch.object(reader, "read_rules", side_effect=RepositoryAccessError("File unavailable.")):
        assert compare_imports([imported], reader)["findings"][0]["status"] == "UNAVAILABLE"


def test_deleted_record_and_renamed_identifier_are_not_legal_repeal(pair):
    imported, original = pair
    for target in ([], [{**original, "id": "different-id"}]):
        finding = compare_imports([imported], Reader([original], target))["findings"][0]
        assert finding["status"] == "SOURCE_GAP"
        assert "not proof" in finding["import_gaps"][-1]


def test_rewound_or_divergent_branch_is_not_a_later_approved_version(pair):
    imported, source = pair
    reader = Reader([source])
    for relationship in ("behind", "diverged"):
        with patch.object(reader, "revision_relationship", return_value=relationship):
            finding = compare_imports([imported], reader)["findings"][0]
        assert finding["status"] == "SOURCE_GAP"
        assert "not a later descendant" in finding["import_gaps"][-1]


def test_unfamiliar_condition_fields_are_not_silently_ignored(pair):
    imported, original = pair
    candidate = copy.deepcopy(original)
    candidate["new_condition"] = {"only_after_interview": True}
    finding = compare_imports(
        [imported], Reader([original], [candidate]), Authority(None),
    )["findings"][0]
    assert finding["status"] == "CHANGES_DETECTED"
    assert finding["candidates"][0]["changes"][0]["field"] == "new_condition"


def test_bad_hash_import_quote_date_or_amount_reported_without_hiding_later_changes(pair):
    imported, original = pair
    candidate = copy.deepcopy(original)
    original["source"]["snippetHash"] = "broken"
    original["source"]["verifiedAt"] = "2026-01-01"
    original["value"] = 99
    original["source"]["snippet"] = "Different baseline quotation."
    report = compare_imports([imported], Reader([original], [candidate]), Authority(None))
    assert len(report["findings"][0]["import_gaps"]) == 4
    assert report["findings"][0]["status"] == "CHANGES_DETECTED"


def test_packaged_import_inventory_includes_all_historical_windows():
    records = imported_rules()
    if not records:
        pytest.skip("The packaged document verification rules arrive with the documents part.")
    assert any(rule.effective_to and rule.effective_to < date.today() for rule in records)
    report = comparison_scope(records)
    assert len(report["imports"]) == len(records)
    assert report["findings"] == []
    assert report["repositories"] == []


def test_repository_reader_rejects_unsafe_references_and_missing_auth_without_network():
    reader = GitHubRepositoryReader()
    with patch("policy_system.read_and_change_rules.policy_sources.github_source_repository.build_opener") as network:
        for repository, revision, path in (
            ("https://bad.test/x", "a" * 40, "settings/rules/rules.json"),
            ("owner/repo", "main", "settings/rules/rules.json"),
            ("owner/repo", "a" * 40, "settings/rules/../../secret.json"),
        ):
            with pytest.raises(RepositoryAccessError):
                reader.read_rules(repository, revision, path)
        with patch.dict("os.environ", {"POLICY_SOURCE_GITHUB_TOKEN": ""}):
            with pytest.raises(RepositoryAccessError, match="not configured"):
                reader.resolve_revision("owner/repo")
        network.assert_not_called()


def test_owner_gate_no_network_scope_no_store_and_no_policy_writes(pair):
    imported, source = pair
    svc = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: svc)
    path = "/api/v1/studio/imported-sources"
    with TestClient(app) as client, patch(
        "policy_system.read_and_change_rules.policy_sources.imported_source_routes.imported_rules", return_value=[imported],
    ), patch(
        "policy_system.read_and_change_rules.policy_sources.imported_source_routes.GitHubRepositoryReader",
        return_value=Reader([source]),
    ) as reader:
        assert client.get(path).status_code in (401, 503)
        assert client.post(path).status_code in (401, 503)
        reader.assert_not_called()
        with patch.dict("os.environ", {"PLATFORM_OWNER_ORGANIZATION_ID": "owner-org"}):
            for principal in (
                StaffPrincipal("reader", "reviewer", "owner-org"),
                StaffPrincipal("other", "owner", "other-org"),
            ):
                app.dependency_overrides[require_staff_principal] = lambda p=principal: p
                assert client.get(path).status_code == 403
                assert client.post(path).status_code == 403
            app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
                "owner", "owner", "owner-org", aal_level="AAL3",
            )
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store, private"
            assert response.json()["findings"] == []
            reader.assert_not_called()
            response = client.post(path)
            assert response.status_code == 200
            assert response.json()["counts"] == {"UNCHANGED": 1}
            assert not svc._repo.audit_log
            assert client.get("/studio/imported-sources").status_code == 200
            assert json.loads(json.dumps(response.json()))["findings"][0]["pinned_record"] == source
            for repositories in (
                ["https://evil.test/repo"], ["../.."], ["owner/repo/extra"],
                ["owner/repo"] * 11,
            ):
                assert client.post(
                    path, json={"replacement_repositories": repositories},
                ).status_code == 422
            with patch("policy_system.read_and_change_rules.policy_sources.imported_source_routes.compare_imports") as compare:
                compare.return_value = {"counts": {}, "findings": []}
                response = client.post(path, json={
                    "replacement_repositories": ["owner/axioms", "owner/axioms"],
                })
                assert response.status_code == 200
                assert compare.call_args.kwargs["replacement_repositories"] == ["owner/axioms"]
