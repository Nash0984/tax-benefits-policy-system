"""Chapter text that takes its number from the figure the rules use.

A chapter's title and summary used to hold their own typed copy of a figure. When the shared
rules corrected the figure, the page showed two different numbers. Each chapter listed here is
rewritten from its current figure instead: the number, the citation, the quote and the source
address all come from the same row. ``policy-system db-sync`` does this after it loads the
figures, and the seed repository does the same, so the text and the figure change together.

A chapter whose figure differs between periods (for example one amount for FY2026 and another for
FY2027) names each amount with its dates.

Only the chapter row named by ``chapter_id`` is rewritten. A revision published in Studio has
its own id, so an editor's text is never replaced.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import psycopg

    from policy_system.persistence.repository_models import ParameterRecord, PolicyChapterRecord


@dataclass(frozen=True)
class FigureChapterText:
    """One chapter's text. ``{limit}`` is the figure as a percent and ``{bps}`` as basis points,
    each with its dates when the figure differs between periods."""

    chapter_id: str
    param_key: str
    dimension: str
    title: str
    public_summary: str
    practitioner_guide: str
    # More figures of the same chapter the text names: (placeholder, param_key) with the
    # "default" dimension, or (placeholder, param_key, dimension). A percent figure reads as a
    # percent, a cents figure as dollars.
    also: tuple[tuple[str, ...], ...] = ()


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


def _snap_gross_limit(chapter_id: str, name: str) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="snap_gross_limit_bps",
        dimension="default",
        title=f"{name} SNAP Categorical Eligibility and Income Standards",
        public_summary=(
            f"The {name} SNAP gross monthly income limit, as a share of the federal poverty level "
            "(FPL), is {limit}. A household with an elderly or disabled member can qualify under the "
            "regular rules instead, with no gross income limit."
        ),
        practitioner_guide=(
            f"Check gross monthly income against the {name} limit for the date of the case, as a "
            "share of the FPL: {limit} ({bps}). Then apply the federal deductions for that date."
        ),
    )


def _nebraska_snap_gross_limit(chapter_id: str) -> FigureChapterText:
    text = _snap_gross_limit(chapter_id, "Nebraska")
    return FigureChapterText(
        chapter_id=text.chapter_id,
        param_key=text.param_key,
        dimension=text.dimension,
        title=text.title,
        public_summary=text.public_summary.replace(
            "is {limit}.",
            "is {limit}, or {raised_limit} for a household with liquid assets at or under "
            "{asset_limit}.",
        ),
        practitioner_guide=text.practitioner_guide.replace(
            "({bps}).", "({bps}), or {raised_limit} with liquid assets at or under {asset_limit}."
        ),
        also=(
            ("raised_limit", "snap_bbce_conditional_gross_limit_bps"),
            ("asset_limit", "bbce_asset_limit_cents"),
        ),
    )


def _arkansas_snap_gross_limit(chapter_id: str) -> FigureChapterText:
    text = _snap_gross_limit(chapter_id, "Arkansas")
    return FigureChapterText(
        chapter_id=text.chapter_id,
        param_key=text.param_key,
        dimension=text.dimension,
        title=text.title,
        public_summary=text.public_summary.replace(
            "is {limit}. A household with an elderly or disabled member can qualify under the "
            "regular rules instead, with no gross income limit.",
            "is {limit}, or {raised_limit} for a household with an elderly or disabled member. "
            "Either limit applies with resources at or under {asset_limit}, which Arkansas allows "
            "for 12 months in a row once every five years. A household with an elderly or disabled "
            "member can also qualify under the regular rules, with no gross income limit.",
        ),
        practitioner_guide=text.practitioner_guide.replace(
            "({bps}).",
            "({bps}), or {raised_limit} for a household with an elderly or disabled member, "
            "each with resources at or under {asset_limit}.",
        ),
        also=(
            ("raised_limit", "snap_bbce_conditional_gross_limit_bps", "elderly_or_disabled"),
            ("asset_limit", "bbce_asset_limit_cents"),
        ),
    )


# The "SNAP Categorical Eligibility and Income Standards" chapter of each jurisdiction, by chapter id.
# Maine is left out: migration 006 gave its chapter its own corrected text, which states its 200%.
SNAP_GROSS_LIMIT_CHAPTERS: tuple[tuple[str, str], ...] = (
    ("60000000-0000-4000-8000-000000000101", "Alaska"),
    ("60000000-0000-4000-8000-000000000103", "Alabama"),
    ("60000000-0000-4000-8000-000000000105", "Arkansas"),
    ("60000000-0000-4000-8000-000000000108", "Arizona"),
    ("60000000-0000-4000-8000-000000000110", "City of Chicago"),
    ("60000000-0000-4000-8000-000000000112", "Colorado"),
    ("60000000-0000-4000-8000-000000000114", "Cook County"),
    ("60000000-0000-4000-8000-000000000116", "Connecticut"),
    ("60000000-0000-4000-8000-000000000118", "Delaware"),
    ("60000000-0000-4000-8000-000000000120", "Florida"),
    ("60000000-0000-4000-8000-000000000122", "Georgia"),
    ("60000000-0000-4000-8000-000000000124", "Guam"),
    ("60000000-0000-4000-8000-000000000126", "Hawaii"),
    ("60000000-0000-4000-8000-000000000128", "Iowa"),
    ("60000000-0000-4000-8000-000000000130", "Idaho"),
    ("60000000-0000-4000-8000-000000000132", "Illinois"),
    ("60000000-0000-4000-8000-000000000134", "Indiana"),
    ("60000000-0000-4000-8000-000000000136", "Kansas"),
    ("60000000-0000-4000-8000-000000000138", "Kentucky"),
    ("60000000-0000-4000-8000-000000000140", "Louisiana"),
    ("60000000-0000-4000-8000-000000000142", "Massachusetts"),
    ("60000000-0000-4000-8000-000000000144", "Maryland"),
    ("60000000-0000-4000-8000-000000000148", "Michigan"),
    ("60000000-0000-4000-8000-000000000150", "Minnesota"),
    ("60000000-0000-4000-8000-000000000152", "Missouri"),
    ("60000000-0000-4000-8000-000000000155", "Mississippi"),
    ("60000000-0000-4000-8000-000000000157", "Montana"),
    ("60000000-0000-4000-8000-000000000159", "North Carolina"),
    ("60000000-0000-4000-8000-000000000161", "North Dakota"),
    ("60000000-0000-4000-8000-000000000163", "Nebraska"),
    ("60000000-0000-4000-8000-000000000165", "New Hampshire"),
    ("60000000-0000-4000-8000-000000000167", "New Jersey"),
    ("60000000-0000-4000-8000-000000000169", "Nevada"),
    ("60000000-0000-4000-8000-000000000171", "Ohio"),
    ("60000000-0000-4000-8000-000000000173", "Oklahoma"),
    ("60000000-0000-4000-8000-000000000175", "Oregon"),
    ("60000000-0000-4000-8000-000000000177", "Rhode Island"),
    ("60000000-0000-4000-8000-000000000179", "South Carolina"),
    ("60000000-0000-4000-8000-000000000181", "South Dakota"),
    ("60000000-0000-4000-8000-000000000183", "Tennessee"),
    ("60000000-0000-4000-8000-000000000185", "Utah"),
    ("60000000-0000-4000-8000-000000000187", "Virgin Islands"),
    ("60000000-0000-4000-8000-000000000189", "Vermont"),
    ("60000000-0000-4000-8000-000000000191", "Washington"),
    ("60000000-0000-4000-8000-000000000193", "Wisconsin"),
    ("60000000-0000-4000-8000-000000000195", "West Virginia"),
    ("60000000-0000-4000-8000-000000000197", "Wyoming"),
)

FIGURE_CHAPTER_TEXTS: tuple[FigureChapterText, ...] = (
    _pennsylvania_chip("20000000-0000-4000-8000-000000000007", 2027),
    _pennsylvania_chip("21000000-0000-4000-8000-000000000007", 2026),
    *(
        _nebraska_snap_gross_limit(chapter_id)
        if name == "Nebraska"
        else _arkansas_snap_gross_limit(chapter_id)
        if name == "Arkansas"
        else _snap_gross_limit(chapter_id, name)
        for chapter_id, name in SNAP_GROSS_LIMIT_CHAPTERS
    ),
)


def _percent(value: int) -> str:
    return f"{value / 100:g}%"


def _dollars(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _long_date(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def _with_dates(rows: Sequence[ParameterRecord], form: Callable[[int], str]) -> str:
    """The figure in ``form``; when the rows hold different figures, each with its dates."""
    if len({row.value_int for row in rows}) == 1:
        return form(rows[0].value_int)
    parts = []
    for index, row in enumerate(rows):
        last_day = row.effective_to - timedelta(days=1) if row.effective_to else None
        if index == 0 and last_day:
            parts.append(f"{form(row.value_int)} through {_long_date(last_day)}")
        elif last_day and index < len(rows) - 1:
            parts.append(
                f"{form(row.value_int)} from {_long_date(row.effective_from)} "
                f"through {_long_date(last_day)}"
            )
        else:
            parts.append(f"{form(row.value_int)} from {_long_date(row.effective_from)}")
    return ", and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else parts[0]


def _distinct(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def chapter_text_updates(
    rows: Iterable[ParameterRecord], texts: Sequence[FigureChapterText] = FIGURE_CHAPTER_TEXTS
) -> dict[str, dict[str, str]]:
    """The text columns each listed chapter should hold, from the current rows, by chapter id."""
    by_figure: dict[tuple[str, str, str], list[ParameterRecord]] = {}
    for row in rows:
        by_figure.setdefault((row.chapter_id, row.param_key, row.dimension), []).append(row)
    updates: dict[str, dict[str, str]] = {}
    for text in texts:
        found = sorted(
            by_figure.get((text.chapter_id, text.param_key, text.dimension), []),
            key=lambda row: row.effective_from,
        )
        if not found:
            continue
        if any(row.unit != "bps" for row in found):
            raise ValueError(f"{text.param_key}: chapter text needs a bps figure")
        number = {
            "limit": _with_dates(found, _percent),
            "bps": _with_dates(found, lambda value: f"{value} bps"),
        }
        for placeholder, key, *dimension in text.also:
            more = sorted(
                by_figure.get((text.chapter_id, key, dimension[0] if dimension else "default"), []),
                key=lambda row: row.effective_from,
            )
            if not more:
                continue
            number[placeholder] = _with_dates(more, _percent if more[0].unit == "bps" else _dollars)
        if any(placeholder not in number for placeholder, *_ in text.also):
            continue
        updates[text.chapter_id] = {
            "citation": "; ".join(_distinct(row.citation for row in found)),
            "title": text.title.format(**number),
            "public_summary": text.public_summary.format(**number),
            "practitioner_guide": text.practitioner_guide.format(**number),
            "verbatim_authority": " / ".join(_distinct(row.source_quote for row in found)),
            "source_url": found[-1].source_url,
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
    "SNAP_GROSS_LIMIT_CHAPTERS",
    "FigureChapterText",
    "apply_to_postgres_chapters",
    "apply_to_seed_chapters",
    "chapter_text_updates",
)
