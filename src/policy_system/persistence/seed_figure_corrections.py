"""Applies the engine's correction migrations (016, 017, 018) to the in-memory seed repository.

PostgreSQL runs the migration files directly. The seed repository reads the same files, so both
stores hold the same corrected figures, quotes and links. Each corrected chapter is a new
bi-temporal version: the chapter version it replaces, and that version's parameter rows, stop
being current at CORRECTION_RECORDED_AT, and the new rows start there. Source address updates
(`UPDATE ... SET source_url = ... WHERE source_url = ...`) apply in place.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from policy_system.persistence.repository import ParameterRecord, PolicyChapterRecord

ENGINE_CORRECTION_FILES = (
    "016_engine_figure_corrections.sql",
    "017_engine_source_quote_and_link_corrections.sql",
    "018_snap_homeless_shelter_deduction.sql",
)
CORRECTION_RECORDED_AT = datetime(2026, 12, 12, tzinfo=UTC)
_SOURCE_URL_UPDATE = re.compile(
    r"^\s*UPDATE\s+(parameters|policy_chapters)\s+SET\s+source_url\s*=\s*'([^']*)'\s+"
    r"WHERE\s+source_url\s*=\s*'([^']*)'\s*$",
    re.IGNORECASE,
)


class SeedFigureCorrectionsMixin:
    """Loads the engine's figure corrections on top of 002_seed_programs.sql."""

    if TYPE_CHECKING:
        chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]]
        parameters: list[tuple[ParameterRecord, date, date | None, datetime, datetime | None]]

        def _load_seed_sql(self, sql_text: str, start_idx: int = 0) -> None: ...

    def _apply_engine_figure_corrections(self) -> None:
        from policy_system.settings import REPO_ROOT_DIR

        for name in ENGINE_CORRECTION_FILES:
            sql_text = (REPO_ROOT_DIR / "migrations" / name).read_text(encoding="utf-8")
            self._apply_chapter_versions(sql_text)
            self._apply_source_url_updates(sql_text)

    def _apply_source_url_updates(self, sql_text: str) -> None:
        from policy_system.persistence.seed_repository import _split_sql_statements

        for statement in _split_sql_statements(sql_text):
            match = _SOURCE_URL_UPDATE.match(statement)
            if match is None:
                continue
            table, new_url, old_url = match.groups()
            if table.lower() == "parameters":
                self.parameters = [
                    (
                        p.model_copy(update={"source_url": new_url}) if p.source_url == old_url else p,
                        eff_from,
                        eff_to,
                        start,
                        end,
                    )
                    for p, eff_from, eff_to, start, end in self.parameters
                ]
            else:
                self.chapters = [
                    (c.model_copy(update={"source_url": new_url}), start, end)
                    if c.source_url == old_url
                    else (c, start, end)
                    for c, start, end in self.chapters
                ]

    def _apply_chapter_versions(self, sql_text: str) -> None:
        chapter_count = len(self.chapters)
        parameter_count = len(self.parameters)
        self._load_seed_sql(sql_text, start_idx=parameter_count)

        replaced_ids: set[str] = set()
        for new_chapter, _, _ in self.chapters[chapter_count:]:
            for index, (old, start, end) in enumerate(self.chapters[:chapter_count]):
                if (
                    end is None
                    and old.slug == new_chapter.slug
                    and old.jurisdiction_code == new_chapter.jurisdiction_code
                    and old.effective_from == new_chapter.effective_from
                    and old.effective_to == new_chapter.effective_to
                ):
                    self.chapters[index] = (old, start, CORRECTION_RECORDED_AT)
                    replaced_ids.add(old.chapter_id)
        for index in range(chapter_count, len(self.chapters)):
            chapter, _, end = self.chapters[index]
            self.chapters[index] = (chapter, CORRECTION_RECORDED_AT, end)

        for index, (param, eff_from, eff_to, start, end) in enumerate(
            self.parameters[:parameter_count]
        ):
            if end is None and param.chapter_id in replaced_ids:
                self.parameters[index] = (param, eff_from, eff_to, start, CORRECTION_RECORDED_AT)
        for index in range(parameter_count, len(self.parameters)):
            param, eff_from, eff_to, _, end = self.parameters[index]
            self.parameters[index] = (param, eff_from, eff_to, CORRECTION_RECORDED_AT, end)
