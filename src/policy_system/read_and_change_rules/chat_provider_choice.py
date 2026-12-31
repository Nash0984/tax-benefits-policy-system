"""Which model, if any, writes a chat answer: the person's choice for one request.

Ported from GitHub main's chat.py. No provider is picked up from server keys. A request names
"none" (stored rules only), "ollama" (on this server) or an outside company (Anthropic, Gemini,
OpenAI); an outside company needs external_provider_consent on that request.
"""

from __future__ import annotations

from policy_system.read_and_change_rules.chat_llm_clients import (
    EXTERNAL_PROVIDERS,
    LLMClientProtocol,
    configured_provider_options,
    discover_env_llm_client,
)
from policy_system.read_and_change_rules.chat_models import ChatProviderStatus, ChatRequest
from policy_system.settings import PolicySystemSettings


class ChatProviderChoiceMixin:
    _explicit_llm: LLMClientProtocol | None
    _settings: PolicySystemSettings

    def _active_llm(self) -> LLMClientProtocol | None:
        """Only a client handed to the service; no provider is picked up from the environment."""
        return self._explicit_llm

    def _selected_llm(self, req: ChatRequest) -> LLMClientProtocol | None:
        if req.provider == "none":
            return self._active_llm()
        return discover_env_llm_client(
            provider=req.provider,
            settings=self._settings,
            model=req.model,
        )

    def resolve_selected_llm(self, req: ChatRequest) -> LLMClientProtocol | None:
        """Resolves only the named provider and requires per-request consent for an outside one."""
        if req.provider in EXTERNAL_PROVIDERS and not req.external_provider_consent:
            raise ValueError(
                "EXTERNAL_PROVIDER_CONSENT_REQUIRED: Confirm before this outside AI company "
                "receives your question, conversation history, or attached household results."
            )
        llm = self._selected_llm(req)
        if (
            llm is not None
            and llm.provider_name in EXTERNAL_PROVIDERS
            and not req.external_provider_consent
        ):
            raise ValueError(
                "EXTERNAL_PROVIDER_CONSENT_REQUIRED: Confirm before this outside AI company "
                "receives your question, conversation history, or attached household results."
            )
        if req.require_llm and llm is None:
            raise RuntimeError(
                "LLM_PROVIDER_UNCONFIGURED: Select a configured model provider to require "
                "model-assisted answers."
            )
        return llm

    def provider_status(self) -> ChatProviderStatus:
        providers = configured_provider_options(self._settings)
        llm = self._active_llm()
        return ChatProviderStatus(
            llm_configured=llm is not None or any(item.available for item in providers),
            active_provider=llm.provider_name if llm else None,
            active_model=llm.model_name if llm else None,
            default_claude_model=self._settings.default_claude_model,
            providers=providers,
        )
