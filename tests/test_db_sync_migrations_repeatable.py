"""The Railway pre-deploy command runs every migration on every release."""

from __future__ import annotations

import pytest
from isolated_postgres import isolated_postgres


def test_full_db_sync_is_repeatable_on_a_clean_postgres_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_system.interfaces.cli import main

    with isolated_postgres(
        "db-sync-repeatability-",
        "PostgreSQL server tools are required to test db-sync repeatability",
        port=55462,
    ) as connection:
        monkeypatch.setenv("DATABASE_URL", connection.info.dsn)
        monkeypatch.delenv("FTI_DATABASE_URL", raising=False)
        monkeypatch.delenv("POLICY_SYSTEM_DATABASE_URL", raising=False)

        assert main(["db-sync", "--pinned"]) == 0
        before = connection.execute(
            """
            SELECT
                (SELECT count(*) FROM jurisdictions),
                (SELECT count(*) FROM policy_chapters),
                (SELECT count(*) FROM parameters);
            """
        ).fetchone()

        assert main(["db-sync", "--pinned"]) == 0
        after = connection.execute(
            """
            SELECT
                (SELECT count(*) FROM jurisdictions),
                (SELECT count(*) FROM policy_chapters),
                (SELECT count(*) FROM parameters);
            """
        ).fetchone()
        assert after == before
