from __future__ import annotations

import json
import os
import re
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.api_and_mcp import PolicyService, StudioDraftRequest, create_app_and_mcp
from policy_system.chat import (
    ChatRequest,
    GroundedPolicyChatOrchestrator,
    RuleDraftModelOutput,
    verify_answer_entailment,
)
from policy_system.model_providers import OllamaToolClient, discover_env_llm_client
from policy_system.repository import (
    ChapterRevisionDraft,
    ParameterRecord,
    ParameterRevisionDraft,
)
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings
from policy_system.source_evidence import SourceEvidenceError
from policy_system.staff_auth import StaffPrincipal, require_staff_principal

ROOT_DIR = Path(__file__).resolve().parents[1]
SEED_SQL_PATH = ROOT_DIR / "src" / "policy_system" / "migrations" / "002_seed_programs.sql"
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
    provider_name = "ollama"
    model_name = "test-local-model"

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


class TestNeuroSymbolicReasoning(unittest.TestCase):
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
        baseline = service.check_revision(draft, [candidate])
        self.assertTrue(baseline.is_consistent, baseline.violations)

        wrong_jurisdiction = candidate.model_copy(update={"jurisdiction_code": "ny"})
        wrong_date = candidate.model_copy(
            update={"effective_from": candidate.effective_from + timedelta(days=1)}
        )
        wrong_quote = candidate.model_copy(update={"source_quote": "A different source passage."})
        conflicting = service.check_revision(draft, [candidate, candidate])
        jurisdiction_report = service.check_revision(draft, [wrong_jurisdiction])
        date_report = service.check_revision(draft, [wrong_date])
        quote_report = service.check_revision(draft, [wrong_quote])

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
        unsupported_report = service.check_revision(draft, [unsupported_shape])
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
            provider="ollama",
            model="test-local-model",
        )
        with patch("policy_system.chat.discover_env_llm_client", return_value=fake):
            response = TestClient(app).post(
                "/api/v1/studio/draft",
                json=jsonable_encoder(request),
            )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["draft"]["title"], "Reviewed SNAP gross limit")
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(result["model"], "test-local-model")
        self.assertEqual(len(result["parameter_candidates"]), 1)
        after = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert after is not None
        self.assertEqual(after.chapter_id, before.chapter_id)

    def test_publishing_requires_owner_and_versions_typed_parameter(self) -> None:
        repo, draft, old_parameter, candidate = rule_fixture()
        changed_source = draft.verbatim_authority.replace("200%", "210%", 1)
        changed_draft = draft.model_copy(
            update={
                "citation": draft.citation + " (updated source)",
                "title": draft.title + " (updated)",
                "verbatim_authority": changed_source,
            }
        )
        changed_candidate = candidate.model_copy(
            update={
                "value_int": 21_000,
                "citation": changed_draft.citation,
                "source_quote": changed_source,
            }
        )
        owner_org = patch.dict(os.environ, {"CLERK_OWNER_ORGANIZATION_ID": "org-test"})
        owner_org.start()
        self.addCleanup(owner_org.stop)
        source_retriever = FakeSourceRetriever(changed_source)
        service = PolicyService(
            repo,
            settings=PolicySystemSettings(),
            source_retriever=source_retriever,
        )
        app, _ = create_app_and_mcp(lambda: service)
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="caseworker", role="caseworker", organization_id="org-test"
        )
        client = TestClient(app)
        payload = {
            "draft": jsonable_encoder(changed_draft),
            "parameter_candidates": [jsonable_encoder(changed_candidate)],
        }
        denied = client.post("/api/v1/studio/chapters", json=payload)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(source_retriever.calls, [])

        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner", role="owner", organization_id="org-test"
        )
        before_recorded = datetime.now(UTC) - timedelta(seconds=1)
        published = client.post("/api/v1/studio/chapters", json=payload)
        self.assertEqual(published.status_code, 200, published.text)
        historical = repo.get_chapter_by_slug(
            RULE_SLUG,
            AS_OF,
            "pa",
            as_of_recorded=before_recorded,
        )
        current = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert historical is not None and current is not None
        self.assertNotEqual(historical.chapter_id, current.chapter_id)
        self.assertEqual(historical.citation, draft.citation)
        self.assertEqual(current.citation, changed_draft.citation)
        new_parameter = next(
            item
            for item in repo.list_chapter_parameters(current.chapter_id, AS_OF)
            if item.param_key == old_parameter.param_key
        )
        self.assertEqual(new_parameter.value_int, 21_000)
        self.assertEqual(new_parameter.source_quote, changed_source)
        self.assertEqual(source_retriever.calls, [changed_draft.source_url])

    def test_check_does_not_publish_and_owner_publish_rechecks_source(self) -> None:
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
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner",
            role="owner",
            organization_id="org-test",
        )
        payload = {
            "draft": jsonable_encoder(draft),
            "parameter_candidates": [jsonable_encoder(candidate)],
        }
        client = TestClient(app)
        with patch.dict(os.environ, {"CLERK_OWNER_ORGANIZATION_ID": "org-test"}):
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
            publish = client.post("/api/v1/studio/chapters", json=payload)

        self.assertEqual(publish.status_code, 400)
        self.assertIn("SOURCE_TIMEOUT", publish.text)
        self.assertIn("did not respond within the time limit", publish.text)
        self.assertEqual(source_retriever.calls, [draft.source_url, draft.source_url])
        after_publish = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert after_publish is not None
        self.assertEqual(after_publish.chapter_id, before.chapter_id)

    def test_provider_choice_does_not_fall_back_and_consent_precedes_external_call(self) -> None:
        repo, _, _, _ = rule_fixture()
        service = PolicyService(repo, settings=PolicySystemSettings())
        with patch.dict(
            os.environ,
            {
                "ANTHROPIC_API_KEY": "",
                "GEMINI_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        ), patch(
            "policy_system.model_providers.OllamaToolClient.available_models",
            return_value=[],
        ):
            orchestrator = GroundedPolicyChatOrchestrator(
                service,
                settings=PolicySystemSettings(),
            )
            status = orchestrator.provider_status()
            self.assertFalse(status.llm_configured)
            self.assertIsNone(orchestrator._selected_llm(ChatRequest(message="question")))
            with self.assertRaisesRegex(RuntimeError, "LLM_PROVIDER_UNCONFIGURED"):
                discover_env_llm_client("anthropic", PolicySystemSettings())

        class ExternalRecorder(FakeLLM):
            provider_name = "anthropic"

        recorder = ExternalRecorder()
        external_service = PolicyService(
            repo,
            llm_client=recorder,
            settings=PolicySystemSettings(),
        )
        with self.assertRaisesRegex(ValueError, "EXTERNAL_PROVIDER_CONSENT_REQUIRED"):
            external_service.run_grounded_chat(
                ChatRequest(
                    message="What SNAP gross income limit applies?",
                    jurisdiction="pa",
                    as_of_date=AS_OF,
                    provider="none",
                    external_provider_consent=False,
                )
            )
        self.assertEqual(recorder.calls, 0)

    def test_ollama_uses_only_local_models_and_executes_no_unlisted_tools(self) -> None:
        responses = [
            {
                "message": {
                    "tool_calls": [
                        {
                            "function": {
                                "name": "read_policy",
                                "arguments": {"slug": "pa-snap-bbce-200"},
                            }
                        }
                    ]
                }
            },
            {"message": {"content": "Grounded response"}},
        ]
        with (
            patch(
                "policy_system.model_providers._HttpLLMClientBase._get_json",
                return_value={"models": [{"name": "local-model:latest"}]},
            ),
            patch(
                "policy_system.model_providers.OllamaToolClient._post_json",
                side_effect=responses,
            ) as post,
        ):
            models = OllamaToolClient.available_models("http://127.0.0.1:11434")
            client = OllamaToolClient("http://127.0.0.1:11434", models[0])
            executed: list[tuple[str, dict[str, Any]]] = []
            answer = client.run_with_tools(
                system_prompt="Use only the supplied tool.",
                messages=[{"role": "user", "content": "question"}],
                tools_spec=[
                    {
                        "name": "read_policy",
                        "description": "Read a policy source.",
                        "parameters": {"type": "object"},
                    }
                ],
                tool_executor=lambda name, args: executed.append((name, args)) or {"ok": True},
            )
        self.assertEqual(models, ["local-model:latest"])
        self.assertEqual(answer, "Grounded response")
        self.assertEqual(
            executed,
            [("read_policy", {"slug": "pa-snap-bbce-200"})],
        )
        self.assertTrue(
            all(call.kwargs["headers"] == {} for call in post.call_args_list)
        )
        with self.assertRaisesRegex(ValueError, "application host"):
            OllamaToolClient("http://example.com:11434", "remote-model")

    def test_external_rule_draft_requires_consent_before_provider_selection(self) -> None:
        repo, draft, _, _ = rule_fixture()
        orchestrator = GroundedPolicyChatOrchestrator(
            PolicyService(repo),
            settings=PolicySystemSettings(),
        )
        with patch("policy_system.chat.discover_env_llm_client") as select_provider:
            with self.assertRaisesRegex(ValueError, "EXTERNAL_PROVIDER_CONSENT_REQUIRED"):
                orchestrator.draft_rule_revision(
                    draft,
                    provider="anthropic",
                    model=None,
                    external_provider_consent=False,
                )
        select_provider.assert_not_called()

    def test_model_tools_cannot_change_user_selected_jurisdiction_or_date(self) -> None:
        repo, _, _, _ = rule_fixture()
        initial_chapter = repo.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert initial_chapter is not None
        first_sentence = re.split(
            r"(?<=[.!?])\s+|\n+",
            initial_chapter.verbatim_authority,
        )[0]

        class ScopeCheckingLLM(FakeLLM):
            def run_with_tools(
                self,
                system_prompt: str,
                messages: list[dict[str, Any]],
                tools_spec: list[dict[str, Any]],
                tool_executor: Any,
                max_rounds: int = 4,
            ) -> str:
                self.calls += 1
                self.scope_result = tool_executor(
                    "read_policy_chapter",
                    {
                        "slug": RULE_SLUG,
                        "jurisdiction": "ny",
                        "as_of_date": "2027-01-01",
                    },
                )
                return f"{first_sentence} [cite:{RULE_SLUG}]"

        llm = ScopeCheckingLLM()
        service = PolicyService(
            repo,
            llm_client=llm,
            settings=PolicySystemSettings(),
        )
        response = service.run_grounded_chat(
            ChatRequest(
                message="What SNAP gross income limit applies?",
                jurisdiction="pa",
                as_of_date=AS_OF,
            )
        )
        self.assertEqual(
            llm.scope_result,
            {
                "error": (
                    "Chapter scope is fixed to the jurisdiction and date selected by the user."
                )
            },
        )
        self.assertEqual(response.status, "VERIFIED")

    def test_empty_model_answer_returns_clear_no_answer(self) -> None:
        repo, _, _, _ = rule_fixture()
        service = PolicyService(
            repo,
            llm_client=FakeLLM(""),
            settings=PolicySystemSettings(),
        )
        response = service.run_grounded_chat(
            ChatRequest(
                message="What SNAP gross income limit applies?",
                jurisdiction="pa",
                as_of_date=AS_OF,
            )
        )
        self.assertEqual(response.status, "NO_VERIFIED_AUTHORITY")
        self.assertIn("No answer is shown", response.answer_plain_text)

    def test_owner_role_can_start_a_household_case_session(self) -> None:
        repo, _, _, _ = rule_fixture()
        app, _ = create_app_and_mcp(lambda: PolicyService(repo))
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner", role="owner", organization_id="org-test"
        )
        with TestClient(app, base_url="https://testserver") as client:
            response = client.post("/api/v1/staff/session")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.cookies)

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
