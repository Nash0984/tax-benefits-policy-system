from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from pathlib import Path

from pydantic import BaseModel, Field

PACKAGE_DIR: Path = Path(__file__).resolve().parent


def find_project_root(package_dir: Path, working_dir: Path) -> Path:
    """Return the folder that holds migrations/ and conformance/.

    A source checkout or an editable install keeps the package at src/policy_system, two
    levels below that folder. A regular install (pip install .) copies the package into
    site-packages and leaves those folders behind, so the server's working folder, the
    checkout it was started from, is used instead.
    """
    for candidate in (package_dir.parents[1], working_dir):
        if (candidate / "migrations").is_dir():
            return candidate
    return package_dir.parents[1]


REPO_ROOT_DIR: Path = find_project_root(PACKAGE_DIR, Path.cwd())

DEFAULT_CLAUDE_MODEL = "claude-sonnet-5-5"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_MODEL = "gpt-6.1-sol"
# Ollama runs a model on this application host, so chat text stays on the server.
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_URL_ENV_VAR = "POLICY_SYSTEM_OLLAMA_URL"
AUDIT_LOGGING_ENV_VAR = "POLICY_SYSTEM_AUDIT_LOGGING"
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_AUDIT_LOGGING_OVERRIDE: ContextVar[bool | None] = ContextVar(
    "policy_system_audit_logging_override",
    default=None,
)


class PolicySystemSettings(BaseModel):
    """Runtime configuration for LLM synthesis and server behavior."""

    default_claude_model: str = Field(default=DEFAULT_CLAUDE_MODEL)
    default_gemini_model: str = Field(default=DEFAULT_GEMINI_MODEL)
    default_openai_model: str = Field(default=DEFAULT_OPENAI_MODEL)
    ollama_url: str = Field(default=DEFAULT_OLLAMA_URL)
    audit_logging_enabled: bool = Field(
        default=False,
        description=(
            "Household evaluations are written to the hash-chained audit ledger only when "
            "POLICY_SYSTEM_AUDIT_LOGGING=1 (or true, yes, on). Off by default so case data "
            "is not persisted unless explicitly enabled."
        ),
    )


def audit_logging_enabled_from_env() -> bool:
    """Returns the request override, else the operator setting; off when the setting is unset."""
    override = _AUDIT_LOGGING_OVERRIDE.get()
    if override is not None:
        return override
    value = os.environ.get(AUDIT_LOGGING_ENV_VAR, "").strip().lower()
    if value in _FALSE_VALUES:
        return False
    return value in _TRUE_VALUES


@contextmanager
def suppress_audit_logging() -> Iterator[None]:
    """Turns off household audit writes only for the current request context."""
    token: Token[bool | None] = _AUDIT_LOGGING_OVERRIDE.set(False)
    try:
        yield
    finally:
        _AUDIT_LOGGING_OVERRIDE.reset(token)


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
        audit_logging_enabled=audit_logging_enabled_from_env(),
    )
