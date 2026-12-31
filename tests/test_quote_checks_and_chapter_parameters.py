"""The quote check is remembered between pages, and chapter parameters come from one read."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from isolated_postgres import isolated_postgres

from policy_system.read_and_change_rules.chat_models import rank_chapters_over_stored_rules
from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.repository_models import (
    _verify_quote,
    active_parameters_by_chapter,
    verify_parameter_against_quote,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

AS_OF = date(2026, 11, 29)
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def test_quote_check_is_remembered_and_still_sees_a_changed_quote() -> None:
    repo = SeedSqlMemoryRepository()
    _, _, params = repo.active_provenance_snapshot(AS_OF)
    first = params[0]
    assert verify_parameter_against_quote(first) == (True, "Verified against source_quote and quote_sha256.")
    hits = _verify_quote.cache_info().hits
    verify_parameter_against_quote(first)
    assert _verify_quote.cache_info().hits == hits + 1
    altered = first.model_copy(update={"source_quote": first.source_quote + " (edited)"})
    ok, reason = verify_parameter_against_quote(altered)
    assert not ok and "quote_sha256 mismatch" in reason


def test_parameters_by_chapter_match_the_per_chapter_reads() -> None:
    repo = SeedSqlMemoryRepository()
    by_chapter = active_parameters_by_chapter(repo, AS_OF)
    for jurisdiction in ("pa", "phl", "us", "ca"):
        for chapter in repo.list_chapters(as_of=AS_OF, jurisdiction=jurisdiction):
            expected = repo.list_chapter_parameters(chapter.chapter_id, AS_OF)
            assert by_chapter.get(chapter.chapter_id, []) == expected, chapter.slug


class _CountingRepository(SeedSqlMemoryRepository):
    def __init__(self) -> None:
        super().__init__()
        self.parameter_reads = 0

    def list_chapter_parameters(self, *args: Any, **kwargs: Any) -> Any:
        self.parameter_reads += 1
        return super().list_chapter_parameters(*args, **kwargs)


def test_chat_search_reads_no_parameters_chapter_by_chapter() -> None:
    repo = _CountingRepository()
    ranked, _ = rank_chapters_over_stored_rules(repo, query="SNAP gross income limit", as_of=AS_OF, jurisdiction="pa")
    assert ranked
    assert repo.parameter_reads == 0


def test_postgres_parameters_by_chapter_match_the_per_chapter_reads() -> None:
    with isolated_postgres(
        "chapter-parameters-pg-",
        "PostgreSQL server tools are required for the chapter parameter check.",
        port=55452,
    ) as connection:
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            connection.execute((MIGRATIONS / name).read_text(), prepare=False)
        repo = PolicyRepository(connection)
        by_chapter = active_parameters_by_chapter(repo, AS_OF)
        chapters = repo.list_chapters(as_of=AS_OF, jurisdiction="phl")
        assert chapters
        for chapter in chapters:
            assert by_chapter.get(chapter.chapter_id, []) == repo.list_chapter_parameters(
                chapter.chapter_id, AS_OF
            ), chapter.slug
