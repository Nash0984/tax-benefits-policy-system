"""The provenance snapshot is read once, then reused until the rows change.

It comes from the snapshot of current rows (current_rows_snapshot), which a small fingerprint
query checks; here it is checked on every read, so an edit is seen at once.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
from isolated_postgres import isolated_postgres

from policy_system.read_and_change_rules.provenance_cache import FingerprintedCache
from policy_system.stored_records.repository import PolicyRepository

AS_OF = date(2026, 11, 29)
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def test_cache_returns_a_value_only_for_the_same_fingerprint() -> None:
    cache: FingerprintedCache[str] = FingerprintedCache()
    assert cache.get("k", ("v1",)) is None
    cache.put("k", ("v1",), "value")
    assert cache.get("k", ("v1",)) == "value"
    assert cache.get("k", ("v2",)) is None
    assert cache.get("k", ("v1",)) is None, "a stale entry is dropped, not kept"


def test_cache_keeps_the_newest_entries_and_expires_old_ones() -> None:
    now = [0.0]
    cache: FingerprintedCache[int] = FingerprintedCache(
        capacity=2, max_age_seconds=100, clock=lambda: now[0]
    )
    cache.put("a", "f", 1)
    cache.put("b", "f", 2)
    cache.put("c", "f", 3)
    assert cache.get("a", "f") is None
    assert (cache.get("b", "f"), cache.get("c", "f")) == (2, 3)
    now[0] = 101.0
    assert cache.get("b", "f") is None


def test_provenance_snapshot_is_reused_until_a_parameter_changes(monkeypatch) -> None:
    with isolated_postgres(
        "provenance-cache-pg-",
        "PostgreSQL server tools are required for the provenance cache check.",
    ) as connection:
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            connection.execute((MIGRATIONS / name).read_text(), prepare=False)
        repo = PolicyRepository(connection, snapshot_check_seconds=0)

        statements: list[str] = []
        real_execute = psycopg.Cursor.execute

        def recording_execute(self, query, *args, **kwargs):  # type: ignore[no-untyped-def]
            statements.append(" ".join(str(query).split())[:40])
            return real_execute(self, query, *args, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", recording_execute)

        first = repo.active_provenance_snapshot(AS_OF)
        assert len(first[2]) > 1000, "the seed carries thousands of active parameters"
        # Fingerprint, then the snapshot: the time, jurisdictions, chapters and parameters.
        assert len(statements) == 5, statements

        statements.clear()
        second = repo.active_provenance_snapshot(AS_OF)
        assert len(statements) == 1 and statements[0].startswith("SELECT ("), statements
        assert (second[0], second[1]) == (first[0], first[1])
        assert [p.param_id for p in second[2]] == [p.param_id for p in first[2]]
        assert second[2] is not first[2], "callers get their own list"

        # An edit to a parameter changes the fingerprint, so the next read is fresh.
        target = first[2][0]
        connection.execute(
            "UPDATE parameters SET value_int = value_int + 1 WHERE param_id = %s::uuid",
            (target.param_id,),
        )
        statements.clear()
        third = repo.active_provenance_snapshot(AS_OF)
        assert len(statements) == 5, statements
        refreshed = next(p for p in third[2] if p.param_id == target.param_id)
        assert refreshed.value_int == target.value_int + 1

        # A snapshot as of a past recorded time is read fresh and never cached.
        statements.clear()
        past = datetime(2026, 12, 2, tzinfo=UTC)
        repo.active_provenance_snapshot(AS_OF, as_of_recorded=past)
        repo.active_provenance_snapshot(AS_OF, as_of_recorded=past)
        assert len(statements) == 4, statements  # chapter summary and parameters, twice, no fingerprint
