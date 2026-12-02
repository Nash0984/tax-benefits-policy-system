from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from policy_system.settings import PolicySystemSettings, load_settings


class LLMClientProtocol(Protocol):
    provider_name: str
    model_name: str

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str: ...


class ChatProviderOption(BaseModel):
    provider: Literal["ollama", "anthropic", "gemini", "openai"]
    label: str
    is_local: bool
    configured: bool
    available: bool
    models: list[str] = Field(default_factory=list)
    detail: str


class ChatProviderStatus(BaseModel):
    llm_configured: bool
    providers: list[ChatProviderOption] = Field(default_factory=list)
    default_claude_model: str = "claude-sonnet-5-5"
    active_provider: str | None = None
    active_model: str | None = None
    supported_env_vars: list[str] = Field(
        default_factory=lambda: [
            "POLICY_SYSTEM_OLLAMA_URL",
            "ANTHROPIC_API_KEY",
            "GEMINI_API_KEY",
            "OPENAI_API_KEY",
        ]
    )
    mcp_tools: list[str] = Field(
        default_factory=lambda: [
            "search_living_policy_manual",
            "read_policy_chapter",
            "evaluate_household_programs",
            "audit_pre_issuance_qc",
            "convert_pay_to_monthly_cents",
        ]
    )
    entailment_guard_enabled: bool = True
    ssn_input_blocker_enabled: bool = True


class _HttpLLMClientBase:
    provider_name: str = "unknown"
    model_name: str = "unknown"

    @staticmethod
    def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                parsed: dict[str, Any] = json.loads(response.read().decode("utf-8"))
                return parsed
        except urllib.error.HTTPError as exc:
            exc.close()
            raise RuntimeError(
                "LLM_PROVIDER_REQUEST_FAILED: The selected model provider rejected "
                f"the request (HTTP {exc.code})."
            ) from None

    @staticmethod
    def _get_json(url: str, timeout: float = 2.0) -> dict[str, Any]:
        request = urllib.request.Request(
            url=url,
            headers={"Accept": "application/json"},
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            parsed: dict[str, Any] = json.loads(response.read().decode("utf-8"))
            return parsed


class AnthropicToolClient(_HttpLLMClientBase):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        resolved_settings = settings or load_settings()
        self.api_key = api_key
        self.provider_name = "anthropic"
        self.model_name = model or resolved_settings.default_claude_model

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        tools = [
            {
                "name": item["name"],
                "description": item["description"],
                "input_schema": item["parameters"],
            }
            for item in tools_spec
        ]
        conversation = list(messages)
        for _ in range(max_rounds):
            body = self._post_json(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                },
                payload={
                    "model": self.model_name,
                    "max_tokens": 1024,
                    "system": system_prompt,
                    "tools": tools,
                    "messages": conversation,
                },
            )
            blocks = body.get("content", [])
            tool_uses = [block for block in blocks if block.get("type") == "tool_use"]
            if not tool_uses:
                texts = [
                    str(block.get("text", ""))
                    for block in blocks
                    if block.get("type") == "text"
                ]
                return "\n\n".join(text.strip() for text in texts if text.strip())
            conversation.append({"role": "assistant", "content": blocks})
            tool_results = []
            for use in tool_uses:
                result = tool_executor(use["name"], use.get("input") or {})
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": use["id"],
                        "content": json.dumps(result),
                    }
                )
            conversation.append({"role": "user", "content": tool_results})
        return ""


class GeminiToolClient(_HttpLLMClientBase):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        resolved_settings = settings or load_settings()
        self.api_key = api_key
        self.provider_name = "gemini"
        self.model_name = model or resolved_settings.default_gemini_model

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        contents: list[dict[str, Any]] = [
            {
                "role": "model" if message["role"] == "assistant" else "user",
                "parts": [{"text": str(message["content"])}],
            }
            for message in messages
        ]
        declarations = [
            {
                "name": item["name"],
                "description": item["description"],
                "parameters": item["parameters"],
            }
            for item in tools_spec
        ]
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent?key={self.api_key}"
        )
        for _ in range(max_rounds):
            body = self._post_json(
                url,
                headers={},
                payload={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": contents,
                    "tools": [{"functionDeclarations": declarations}],
                    "generationConfig": {"temperature": 0.0},
                },
            )
            candidates = body.get("candidates") or []
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts", [])
            calls = [part["functionCall"] for part in parts if "functionCall" in part]
            if not calls:
                texts = [str(part.get("text", "")) for part in parts if "text" in part]
                return "\n\n".join(text.strip() for text in texts if text.strip())
            contents.append({"role": "model", "parts": parts})
            responses = []
            for call in calls:
                result = tool_executor(call["name"], call.get("args") or {})
                responses.append(
                    {
                        "functionResponse": {
                            "name": call["name"],
                            "response": {"result": result},
                        }
                    }
                )
            contents.append({"role": "user", "parts": responses})
        return ""


class OpenAIToolClient(_HttpLLMClientBase):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        resolved_settings = settings or load_settings()
        self.api_key = api_key
        self.provider_name = "openai"
        self.model_name = model or resolved_settings.default_openai_model

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": item["name"],
                    "description": item["description"],
                    "parameters": item["parameters"],
                },
            }
            for item in tools_spec
        ]
        conversation: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *messages,
        ]
        for _ in range(max_rounds):
            body = self._post_json(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                payload={
                    "model": self.model_name,
                    "temperature": 0.0,
                    "messages": conversation,
                    "tools": tools,
                },
            )
            message = body["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            if not calls:
                return str(message.get("content") or "").strip()
            conversation.append(message)
            for call in calls:
                function = call["function"]
                arguments = json.loads(function.get("arguments") or "{}")
                result = tool_executor(function["name"], arguments)
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result),
                    }
                )
        return ""


class OllamaToolClient(_HttpLLMClientBase):
    """Calls Ollama on this application host, with no provider fallback."""

    provider_name = "ollama"

    def __init__(self, base_url: str, model: str) -> None:
        self.base_url = _validated_local_ollama_url(base_url)
        self.model_name = model

    @staticmethod
    def available_models(base_url: str) -> list[str]:
        url = _validated_local_ollama_url(base_url)
        try:
            body = _HttpLLMClientBase._get_json(f"{url}/api/tags", timeout=2.0)
        except (OSError, ValueError, TimeoutError):
            return []
        models = body.get("models")
        if not isinstance(models, list):
            return []
        return sorted(
            {
                model["name"]
                for model in models
                if isinstance(model, dict)
                and isinstance(model.get("name"), str)
                and model["name"].strip()
            }
        )

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": item["name"],
                    "description": item["description"],
                    "parameters": item["parameters"],
                },
            }
            for item in tools_spec
        ]
        conversation: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *messages,
        ]
        for _ in range(max_rounds):
            body = self._post_json(
                f"{self.base_url}/api/chat",
                headers={},
                payload={
                    "model": self.model_name,
                    "messages": conversation,
                    "tools": tools,
                    "stream": False,
                    "options": {"temperature": 0},
                },
            )
            message = body.get("message")
            if not isinstance(message, dict):
                return ""
            calls = message.get("tool_calls") or []
            if not calls:
                return str(message.get("content") or "").strip()
            conversation.append(message)
            for call in calls:
                function = call.get("function") or {}
                name = function.get("name")
                arguments = function.get("arguments") or {}
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    continue
                result = tool_executor(name, arguments)
                conversation.append({"role": "tool", "content": json.dumps(result)})
        return ""


def _validated_local_ollama_url(base_url: str) -> str:
    parts = urlsplit(base_url)
    if (
        parts.scheme != "http"
        or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise ValueError(
            "Ollama must use an HTTP endpoint on this application host "
            "(localhost, 127.0.0.1, or ::1)."
        )
    return base_url.rstrip("/")


def configured_provider_options(settings: PolicySystemSettings) -> list[ChatProviderOption]:
    ollama_models: list[str] = []
    ollama_configured = True
    try:
        ollama_models = OllamaToolClient.available_models(settings.ollama_url)
    except ValueError:
        ollama_configured = False
    providers = [
        ChatProviderOption(
            provider="ollama",
            label="Ollama on this server",
            is_local=True,
            configured=ollama_configured,
            available=bool(ollama_models),
            models=ollama_models,
            detail=(
                f"Local server at {settings.ollama_url}"
                if ollama_configured
                else "The local endpoint must use localhost."
            ),
        )
    ]
    external_providers: tuple[
        tuple[Literal["anthropic", "gemini", "openai"], str, str, str], ...
    ] = (
        ("anthropic", "Anthropic", "ANTHROPIC_API_KEY", settings.default_claude_model),
        ("gemini", "Google Gemini", "GEMINI_API_KEY", settings.default_gemini_model),
        ("openai", "OpenAI", "OPENAI_API_KEY", settings.default_openai_model),
    )
    for provider, label, env_name, model in external_providers:
        configured = bool(os.environ.get(env_name, "").strip())
        providers.append(
            ChatProviderOption(
                provider=provider,
                label=label,
                is_local=False,
                configured=configured,
                available=configured,
                models=[model] if configured else [],
                detail=(
                    "External provider; selected only for this request."
                    if configured
                    else f"Not configured; {env_name} is not set."
                ),
            )
        )
    return providers


def discover_env_llm_client(
    provider: Literal["ollama", "anthropic", "gemini", "openai"],
    settings: PolicySystemSettings | None = None,
    model: str | None = None,
) -> LLMClientProtocol | None:
    resolved_settings = settings or load_settings()
    if provider == "ollama":
        available = OllamaToolClient.available_models(resolved_settings.ollama_url)
        selected_model = model or ""
        if selected_model not in available:
            raise RuntimeError(
                "OLLAMA_MODEL_UNAVAILABLE: Choose a model reported by the local server."
            )
        return OllamaToolClient(resolved_settings.ollama_url, selected_model)

    provider_config = {
        "anthropic": (
            os.environ.get("ANTHROPIC_API_KEY", "").strip(),
            AnthropicToolClient,
            resolved_settings.default_claude_model,
        ),
        "gemini": (
            os.environ.get("GEMINI_API_KEY", "").strip(),
            GeminiToolClient,
            resolved_settings.default_gemini_model,
        ),
        "openai": (
            os.environ.get("OPENAI_API_KEY", "").strip(),
            OpenAIToolClient,
            resolved_settings.default_openai_model,
        ),
    }
    api_key, client_type, default_model = provider_config[provider]
    if not api_key:
        raise RuntimeError(
            f"LLM_PROVIDER_UNCONFIGURED: The selected {provider} provider has no "
            "server-side credential."
        )
    if model is not None and model != default_model:
        raise RuntimeError(
            f"LLM_MODEL_UNCONFIGURED: The selected {provider} model is not "
            "configured on this server."
        )
    return cast(LLMClientProtocol, client_type(api_key, settings=resolved_settings))
