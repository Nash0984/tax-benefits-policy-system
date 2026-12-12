"""Vercel entry point: Vercel loads the FastAPI app named ``app`` from this file.

The app is the same one ``policy-system serve`` runs. Vercel installs the dependencies
from uv.lock but not this project itself, so the package is imported from src/. With no
DATABASE_URL, Vercel starts the Navigator on the rule data in migrations/, exactly as
``policy-system serve --seed-sql-dev`` does on other hosts. Setting DATABASE_URL in the
Vercel project switches it to PostgreSQL.
"""

import os
import sys
from importlib.util import find_spec
from pathlib import Path

if find_spec("policy_system") is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

if not os.environ.get("DATABASE_URL", "").strip():
    os.environ.setdefault("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV", "1")

from policy_system.interfaces.cli import app  # noqa: E402

__all__ = ["app"]
