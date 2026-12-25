"""Chapter text that takes its number from the figure the rules use.

A chapter's title and summary used to hold their own typed copy of a figure. When the shared
rules corrected the figure, the page showed two different numbers. Each chapter listed here is
rewritten from its current figure instead: the number, the citation, the quote and the source
address all come from the same row. ``policy-system db-sync`` does this after it loads the
figures, and the seed repository does the same, so the text and the figure change together.

Only the chapter row named by ``chapter_id`` is rewritten. A revision published in Studio has
its own id, so an editor's text is never replaced.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from datetime import datetime

    import psycopg

    from policy_system.persistence.repository_models import ParameterRecord, PolicyChapterRecord


@dataclass(frozen=True)
class FigureChapterText:
    """One chapter's text. ``{limit}`` is the figure as a percent and ``{bps}`` as basis points."""

    chapter_id: str
    param_key: str
    dimension: str
    title: str
    public_summary: str
    practitioner_guide: str


def _pennsylvania_chip(chapter_id: str, fiscal_year: int) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="chip_child_magi_limit_bps",
        dimension="default",
        title=(
            "Pennsylvania CHIP Children's Coverage Ceiling "
            f"({{limit}} FPL, FY{fiscal_year} Period)"
        ),
        public_summary=(
            "Pennsylvania covers uninsured children under age 19 in free or low-cost CHIP up to "
            "{limit} of the federal poverty level (FPL). Families above that can buy full-cost CHIP."
        ),
        practitioner_guide=(
            "Apply the {limit} FPL ({bps} bps) MAGI limit for Pennsylvania low-cost CHIP screening."
        ),
    )


FIGURE_CHAPTER_TEXTS: tuple[FigureChapterText, ...] = (
    _pennsylvania_chip("20000000-0000-4000-8000-000000000007", 2027),
    _pennsylvania_chip("21000000-0000-4000-8000-000000000007", 2026),
)


def chapter_text_updates(
    rows: Iterable[ParameterRecord], texts: Sequence[FigureChapterText] = FIGURE_CHAPTER_TEXTS
) -> dict[str, dict[str, str]]:
    """The text columns each listed chapter should hold, from the current rows, by chapter id."""
    by_figure = {(row.chapter_id, row.param_key, row.dimension): row for row in rows}
    updates: dict[str, dict[str, str]] = {}
    for text in texts:
        row = by_figure.get((text.chapter_id, text.param_key, text.dimension))
        if row is None:
            continue
        if row.unit != "bps":
            raise ValueError(f"{text.param_key}: chapter text needs a bps figure, not {row.unit}")
        number = {"limit": f"{row.value_int / 100:g}%", "bps": str(row.value_int)}
        updates[text.chapter_id] = {
            "citation": row.citation,
            "title": text.title.format(**number),
            "public_summary": text.public_summary.format(**number),
            "practitioner_guide": text.practitioner_guide.format(**number),
            "verbatim_authority": row.source_quote,
            "source_url": row.source_url,
        }
    return updates


def apply_to_seed_chapters(
    chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]],
    rows: Iterable[ParameterRecord],
) -> list[tuple[PolicyChapterRecord, datetime, datetime | None]]:
    """The seed repository's chapters with each listed chapter's text taken from its figure."""
    updates = chapter_text_updates(rows)
    return [
        (chapter.model_copy(update=updates.get(chapter.chapter_id, {})), start, end)
        for chapter, start, end in chapters
    ]


_UPDATE_SQL = """
UPDATE policy_chapters
SET citation = %(citation)s, title = %(title)s, public_summary = %(public_summary)s,
    practitioner_guide = %(practitioner_guide)s, verbatim_authority = %(verbatim_authority)s,
    source_url = %(source_url)s
WHERE chapter_id = %(chapter_id)s::uuid
  AND (citation, title, public_summary, practitioner_guide, verbatim_authority, source_url)
      IS DISTINCT FROM (%(citation)s, %(title)s, %(public_summary)s, %(practitioner_guide)s,
                        %(verbatim_authority)s, %(source_url)s)
"""


def apply_to_postgres_chapters(
    connection: psycopg.Connection[Any], rows: Iterable[ParameterRecord]
) -> int:
    """Rewrite the listed chapters whose text differs from their figure; returns how many.

    Running it again changes nothing.
    """
    changed = 0
    with connection.transaction(), connection.cursor() as cur:
        for chapter_id, columns in chapter_text_updates(rows).items():
            cur.execute(_UPDATE_SQL, {"chapter_id": chapter_id, **columns})
            changed += cur.rowcount
    return changed


__all__ = (
    "FIGURE_CHAPTER_TEXTS",
    "FigureChapterText",
    "apply_to_postgres_chapters",
    "apply_to_seed_chapters",
    "chapter_text_updates",
)
