"""Vercel entry point: Vercel loads the FastAPI app named ``app`` from this file.

The app is the same one ``policy-system serve`` runs. With no DATABASE_URL, Vercel starts
the Navigator on the rule data in migrations/, exactly as ``policy-system serve
--seed-sql-dev`` does on other hosts. Setting DATABASE_URL in the Vercel project switches
it to PostgreSQL.
"""

import os

if not os.environ.get("DATABASE_URL", "").strip():
    os.environ.setdefault("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV", "1")

from policy_system.interfaces.cli import app  # noqa: E402

__all__ = ["app"]
