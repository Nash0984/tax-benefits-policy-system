from __future__ import annotations

import os

from pydantic import BaseModel, Field

DEFAULT_CLAUDE_MODEL = "claude-sonnet-5-5"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_MODEL = "gpt-4.1"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
ALLOW_EDITS_ENV_VAR = "POLICY_SYSTEM_ALLOW_EDITS"
AUDIT_LOGGING_ENV_VAR = "POLICY_SYSTEM_AUDIT_LOGGING"
OLLAMA_URL_ENV_VAR = "POLICY_SYSTEM_OLLAMA_URL"
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


class PolicySystemSettings(BaseModel):
    """Runtime configuration for LLM synthesis and server behavior."""

    default_claude_model: str = Field(default=DEFAULT_CLAUDE_MODEL)
    default_gemini_model: str = Field(default=DEFAULT_GEMINI_MODEL)
    default_openai_model: str = Field(default=DEFAULT_OPENAI_MODEL)
    ollama_url: str = Field(default=DEFAULT_OLLAMA_URL)
    allow_edits: bool = Field(
        default=False,
        description=(
            "Saving rule changes is off unless the operator sets "
            "POLICY_SYSTEM_ALLOW_EDITS=1 (or true), so a public copy stays read-only."
        ),
    )
    audit_logging_enabled: bool = Field(
        default=False,
        description=(
            "Audit logging is off unless POLICY_SYSTEM_AUDIT_LOGGING=1 (or true). "
            "Enabling it stores request and response contents."
        ),
    )


def edits_allowed_from_env() -> bool:
    """Returns True only when POLICY_SYSTEM_ALLOW_EDITS is 1, true, yes or on."""
    return os.environ.get(ALLOW_EDITS_ENV_VAR, "").strip().lower() in _TRUE_VALUES


def audit_logging_enabled_from_env() -> bool:
    """Returns True only when POLICY_SYSTEM_AUDIT_LOGGING is explicitly enabled."""
    return os.environ.get(AUDIT_LOGGING_ENV_VAR, "").strip().lower() in _TRUE_VALUES


def load_settings() -> PolicySystemSettings:
    """Loads settings from environment variables with statutory-safe defaults."""
    claude_model = (
        os.environ.get("POLICY_SYSTEM_CLAUDE_MODEL", "").strip()
        or os.environ.get("ANTHROPIC_MODEL", "").strip()
        or DEFAULT_CLAUDE_MODEL
    )
    gemini_model = (
        os.environ.get("POLICY_SYSTEM_GEMINI_MODEL", "").strip()
        or os.environ.get("GEMINI_MODEL", "").strip()
        or DEFAULT_GEMINI_MODEL
    )
    openai_model = (
        os.environ.get("POLICY_SYSTEM_OPENAI_MODEL", "").strip()
        or os.environ.get("OPENAI_MODEL", "").strip()
        or DEFAULT_OPENAI_MODEL
    )
    ollama_url = os.environ.get(OLLAMA_URL_ENV_VAR, "").strip() or DEFAULT_OLLAMA_URL
    return PolicySystemSettings(
        default_claude_model=claude_model,
        default_gemini_model=gemini_model,
        default_openai_model=openai_model,
        ollama_url=ollama_url,
        allow_edits=edits_allowed_from_env(),
        audit_logging_enabled=audit_logging_enabled_from_env(),
    )
