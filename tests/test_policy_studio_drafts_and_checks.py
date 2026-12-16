"""Policy Studio drafts and checks: every candidate value must match its exact source quote.

Ported from the Policy Studio and claim-check parts of GitHub main's
test_neuro_symbolic_reasoning.py. Publishing stays with Navigator 4.4.0's own route.
"""

from __future__ import annotations

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.interfaces.chat_llm_clients import verify_answer_entailment
from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.repository import ChapterRevisionDraft, ParameterRecord
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.policy_sources.policy_authoring import (
    ParameterRevisionDraft,
    PolicyAuthoringService,
    RuleDraftModelOutput,
    StudioDraftRequest,
)
from policy_system.policy_sources.source_evidence import SourceEvidenceError
from policy_system.security.staff_principal import StaffPrincipal, require_staff_principal
from policy_system.settings import PolicySystemSettings

ROOT_DIR = Path(__file__).resolve().parents[1]
SEED_SQL_PATH = ROOT_DIR / "migrations" / "002_seed_programs.sql"
AS_OF = date(2026, 11, 29)
RULE_SLUG = "pa-snap-bbce-200"


def rule_fixture() -> tuple[
    SeedSqlMemoryRepository,
    ChapterRevisionDraft,
    ParameterRecord,
    ParameterRevisionDraft,
]:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    chapter = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
    assert chapter is not None
    parameter = next(
        item
        for item in repo.list_chapter_parameters(chapter.chapter_id, AS_OF)
        if item.param_key == "snap_gross_limit_bps" and item.dimension == "default"
    )
    draft = ChapterRevisionDraft(**chapter.model_dump())
    candidate = ParameterRevisionDraft(
        jurisdiction_code=draft.jurisdiction_code,
        param_key=parameter.param_key,
        dimension=parameter.dimension,
        value_int=parameter.value_int,
        unit=parameter.unit,
        effective_from=draft.effective_from,
        effective_to=draft.effective_to,
        citation=draft.citation,
        source_quote=draft.verbatim_authority,
        source_url=draft.source_url,
    )
    return repo, draft, parameter, candidate


class FakeLLM:
    provider_name = "anthropic"
    model_name = "test-model"

    def __init__(self, response: str = "") -> None:
        self.response = response
        self.calls = 0
        self.scope_result: dict[str, Any] | None = None

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        self.calls += 1
        return self.response


class FakeSourceRetriever:
    def __init__(self, text: str) -> None:
        self.text = text
        self.error: SourceEvidenceError | None = None
        self.calls: list[str] = []

    def retrieve_text(self, url: str) -> str:
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        return self.text


class PolicyStudioDraftAndCheckTests(unittest.TestCase):
    def test_every_model_sentence_must_match_full_evidence_or_calculation(self) -> None:
        slug = "snap-income-rule"
        source = (
            "Most households must pass a gross income limit no more than 200% "
            "of the Federal Poverty Income Guidelines."
        )
        verified = verify_answer_entailment(
            answer_text=f"{source} [cite:{slug}]",
            authorized_cents=set(),
            authorized_pct_strs={"200%"},
            authorized_slugs={slug},
            evidence_by_slug={slug: [source]},
        )
        self.assertTrue(verified.passed)

        paraphrase = verify_answer_entailment(
            answer_text=f"Households have a 200% limit. [cite:{slug}]",
            authorized_cents=set(),
            authorized_pct_strs={"200%"},
            authorized_slugs={slug},
            evidence_by_slug={slug: [source]},
        )
        self.assertFalse(paraphrase.passed)
        self.assertTrue(paraphrase.unverified_claims)

        unsupported_authority = verify_answer_entailment(
            answer_text=f"{source} [cite:unapproved-source]",
            authorized_cents=set(),
            authorized_pct_strs={"200%"},
            authorized_slugs={slug},
            evidence_by_slug={slug: [source]},
        )
        self.assertFalse(unsupported_authority.passed)
        self.assertIn("unapproved-source", unsupported_authority.unverified_citations)

        calculation = verify_answer_entailment(
            answer_text=f"SNAP result: eligible. [cite:{slug}]",
            authorized_cents=set(),
            authorized_pct_strs=set(),
            authorized_slugs={slug},
            evidence_by_slug={slug: [source]},
            calculation_claims={"snap result: eligible.": {slug}},
        )
        self.assertTrue(calculation.passed)

    def test_candidate_scope_quote_unit_and_duplicate_checks(self) -> None:
        repo, draft, _, candidate = rule_fixture()
        service = PolicyService(
            repo,
            settings=PolicySystemSettings(),
            source_retriever=FakeSourceRetriever(draft.verbatim_authority),
        )
        baseline = service.policy_authoring.check_revision(draft, [candidate])
        self.assertTrue(baseline.is_consistent, baseline.violations)

        wrong_jurisdiction = candidate.model_copy(update={"jurisdiction_code": "ny"})
        wrong_date = candidate.model_copy(
            update={"effective_from": candidate.effective_from + timedelta(days=1)}
        )
        wrong_quote = candidate.model_copy(update={"source_quote": "A different source passage."})
        conflicting = service.policy_authoring.check_revision(draft, [candidate, candidate])
        jurisdiction_report = service.policy_authoring.check_revision(draft, [wrong_jurisdiction])
        date_report = service.policy_authoring.check_revision(draft, [wrong_date])
        quote_report = service.policy_authoring.check_revision(draft, [wrong_quote])

        self.assertFalse(conflicting.is_consistent)
        self.assertTrue(any("duplicate" in issue.lower() for issue in conflicting.violations))
        self.assertFalse(jurisdiction_report.is_consistent)
        self.assertTrue(
            any("jurisdiction" in issue.lower() for issue in jurisdiction_report.violations)
        )
        self.assertFalse(date_report.is_consistent)
        self.assertTrue(any("dates" in issue.lower() for issue in date_report.violations))
        self.assertFalse(quote_report.is_consistent)
        self.assertTrue(any("evidence" in issue.lower() for issue in quote_report.violations))

        with self.assertRaises(ValidationError):
            ParameterRevisionDraft.model_validate(
                {
                    **candidate.model_dump(),
                    "unit": "dollars",
                }
            )

        unsupported_shape = candidate.model_copy(
            update={"param_key": "unregistered_income_limit"}
        )
        unsupported_report = service.policy_authoring.check_revision(draft, [unsupported_shape])
        self.assertFalse(unsupported_report.is_consistent)
        self.assertTrue(
            any(
                "evaluator does not yet recognize" in issue
                for issue in unsupported_report.violations
            )
        )

    def test_draft_endpoint_returns_typed_proposal_without_publishing(self) -> None:
        repo, draft, _, candidate = rule_fixture()
        before = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert before is not None
        service = PolicyService(
            repo,
            settings=PolicySystemSettings(),
            source_retriever=FakeSourceRetriever(draft.verbatim_authority),
        )
        app, _ = create_app_and_mcp(lambda: service)
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner", role="owner", organization_id="org-test"
        )
        fake = FakeLLM(
            json.dumps(
                {
                    "title": "Reviewed SNAP gross limit",
                    "public_summary": "The source states a 200% limit.",
                    "practitioner_guide": "Apply the source rule after checking household facts.",
                    "parameter_candidates": [candidate.model_dump(mode="json")],
                }
            )
        )
        request = StudioDraftRequest(
            draft=draft,
            provider="anthropic",
            model="test-model",
            external_provider_consent=True,
        )
        with patch.object(PolicyAuthoringService, "_model_client", return_value=fake):
            refused = TestClient(app).post(
                "/api/v1/studio/draft",
                json=jsonable_encoder(request.model_copy(update={
                    "external_provider_consent": False,
                })),
            )
            response = TestClient(app).post(
                "/api/v1/studio/draft",
                json=jsonable_encoder(request),
            )

        self.assertEqual(refused.status_code, 400)
        self.assertIn("EXTERNAL_PROVIDER_CONSENT_REQUIRED", refused.text)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["draft"]["title"], "Reviewed SNAP gross limit")
        self.assertEqual(result["provider"], "anthropic")
        self.assertEqual(result["model"], "test-model")
        self.assertEqual(len(result["parameter_candidates"]), 1)
        after = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert after is not None
        self.assertEqual(after.chapter_id, before.chapter_id)

    def test_check_does_not_publish_and_reports_source_failures(self) -> None:
        repo, draft, _, candidate = rule_fixture()
        before = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert before is not None
        source_retriever = FakeSourceRetriever(draft.verbatim_authority)
        service = PolicyService(
            repo,
            settings=PolicySystemSettings(),
            source_retriever=source_retriever,
        )
        app, _ = create_app_and_mcp(lambda: service)
        payload = {
            "draft": jsonable_encoder(draft),
            "parameter_candidates": [jsonable_encoder(candidate)],
        }
        client = TestClient(app)
        checked = client.post("/api/v1/studio/check", json=payload)
        self.assertEqual(checked.status_code, 200, checked.text)
        self.assertTrue(checked.json()["is_consistent"], checked.json()["violations"])
        after_check = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert after_check is not None
        self.assertEqual(after_check.chapter_id, before.chapter_id)

        source_retriever.error = SourceEvidenceError(
            "SOURCE_TIMEOUT",
            "The source server did not respond within the time limit.",
        )
        failed = client.post("/api/v1/studio/check", json=payload)
        self.assertEqual(failed.status_code, 200, failed.text)
        self.assertFalse(failed.json()["is_consistent"])
        self.assertIn("SOURCE_TIMEOUT", failed.text)
        self.assertIn("did not respond within the time limit", failed.text)
        self.assertEqual(source_retriever.calls, [draft.source_url, draft.source_url])

    def test_status_is_public_and_draft_needs_the_owner(self) -> None:
        repo, draft, _, _ = rule_fixture()
        service = PolicyService(repo, settings=PolicySystemSettings())
        app, _ = create_app_and_mcp(lambda: service)
        client = TestClient(app)
        status = client.get("/api/v1/studio/status")
        self.assertEqual(status.status_code, 200)
        self.assertFalse(status.json()["edits_allowed"])
        request = StudioDraftRequest(draft=draft, provider="anthropic")
        self.assertEqual(
            client.post("/api/v1/studio/draft", json=jsonable_encoder(request)).status_code,
            401,
        )
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "reviewer", "reviewer", "org-test",
        )
        self.assertEqual(
            client.post("/api/v1/studio/draft", json=jsonable_encoder(request)).status_code,
            403,
        )
        # The live source check reads the sign-in on the request itself (a 4.4.0 administrator
        # or the platform Owner), so a request with neither is refused as not signed in.
        self.assertEqual(client.post("/api/v1/staleness/sources").status_code, 401)

    def test_external_rule_draft_requires_consent_before_provider_selection(self) -> None:
        repo, draft, _, _ = rule_fixture()
        authoring = PolicyAuthoringService(repo, settings=PolicySystemSettings())
        with patch.object(PolicyAuthoringService, "_model_client") as select_provider:
            with self.assertRaisesRegex(ValueError, "EXTERNAL_PROVIDER_CONSENT_REQUIRED"):
                authoring.draft_rule_text(
                    StudioDraftRequest(
                        draft=draft, provider="anthropic", external_provider_consent=False,
                    )
                )
        select_provider.assert_not_called()

    def test_model_draft_response_rejects_untyped_extra_fields(self) -> None:
        with self.assertRaises(ValidationError):
            RuleDraftModelOutput.model_validate(
                {
                    "title": "Title",
                    "public_summary": "Summary",
                    "practitioner_guide": "Guide",
                    "parameter_candidates": [],
                    "publish_now": True,
                }
            )
