"""Public pages answer from the in-memory snapshot of current rows, not by reading whole tables.

The chat page read its jurisdiction's chapters 91 times per view (about 7 MB from the database),
and the studio page read every figure (about 3.4 MB). With the snapshot, a page view after the
first reads a few bytes. These tests fail if a page starts reading tables again, and check that
the snapshot gives the same answers as the database.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg
import psycopg.cursor
import pytest
from fastapi.testclient import TestClient
from isolated_postgres import isolated_postgres

from policy_system.persistence.repository import PolicyRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
PAGES = (
    "/",
    "/navigator",
    "/navigator/pa/pa-snap-bbce-200",
    "/navigator/vt/us-national-school-lunch-and-breakfast-program",
    "/chat?jurisdiction=pa",
    "/studio?jurisdiction=pa",
)
# A page view after the first may read the branding row and little else.
MOST_BYTES_PER_PAGE = 2_000


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with isolated_postgres(
        "pages-from-memory-pg-",
        "PostgreSQL server tools are required for the page read checks.",
        port=55476,
    ) as connection:
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        info = connection.info
        yield f"postgresql://{info.user}@/{info.dbname}?host={info.host}&port={info.port}"


def _count_bytes_read(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    counted: Counter[str] = Counter()
    original = psycopg.cursor.Cursor.execute

    def execute(self: Any, query: Any, params: Any = None, **kwargs: Any) -> Any:
        result = original(self, query, params, **kwargs)
        res = self.pgresult
        if res is not None:
            counted["bytes"] += sum(
                len(res.get_value(row, col) or b"")
                for row in range(res.ntuples)
                for col in range(res.nfields)
            )
        return result

    monkeypatch.setattr(psycopg.cursor.Cursor, "execute", execute)
    return counted


def test_a_repeat_page_view_reads_almost_nothing(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from policy_system.interfaces import cli

    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("POLICY_SYSTEM_SINGLE_DB_DEV", "1")
    cli.reset_default_service()
    try:
        with TestClient(cli.app) as client:
            for page in PAGES:
                assert client.get(page).status_code == 200, page
            counted = _count_bytes_read(monkeypatch)
            for page in PAGES:
                counted.clear()
                assert client.get(page).status_code == 200, page
                assert counted["bytes"] <= MOST_BYTES_PER_PAGE, (page, counted["bytes"])
    finally:
        cli.reset_default_service()


def test_the_snapshot_answers_as_the_database_does(database_url: str) -> None:
    repo = PolicyRepository.from_urls(database_url, allow_single_db_dev=True)
    try:
        snapshot = repo._current_rows.get(repo._checkout)
        just_before = snapshot.loaded_at - timedelta(microseconds=1)
        assert repo.list_jurisdictions() == _from_database(repo, repo.list_jurisdictions)
        for code in ("phl", "chi", "nyc", "vi", "us"):
            assert repo.jurisdiction_chain(code) == _from_database(
                repo, lambda code=code: repo.jurisdiction_chain(code)
            )
        for as_of in (date(2025, 6, 1), date(2026, 3, 1), date(2026, 11, 15)):
            assert repo.count_chapters_by_jurisdiction(as_of) == repo.count_chapters_by_jurisdiction(
                as_of, as_of_recorded=just_before
            )
            for jurisdiction in ("phl", "chi", "vi", "oh", "us"):
                live = repo.list_chapters(as_of, jurisdiction)
                assert live == repo.list_chapters(as_of, jurisdiction, as_of_recorded=just_before)
                keys = sorted({(p.param_key, p.dimension) for p in snapshot.parameters})
                assert dict(repo.resolve_parameters(jurisdiction, as_of, keys)) == dict(
                    repo.resolve_parameters(jurisdiction, as_of, keys, as_of_recorded=just_before)
                )
                for chapter in live[:20]:
                    assert repo.list_chapter_parameters(chapter.chapter_id, as_of) == (
                        repo.list_chapter_parameters(
                            chapter.chapter_id, as_of, as_of_recorded=just_before
                        )
                    )
                slug = live[0].slug
                assert repo.get_chapter_by_slug(slug, as_of, jurisdiction) == repo.get_chapter_by_slug(
                    slug, as_of, jurisdiction, as_of_recorded=just_before
                )
        assert repo.list_all_parameter_records() == repo.list_all_parameter_records(
            as_of_recorded=just_before
        )
    finally:
        repo.close()


def _from_database(repo: PolicyRepository, read: Any) -> Any:
    """Calls ``read`` with the snapshot switched off, so it reads from the database."""
    saved = repo._current
    repo._current = lambda as_of_recorded=None: None  # type: ignore[method-assign]
    try:
        return read()
    finally:
        repo._current = saved  # type: ignore[method-assign]
