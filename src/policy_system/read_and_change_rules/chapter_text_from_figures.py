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

    from policy_system.stored_records.repository_models import ParameterRecord, PolicyChapterRecord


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
            "Apply the {limit} FPL ({bps}) MAGI limit for Pennsylvania low-cost CHIP screening."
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

def _california_chip(chapter_id: str, fiscal_year: int) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="chip_child_magi_limit_bps",
        dimension="default",
        title=(
            "California Medi-Cal / CCHIP Children's Ceiling "
            f"({{limit}} FPL statewide; {{cchip_limit}} CCHIP, FY{fiscal_year} Period)"
        ),
        public_summary=(
            "California covers children under age 19 through Medi-Cal up to {limit} FPL statewide "
            "and through the County Children's Health Initiative Program (CCHIP) up to "
            "{cchip_limit} FPL in San Francisco, San Mateo, and Santa Clara counties."
        ),
        practitioner_guide=(
            "Apply the {limit} FPL ({bps}) statewide children's MAGI ceiling in California, "
            "or {cchip_limit} FPL for CCHIP in San Francisco (06075), San Mateo (06081), and "
            "Santa Clara (06085) counties."
        ),
        also=(("cchip_limit", "chip_child_magi_limit_bps", "county_fips:06075"),),
    )


def _pfml_schedule(chapter_id: str, name: str) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="pfml_max_weekly_benefit_cents",
        dimension="default",
        title=f"{name} Paid Family and Medical Leave / State TDI Statutory Benefit Schedule",
        public_summary=(
            f"{name} operates mandatory paid leave / TDI replacing up to {{replacement}} of wages "
            "(capped at {limit}/week for up to {max_weeks} weeks)."
        ),
        practitioner_guide=(
            "Models statutory weekly wage replacement during qualifying caregiving, bonding, or "
            "medical disability leave (maximum {limit}/week, up to {replacement} replacement, "
            "{max_weeks} weeks)."
        ),
        also=(
            ("replacement", "pfml_replacement_rate_bps"),
            ("max_weeks", "pfml_max_weeks"),
        ),
    )


def _ui_schedule(chapter_id: str, name: str) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="ui_max_wba_cents",
        dimension="default",
        title=f"{name} Unemployment Insurance Maximum Weekly Benefit, Duration, and Wage Base",
        public_summary=(
            f"The most {name} Unemployment Insurance pays a week is {{limit}}. It pays for up to "
            "{max_weeks} weeks. Employers pay unemployment tax on the first {wage_base} of each "
            "worker's wages in a year."
        ),
        practitioner_guide=(
            "Use the weekly maximum for the date of the case: {limit}. UI benefits count as "
            "unearned income across SNAP, TANF, LIHEAP, and MAGI tax/Medicaid calculations."
        ),
        also=(
            ("max_weeks", "ui_max_weeks"),
            ("wage_base", "ui_taxable_wage_base_cents"),
        ),
    )


def _ui_base_period(chapter_id: str, code: str) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="ui_min_base_period_wages_cents",
        dimension="default",
        title=f"{code} Unemployment Insurance 4-Quarter Base-Period Formula",
        public_summary=(
            f"Governs {code} UI high-quarter divisor ({{divisor}}), minimum base-period wages "
            "({limit}), and multi-quarter distribution test."
        ),
        practitioner_guide=(
            f"Apply {code} high-quarter divisor {{divisor}} and {{limit}} monetary threshold "
            "across regular or alternate base-period quarters."
        ),
        also=(("divisor", "ui_high_quarter_divisor"),),
    )


def _pfml_base_period(chapter_id: str, code: str) -> FigureChapterText:
    return FigureChapterText(
        chapter_id=chapter_id,
        param_key="pfml_min_base_period_wages_cents",
        dimension="default",
        title=f"{code} Paid Family and Medical Leave / TDI Base-Period Monetary Floor",
        public_summary=(
            f"Specifies {code}'s minimum 4-quarter base-period covered earnings ({{limit}}) for "
            "PFML/TDI benefits."
        ),
        practitioner_guide=(
            "Verify regular or alternate 4-quarter base-period wages >= {limit} and qualifying "
            "leave event."
        ),
    )


PFML_SCHEDULE_CHAPTERS: tuple[tuple[str, str], ...] = (
    ("8de6187d-d1ee-5e6e-8717-90fac1fdea2b", "California"),
    ("f02e20cd-a8c6-51b7-a1da-19bb571d5f87", "Colorado"),
    ("e5c62d77-cf8b-5c26-8c2f-63fcc2d46453", "Connecticut"),
    ("7088d19b-76ac-5a73-af3f-ec68b7817bf6", "District of Columbia"),
    ("407e1686-dc81-50a6-a5f7-9f5779f6f955", "Hawaii"),
    ("24b3a38b-302f-556c-99cb-afd5b157e935", "Maine"),
    ("6c0ece42-8e4f-5d30-b4d6-e793b089f234", "Massachusetts"),
    ("4bbec4e6-e578-5e3f-a7dc-f1a4bf7cd9f6", "Minnesota"),
    ("29124843-cc10-5ac0-a157-2ee3febf110f", "New Jersey"),
    ("b4ea9fe0-3e5e-5269-a85d-ccc1c9f52ba3", "New York"),
    ("4d3a812e-a161-59f5-978a-3dfa41e9ebdc", "Rhode Island"),
    ("f781c937-ff3b-593c-93da-4acc53e74a61", "Washington"),
)

UI_SCHEDULE_CHAPTERS: tuple[tuple[str, str], ...] = (
    ("ad3a5339-f52c-5f9f-aabc-f678adbc09bc", "Alabama"),
    ("4535b910-b626-5b11-a138-5d15c2e78110", "Alaska"),
    ("de7cb000-04a4-545e-85c5-ce4abfe3cee9", "Arizona"),
    ("0f971667-34e0-52dc-bf0f-b3da22d81f89", "Arkansas"),
    ("49c2c79c-25c2-53e3-8db1-e856cb4f0a32", "California"),
    ("54ad2c34-308c-5eec-8f06-c85694b867ec", "Colorado"),
    ("dcd8316e-8c14-5663-b67e-a33fe0eea430", "Connecticut"),
    ("bc80b1d8-767d-572f-b5c6-c1dc8481f301", "Delaware"),
    ("0f680539-9a06-532f-8de5-64bc753b3e4f", "District of Columbia"),
    ("4d43fcb9-b56b-5925-8d49-3704a52f9584", "Florida"),
    ("8234cef3-3e27-5cd2-8c19-3d6145eb30ae", "Georgia"),
    ("ebf43e79-2cfa-54b1-a5e5-240088fac28b", "Hawaii"),
    ("7f4c070a-c957-5c59-be6e-2865be2faf7b", "Idaho"),
    ("50f943eb-6134-5a5a-bf5e-62d0a1939875", "Illinois"),
    ("e61981df-a994-5f83-a07a-133166f3cf69", "Indiana"),
    ("e0708ed5-60be-5e45-ba08-b99c618fb55f", "Iowa"),
    ("a54edcdd-f5d2-52e4-b4b4-7b49d2df883f", "Kansas"),
    ("3c9a35af-9720-5c42-aacd-67b3d7ba149d", "Kentucky"),
    ("af2fee0a-bd10-54e2-81b8-fdbcd1eb9c2a", "Louisiana"),
    ("a2ebecd2-c9a3-5dec-97a8-0e8b331a60d3", "Maine"),
    ("9ec35016-f4f6-565e-950c-4316213904cf", "Maryland"),
    ("af1cde05-3ce5-5590-9fea-0dfdfd3734fc", "Massachusetts"),
    ("879c2e04-4775-5769-8f0c-1ede44fcefa5", "Michigan"),
    ("2d33b542-203e-5fd5-ab8c-74f3913f4e26", "Minnesota"),
    ("6368bba3-b46c-5ffd-9931-eeba2116aa6f", "Mississippi"),
    ("2c17a5a1-0fa1-5489-8aa0-fd3ce8126d90", "Missouri"),
    ("5700a2e9-4d15-5e7a-a131-5b6b2327da94", "Montana"),
    ("07bf4e58-771f-581a-a750-c28eeaceab45", "Nebraska"),
    ("310c1feb-3bf2-555c-ae1a-5a8d2f724729", "Nevada"),
    ("47cd43db-3394-5b60-8723-d0bbb1a9feec", "New Hampshire"),
    ("ec9d4427-b1ad-5872-a13a-119fb704c681", "New Jersey"),
    ("af607588-e8f9-54ec-9191-8e89fe7c0cc6", "New Mexico"),
    ("d1e4e236-1faa-5168-8326-2c9c71124771", "New York"),
    ("8757208b-501a-59d0-b915-cc175fe78270", "North Carolina"),
    ("19c8cc14-8e33-5d96-98b2-2b63e3da51e0", "North Dakota"),
    ("821a1b2a-0723-5ced-9685-f063163c399d", "Ohio"),
    ("c3d2fff2-f0fb-5828-aa37-b3449ba72e11", "Oklahoma"),
    ("e81498f5-9f3a-530a-888a-15986471a2f6", "Oregon"),
    ("9cc4c6ae-614e-5166-8960-5686eb4a87e4", "Pennsylvania"),
    ("5f856523-7a41-573a-a161-7c6075605670", "Rhode Island"),
    ("baad9457-1810-5e4b-8210-bb20c5b62c2f", "South Carolina"),
    ("df4821d0-a0a7-5112-bb91-3c68d64043e6", "South Dakota"),
    ("e28c778b-d7e9-5d78-9781-bc1135410271", "Tennessee"),
    ("30e883d0-cf90-5e5b-a50b-ef585e07a2b9", "Texas"),
    ("91fb4320-3afa-550a-844a-344b764215f7", "Utah"),
    ("59d7db2a-ba91-5e36-9d89-1f1ad4ecc2ba", "Vermont"),
    ("cb5c6317-0431-5e7c-b6ad-8cc33fc1eb21", "Virginia"),
    ("70240184-1de3-5a10-917c-6c6c7d85c820", "Washington"),
    ("a1fc673b-0b1e-5ec3-a27a-f85d5d0bb529", "West Virginia"),
    ("2b57d7bb-c0cf-5446-9864-f7cb50b3fe6e", "Wisconsin"),
    ("376ca595-254e-53cb-a37b-68e34aedc819", "Wyoming"),
    ("ad777b8a-a4b2-5f76-8e97-c44aa50e49e7", "Puerto Rico"),
    ("ba57339e-9b8d-589f-928c-df1fa572f770", "U.S. Virgin Islands"),
)

UI_BASE_PERIOD_CHAPTERS: tuple[tuple[str, str], ...] = (
    ("4f11f47c-187d-5a88-95f8-8347263cd4c6", "PA"),
    ("8d135587-c9fe-569f-bf94-9672818b9d43", "NY"),
    ("fe800a30-8b77-595c-9cca-152e52eb543f", "NJ"),
)

PFML_BASE_PERIOD_CHAPTERS: tuple[tuple[str, str], ...] = (
    ("6840f4d0-ef89-570d-b005-72a6e50248a4", "ME"),
    ("868c2c08-016f-5f78-ac49-41926d870768", "MN"),
    ("39a80b42-1f7e-5f2e-bc8c-64637f6c754a", "NJ"),
    ("54cc113b-c17d-567c-8da8-4b2e7052a27c", "RI"),
)

FIGURE_CHAPTER_TEXTS: tuple[FigureChapterText, ...] = (
    _pennsylvania_chip("20000000-0000-4000-8000-000000000007", 2027),
    _pennsylvania_chip("21000000-0000-4000-8000-000000000007", 2026),
    _california_chip("20000000-0000-4000-8000-000000000012", 2027),
    _california_chip("21000000-0000-4000-8000-000000000012", 2026),
    *(
        _nebraska_snap_gross_limit(chapter_id)
        if name == "Nebraska"
        else _arkansas_snap_gross_limit(chapter_id)
        if name == "Arkansas"
        else _snap_gross_limit(chapter_id, name)
        for chapter_id, name in SNAP_GROSS_LIMIT_CHAPTERS
    ),
    *(_pfml_schedule(chapter_id, name) for chapter_id, name in PFML_SCHEDULE_CHAPTERS),
    *(_ui_schedule(chapter_id, name) for chapter_id, name in UI_SCHEDULE_CHAPTERS),
    *(_ui_base_period(chapter_id, code) for chapter_id, code in UI_BASE_PERIOD_CHAPTERS),
    *(_pfml_base_period(chapter_id, code) for chapter_id, code in PFML_BASE_PERIOD_CHAPTERS),
)


def _percent(value: int) -> str:
    return f"{value / 100:g}%"


def _dollars(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _format_unit(unit: str) -> Callable[[int], str]:
    if unit == "bps":
        return _percent
    if unit == "cents":
        return _dollars
    return str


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
    by_jur_figure: dict[tuple[str, str, str], list[ParameterRecord]] = {}
    for row in rows:
        by_figure.setdefault((row.chapter_id, row.param_key, row.dimension), []).append(row)
        by_jur_figure.setdefault(
            (row.jurisdiction_code, row.param_key, row.dimension), []
        ).append(row)
    updates: dict[str, dict[str, str]] = {}
    for text in texts:
        found = sorted(
            by_figure.get((text.chapter_id, text.param_key, text.dimension), []),
            key=lambda row: row.effective_from,
        )
        if not found:
            continue
        unit = found[0].unit
        if any(row.unit != unit for row in found):
            raise ValueError(f"{text.param_key}: chapter text needs a single unit")
        number: dict[str, str] = {"limit": _with_dates(found, _format_unit(unit))}
        if unit == "bps":
            number["bps"] = _with_dates(found, lambda value: f"{value} bps")
        for placeholder, key, *dimension in text.also:
            dim = dimension[0] if dimension else "default"
            more = sorted(
                by_figure.get((text.chapter_id, key, dim), []),
                key=lambda row: row.effective_from,
            )
            if not more:
                jur = found[0].jurisdiction_code
                start = found[0].effective_from
                end = found[-1].effective_to
                more = sorted(
                    [
                        r
                        for r in by_jur_figure.get((jur, key, dim), [])
                        if (end is None or r.effective_from < end)
                        and (r.effective_to is None or r.effective_to > start)
                    ],
                    key=lambda row: row.effective_from,
                )
            if not more:
                continue
            number[placeholder] = _with_dates(more, _format_unit(more[0].unit))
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
