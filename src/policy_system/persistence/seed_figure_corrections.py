"""Applies migration 016 (engine figure corrections) to the in-memory seed repository.

PostgreSQL runs migrations/016_engine_figure_corrections.sql directly. The seed repository
reads the same file, so both stores hold the same corrected figures. Each corrected chapter in
016 is a new bi-temporal version: the chapter version it replaces, and that version's parameter
rows, stop being current at CORRECTION_RECORDED_AT, and the new rows start there.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from policy_system.persistence.repository import ParameterRecord, PolicyChapterRecord

ENGINE_FIGURE_CORRECTIONS_FILE = "016_engine_figure_corrections.sql"
CORRECTION_RECORDED_AT = datetime(2026, 12, 12, tzinfo=UTC)


class SeedFigureCorrectionsMixin:
    """Loads the engine's figure corrections on top of 002_seed_programs.sql."""

    if TYPE_CHECKING:
        chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]]
        parameters: list[tuple[ParameterRecord, date, date | None, datetime, datetime | None]]

        def _load_seed_sql(self, sql_text: str, start_idx: int = 0) -> None: ...

    def _apply_engine_figure_corrections(self) -> None:
        from policy_system.settings import REPO_ROOT_DIR

        path = REPO_ROOT_DIR / "migrations" / ENGINE_FIGURE_CORRECTIONS_FILE
        chapter_count = len(self.chapters)
        parameter_count = len(self.parameters)
        self._load_seed_sql(path.read_text(encoding="utf-8"), start_idx=parameter_count)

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
