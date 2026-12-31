"""Chat model providers: one named provider per request, consent before an outside company,
Ollama on this host only, fixed search scope and a clear empty answer.

Ported from GitHub main's tests/test_model_providers.py and the provider tests in
tests/test_neuro_symbolic_reasoning.py.
"""

from __future__ import annotations

import io
import json
import os
import re
import unittest
import urllib.error
import urllib.request
from datetime import date
from email.message import Message
from typing import Any, cast
from unittest.mock import patch

from policy_system.connect_software.http_api import PolicyService
from policy_system.read_and_change_rules.chat_llm_clients import (
    AnthropicToolClient,
    OllamaToolClient,
    discover_env_llm_client,
)
from policy_system.read_and_change_rules.chat_models import ChatRequest
from policy_system.read_and_change_rules.policy_chat import GroundedPolicyChatOrchestrator
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

AS_OF = date(2026, 11, 29)
RULE_SLUG = "pa-snap-bbce-200"
REPO = SeedSqlMemoryRepository()
NO_KEYS = {"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": "", "OPENAI_API_KEY": ""}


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


class _Response:
    def __init__(self, body: dict[str, object]) -> None:
        self._body = json.dumps(body).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


class AnthropicClientTests(unittest.TestCase):
    def test_request_omits_temperature(self) -> None:
        # Claude Sonnet 5.5 rejects a non-default temperature with HTTP 400.
        observed: dict[str, object] = {}

        def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
            assert isinstance(request.data, bytes)
            observed["payload"] = json.loads(request.data)
            return _Response({"content": [{"type": "text", "text": "Reviewed"}]})

        client = AnthropicToolClient(api_key="test-only-not-a-credential", model="claude-sonnet-5-5")
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = client.run_with_tools("Answer.", [{"role": "user", "content": "Q"}], [],
                                           lambda _name, _args: {})
        self.assertNotIn("temperature", cast(dict[str, object], observed["payload"]))
        self.assertEqual(result, "Reviewed")

    def test_provider_rejection_hides_the_provider_body(self) -> None:
        error = urllib.error.HTTPError(
            "https://api.anthropic.com/v1/messages", 400, "Bad Request", Message(),
            io.BytesIO(b'{"error":{"message":"provider detail"}}'),
        )
        client = AnthropicToolClient(api_key="test-only-not-a-credential", model="claude-sonnet-5-5")
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, r"LLM_PROVIDER_REQUEST_FAILED:.*HTTP 400") as raised:
                client.run_with_tools("Answer.", [{"role": "user", "content": "Q"}], [],
                                      lambda _name, _args: {})
        self.assertNotIn("provider detail", str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)


class ProviderChoiceTests(unittest.TestCase):
    def test_no_provider_is_picked_up_from_the_environment(self) -> None:
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-only-not-a-credential"}), patch(
            "policy_system.read_and_change_rules.chat_llm_clients.OllamaToolClient.available_models",
            return_value=[],
        ):
            orchestrator = GroundedPolicyChatOrchestrator(
                PolicyService(REPO), settings=PolicySystemSettings()
            )
            self.assertIsNone(orchestrator._selected_llm(ChatRequest(message="question")))
            status = orchestrator.provider_status()
            self.assertIsNone(status.active_provider)
            self.assertTrue(any(item.provider == "anthropic" and item.available
                                for item in status.providers))
        with patch.dict(os.environ, NO_KEYS):
            with self.assertRaisesRegex(RuntimeError, "LLM_PROVIDER_UNCONFIGURED"):
                discover_env_llm_client("anthropic", PolicySystemSettings())

    def test_consent_comes_before_any_call_to_an_outside_company(self) -> None:
        class ExternalRecorder(FakeLLM):
            provider_name = "anthropic"

        recorder = ExternalRecorder("unused")
        service = PolicyService(REPO, llm_client=recorder, settings=PolicySystemSettings())
        with self.assertRaisesRegex(ValueError, "EXTERNAL_PROVIDER_CONSENT_REQUIRED"):
            service.run_grounded_chat(ChatRequest(
                message="What SNAP gross income limit applies?", jurisdiction="pa", as_of_date=AS_OF,
            ))
        with patch(
            "policy_system.read_and_change_rules.policy_chat.discover_env_llm_client"
        ) as select_provider, self.assertRaisesRegex(ValueError, "EXTERNAL_PROVIDER_CONSENT_REQUIRED"):
            service.run_grounded_chat(ChatRequest(
                message="What SNAP gross income limit applies?", jurisdiction="pa",
                as_of_date=AS_OF, provider="openai",
            ))
        select_provider.assert_not_called()
        self.assertEqual(recorder.calls, 0)

    def test_ollama_stays_on_this_host_and_runs_only_listed_tools(self) -> None:
        responses = [
            {"message": {"tool_calls": [
                {"function": {"name": "read_policy", "arguments": {"slug": RULE_SLUG}}},
                {"function": {"name": "delete_everything", "arguments": {}}},
            ]}},
            {"message": {"content": "Grounded response"}},
        ]
        with patch(
            "policy_system.read_and_change_rules.chat_llm_clients._HttpLLMClientBase._get_json",
            return_value={"models": [{"name": "local-model:latest"}]},
        ), patch(
            "policy_system.read_and_change_rules.chat_llm_clients.OllamaToolClient._post_json",
            side_effect=responses,
        ) as post:
            models = OllamaToolClient.available_models("http://127.0.0.1:11434")
            client = OllamaToolClient("http://127.0.0.1:11434", models[0])
            executed: list[tuple[str, dict[str, Any]]] = []
            answer = client.run_with_tools(
                "Use only the supplied tool.", [{"role": "user", "content": "question"}],
                [{"name": "read_policy", "description": "Read a policy source.",
                  "parameters": {"type": "object"}}],
                lambda name, args: executed.append((name, args)) or {"ok": True},
            )
        self.assertEqual(models, ["local-model:latest"])
        self.assertEqual(answer, "Grounded response")
        self.assertEqual(executed, [("read_policy", {"slug": RULE_SLUG})])
        self.assertTrue(all(call.kwargs["headers"] == {} for call in post.call_args_list))
        with self.assertRaisesRegex(ValueError, "application host"):
            OllamaToolClient("http://example.com:11434", "remote-model")


class ChatAnswerTests(unittest.TestCase):
    def test_model_tools_cannot_change_the_chosen_jurisdiction_or_date(self) -> None:
        chapter = REPO.get_chapter_by_slug(RULE_SLUG, AS_OF, "pa")
        assert chapter is not None
        first_sentence = re.split(r"(?<=[.!?])\s+|\n+", chapter.verbatim_authority)[0]

        class ScopeCheckingLLM(FakeLLM):
            def run_with_tools(self, system_prompt: str, messages: list[dict[str, Any]],
                               tools_spec: list[dict[str, Any]], tool_executor: Any,
                               max_rounds: int = 4) -> str:
                self.calls += 1
                self.scope_result = tool_executor(
                    "read_policy_chapter",
                    {"slug": RULE_SLUG, "jurisdiction": "ny", "as_of_date": "2027-01-01"},
                )
                return f"{first_sentence} [cite:{RULE_SLUG}]"

        llm = ScopeCheckingLLM()
        service = PolicyService(REPO, llm_client=llm, settings=PolicySystemSettings())
        service.run_grounded_chat(ChatRequest(
            message="What SNAP gross income limit applies?", jurisdiction="pa", as_of_date=AS_OF,
        ))
        self.assertEqual(
            llm.scope_result,
            {"error": "Chapter scope is fixed to the jurisdiction and date selected by the user."},
        )

    def test_an_empty_model_answer_says_no_answer_is_shown(self) -> None:
        service = PolicyService(REPO, llm_client=FakeLLM(""), settings=PolicySystemSettings())
        response = service.run_grounded_chat(ChatRequest(
            message="What SNAP gross income limit applies?", jurisdiction="pa", as_of_date=AS_OF,
        ))
        self.assertEqual(response.status, "NO_VERIFIED_AUTHORITY")
        self.assertIn("No answer is shown", response.answer_plain_text)


if __name__ == "__main__":
    unittest.main()
