"""A chapter that quotes a figure shows the figure the rules use, not a typed copy."""

from __future__ import annotations

import hashlib
import re

from policy_system.read_and_change_rules.chapter_text_from_figures import (
    FIGURE_CHAPTER_TEXTS,
    apply_to_seed_chapters,
    chapter_text_updates,
)
from policy_system.stored_records.repository_models import (
    ParameterRecord,
    PolicyChapterRecord,
    verify_parameter_against_quote,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

TEXT_COLUMNS = ("citation", "title", "public_summary", "practitioner_guide", "verbatim_authority")
HANDBOOK_QUOTE = (
    "CHIP provides subsidized coverage (known as Low-Cost CHIP) to children in families whose "
    "income is greater than 208% FPL and at or under 314% FPL."
)


def _current_rows(seed: SeedSqlMemoryRepository) -> list[ParameterRecord]:
    return [row for row, _, _, _, end in seed.parameters if end is None]


def _corrected(row: ParameterRecord) -> ParameterRecord:
    return row.model_copy(
        update={
            "value_int": 31400,
            "citation": "Pennsylvania DHS, 2026 CHIP Enrollment and Benefits Handbook",
            "source_quote": HANDBOOK_QUOTE,
            "quote_sha256": hashlib.sha256(HANDBOOK_QUOTE.encode()).hexdigest(),
        }
    )


def _all_text(chapter: PolicyChapterRecord) -> str:
    return " ".join(getattr(chapter, column) for column in TEXT_COLUMNS)


def _format_value(figure: ParameterRecord) -> str:
    if figure.unit == "bps":
        return f"{figure.value_int / 100:g}%"
    if figure.unit == "cents":
        return (
            f"${figure.value_int // 100:,}"
            if figure.value_int % 100 == 0
            else f"${figure.value_int / 100:,.2f}"
        )
    return str(figure.value_int)


def test_the_seed_chapters_show_their_current_figure() -> None:
    seed = SeedSqlMemoryRepository()
    chapters = {chapter.chapter_id: chapter for chapter, _, _ in seed.chapters}
    figures: dict[tuple[str, str, str], list[ParameterRecord]] = {}
    for row in _current_rows(seed):
        figures.setdefault((row.chapter_id, row.param_key, row.dimension), []).append(row)
    for text in FIGURE_CHAPTER_TEXTS:
        chapter = chapters[text.chapter_id]
        rows = figures[(text.chapter_id, text.param_key, text.dimension)]
        for figure in rows:
            formatted = _format_value(figure)
            if "{limit}" in text.title:
                assert formatted in chapter.title
            assert formatted in chapter.public_summary
            assert formatted in chapter.practitioner_guide
            assert figure.source_quote in chapter.verbatim_authority
        assert chapter.source_url == max(rows, key=lambda row: row.effective_from).source_url


def test_a_corrected_figure_changes_every_part_of_the_chapter() -> None:
    seed = SeedSqlMemoryRepository()
    chapter_ids = {
        "20000000-0000-4000-8000-000000000007",
        "21000000-0000-4000-8000-000000000007",
    }
    rows = [_corrected(row) for row in _current_rows(seed) if row.chapter_id in chapter_ids]
    assert rows and all(verify_parameter_against_quote(row)[0] for row in rows)
    updated = apply_to_seed_chapters(seed.chapters, rows)
    before = {chapter.chapter_id: chapter for chapter, _, _ in seed.chapters}
    for chapter, _, _ in updated:
        if chapter.chapter_id not in chapter_ids:
            assert chapter == before[chapter.chapter_id]
            continue
        assert "314% FPL" in chapter.title
        assert "319" not in _all_text(chapter)
        assert chapter.slug == "pa-chip-magi-ceiling"


def test_the_listed_text_holds_no_typed_percent() -> None:
    for text in FIGURE_CHAPTER_TEXTS:
        typed = f"{text.title} {text.public_summary} {text.practitioner_guide}"
        assert not re.search(r"\d%", typed)
        assert not re.search(r"\$\d", typed)


def test_a_chapter_whose_figure_moved_to_a_studio_revision_is_left_alone() -> None:
    row = next(
        row for row in _current_rows(SeedSqlMemoryRepository())
        if row.chapter_id == FIGURE_CHAPTER_TEXTS[0].chapter_id
    )
    assert chapter_text_updates([row.model_copy(update={"chapter_id": "rev-1"})]) == {}
