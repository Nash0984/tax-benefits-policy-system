"""Apply chapter text corrections from later migrations to the seed repository.

PostgreSQL runs ``UPDATE policy_chapters ... WHERE chapter_id = '...'`` statements as
written. The seed repository only reads INSERT statements from 002, so this mixin applies
the same text updates to its in-memory chapters. Only text columns can change this way.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from policy_system.stored_records.repository_models import PolicyChapterRecord

CHAPTER_TEXT_CORRECTION_MIGRATIONS: tuple[str, ...] = (
    "006_maine_snap_chapter_correction.sql",
    "031_dc_medicaid_parent_caretaker_limit_from_january_2026.sql",
    "047_nevada_medicaid_pregnancy_limit_by_period.sql",
)
CORRECTABLE_CHAPTER_COLUMNS = frozenset(
    {"title", "public_summary", "practitioner_guide", "verbatim_authority", "citation"}
)
_UPDATE_RE = re.compile(
    r"UPDATE\s+policy_chapters\s+SET\s+(?P<assignments>.*?)\s+"
    r"WHERE\s+chapter_id\s*=\s*'(?P<chapter_id>[0-9a-f-]+)'\s*;",
    re.IGNORECASE | re.DOTALL,
)
_ASSIGNMENT_RE = re.compile(r"\s*([a-z_]+)\s*=\s*'((?:[^']|'')*)'\s*(?:,|$)", re.DOTALL)


def parse_chapter_text_updates(sql_text: str) -> dict[str, dict[str, str]]:
    updates: dict[str, dict[str, str]] = {}
    for match in _UPDATE_RE.finditer(sql_text):
        assignments = match.group("assignments")
        values: dict[str, str] = {}
        position = 0
        while position < len(assignments):
            part = _ASSIGNMENT_RE.match(assignments, position)
            if part is None:
                raise ValueError("Unreadable chapter correction: " + assignments[position:80])
            column = part.group(1)
            if column not in CORRECTABLE_CHAPTER_COLUMNS:
                raise ValueError(f"Chapter column {column!r} cannot be corrected this way.")
            values[column] = part.group(2).replace("''", "'")
            position = part.end()
        updates.setdefault(match.group("chapter_id"), {}).update(values)
    return updates


class ChapterCorrectionsSeedMixin:
    chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]]

    def _apply_chapter_text_corrections(self, migrations_dir: Path) -> None:
        for name in CHAPTER_TEXT_CORRECTION_MIGRATIONS:
            updates = parse_chapter_text_updates((migrations_dir / name).read_text("utf-8"))
            self.chapters = [
                (chapter.model_copy(update=updates[chapter.chapter_id]), start, end)
                if chapter.chapter_id in updates else (chapter, start, end)
                for chapter, start, end in self.chapters
            ]
