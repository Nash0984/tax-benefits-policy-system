from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field

PACKAGE_DIR: Path = Path(__file__).resolve().parent
REPO_ROOT_DIR: Path = PACKAGE_DIR.parents[1]

DEFAULT_CLAUDE_MODEL = "claude-sonnet-5-5"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_MODEL = "gpt-4.1"
# Ollama runs a model on this application host, so chat text stays on the server.
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_URL_ENV_VAR = "POLICY_SYSTEM_OLLAMA_URL"


class PolicySystemSettings(BaseModel):
    """Runtime configuration for LLM synthesis and server behavior."""

    default_claude_model: str = Field(default=DEFAULT_CLAUDE_MODEL)
    default_gemini_model: str = Field(default=DEFAULT_GEMINI_MODEL)
    default_openai_model: str = Field(default=DEFAULT_OPENAI_MODEL)
    ollama_url: str = Field(default=DEFAULT_OLLAMA_URL)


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
    return PolicySystemSettings(
        default_claude_model=claude_model,
        default_gemini_model=gemini_model,
        default_openai_model=openai_model,
        ollama_url=os.environ.get(OLLAMA_URL_ENV_VAR, "").strip() or DEFAULT_OLLAMA_URL,
    )
