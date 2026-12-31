"""Each SNAP categorical eligibility chapter states the gross income limit the rules use.

The 48 chapters (but Maine, corrected by hand in migration 006) said 130% of poverty in their own typed words, while 33 of their figures said 160%,
165%, 185% or 200%. The text now comes from the figure (chapter_text_from_figures), the quotes are
the source's words (migration 030), and the Virgin Islands holds 175% for FY2026 from its own agency
table, and Ohio holds 200% from November 1, 2026 under its Administrative Code (migration 029).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from isolated_postgres import isolated_postgres

from policy_system.read_and_change_rules.chapter_text_from_figures import SNAP_GROSS_LIMIT_CHAPTERS
from policy_system.stored_records.repository import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
SPLITS = MIGRATIONS / "029_snap_gross_income_limits_virgin_islands_and_ohio.sql"
QUOTES = MIGRATIONS / "030_snap_gross_income_limit_quotes_from_the_usda_chart.sql"
DC_PARENTS = MIGRATIONS / "031_dc_medicaid_parent_caretaker_limit_from_january_2026.sql"
REPO = SeedSqlMemoryRepository()
CHAPTERS = {chapter.chapter_id: chapter for chapter, _, end in REPO.chapters if end is None}
CHAPTER_IDS = {chapter_id for chapter_id, _ in SNAP_GROSS_LIMIT_CHAPTERS}


def _gross_rows(chapter_id: str) -> list[tuple[int, date, date | None]]:
    return sorted(
        (param.value_int, eff_from, eff_to)
        for param, eff_from, eff_to, _start, end in REPO.parameters
        if end is None
        and param.chapter_id == chapter_id
        and (param.param_key, param.dimension) == ("snap_gross_limit_bps", "default")
    )


def test_the_list_covers_every_categorical_eligibility_chapter() -> None:
    slugs = {
        c.chapter_id
        for c in CHAPTERS.values()
        if c.slug.endswith("-snap-bbce-and-options") and c.jurisdiction_code != "me"
    }
    assert slugs == CHAPTER_IDS
    assert len(CHAPTER_IDS) == 47


@pytest.mark.parametrize(
    "chapter_id",
    sorted({c.chapter_id for c in CHAPTERS.values() if c.slug.endswith("-snap-bbce-and-options")}),
)
def test_the_chapter_states_only_its_own_gross_limit(chapter_id: str) -> None:
    chapter = CHAPTERS[chapter_id]
    rows = _gross_rows(chapter_id)
    assert rows, chapter.slug
    allowed = {f"{value / 100:g}" for value, _, _ in rows}
    # Nebraska and Arkansas also name their raised limit, from its own figure.
    allowed |= {
        f"{param.value_int / 100:g}"
        for param, _from, _to, _start, end in REPO.parameters
        if end is None
        and param.chapter_id == chapter_id
        and param.param_key == "snap_bbce_conditional_gross_limit_bps"
    }
    for column in (chapter.title, chapter.public_summary, chapter.practitioner_guide):
        assert set(re.findall(r"(\d+(?:\.\d+)?)%", column)) <= allowed, (chapter.slug, column)


@pytest.mark.parametrize(
    ("jurisdiction", "as_of", "expected"),
    [
        ("ak", date(2026, 3, 1), 20000),
        ("hi", date(2026, 3, 1), 20000),
        ("gu", date(2026, 3, 1), 16500),
        ("vi", date(2026, 3, 1), 17500),
        ("vi", date(2026, 10, 1), 20000),
        ("ne", date(2026, 3, 1), 13000),
        ("az", date(2027, 3, 1), 20000),
        ("oh", date(2026, 10, 31), 13000),
        ("oh", date(2026, 11, 1), 20000),
    ],
)
def test_the_gross_limit_on_a_date(jurisdiction: str, as_of: date, expected: int) -> None:
    values = [
        param.value_int
        for param, eff_from, eff_to, _start, end in REPO.parameters
        if end is None
        and param.jurisdiction_code == jurisdiction
        and (param.param_key, param.dimension) == ("snap_gross_limit_bps", "default")
        and eff_from <= as_of
        and (eff_to is None or as_of < eff_to)
    ]
    assert values == [expected]


def test_the_virgin_islands_chapter_names_both_limits_with_their_dates() -> None:
    chapter = next(c for c in CHAPTERS.values() if c.slug == "vi-snap-bbce-and-options")
    assert "175% through September 30, 2026, and 200% from October 1, 2026" in chapter.public_summary
    assert "Maximum Gross Monthly Income 175% of Poverty" in chapter.verbatim_authority


def test_every_gross_limit_row_passes_the_figure_in_quote_check() -> None:
    rows = [
        param
        for param, _f, _t, _start, end in REPO.parameters
        if end is None and param.chapter_id in CHAPTER_IDS and param.param_key == "snap_gross_limit_bps"
    ]
    assert len(rows) == 49
    assert all(verify_parameter_against_quote(param)[0] for param in rows)
    assert not any("categorical eligibility gross monthly income threshold" in p.source_quote for p in rows)


def test_migrations_029_to_031_are_ascii_only() -> None:
    for path in (SPLITS, QUOTES, DC_PARENTS):
        assert path.read_text(encoding="utf-8").isascii(), path.name


def test_postgres_029_to_031_match_the_seed_and_run_twice_without_change() -> None:
    with isolated_postgres(
        "snap-gross-limit-029-030-pg-",
        "PostgreSQL server tools are required for the SNAP gross limit check.",
        port=55475,
    ) as connection:
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        sql = (
            "SELECT jurisdiction_code, lower(effective_period), upper(effective_period), value_int, quote_sha256"
            " FROM parameters WHERE param_key = 'snap_gross_limit_bps' AND dimension = 'default'"
            " AND chapter_id = ANY(%s::uuid[]) AND upper_inf(recorded_period) ORDER BY 1, 2"
        )
        before = connection.execute(sql, (sorted(CHAPTER_IDS),)).fetchall()
        dc_sql = (
            "SELECT lower(effective_period), value_int FROM parameters WHERE jurisdiction_code = 'dc'"
            " AND param_key = 'medicaid_parent_caretaker_magi_bps' AND upper_inf(recorded_period) ORDER BY 1"
        )
        assert connection.execute(dc_sql).fetchall() == [(date(2025, 1, 1), 22100), (date(2026, 1, 1), 13800)]
        for path in (SPLITS, QUOTES, DC_PARENTS):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        assert connection.execute(sql, (sorted(CHAPTER_IDS),)).fetchall() == before
        assert connection.execute(dc_sql).fetchall() == [(date(2025, 1, 1), 22100), (date(2026, 1, 1), 13800)]
        seed = sorted(
            (p.jurisdiction_code, f, t, p.value_int, p.quote_sha256)
            for p, f, t, _s, end in REPO.parameters
            if end is None and p.chapter_id in CHAPTER_IDS
            and (p.param_key, p.dimension) == ("snap_gross_limit_bps", "default")
        )
        assert before == seed


@pytest.mark.parametrize(("as_of", "expected"), [(date(2025, 6, 1), 22100), (date(2026, 1, 1), 13800)])
def test_dc_parent_and_caretaker_medicaid_limit_changes_on_january_1_2026(as_of: date, expected: int) -> None:
    values = [
        param.value_int
        for param, eff_from, eff_to, _start, end in REPO.parameters
        if end is None
        and (param.jurisdiction_code, param.param_key) == ("dc", "medicaid_parent_caretaker_magi_bps")
        and eff_from <= as_of
        and (eff_to is None or as_of < eff_to)
    ]
    assert values == [expected]


def test_the_virgin_islands_200_percent_limit_says_its_start_date_is_not_confirmed() -> None:
    # Migration 042: no agency page gives the date 200 percent began.
    chapter = next(c for c in CHAPTERS.values() if c.slug == "vi-snap-bbce-and-options")
    assert "has not published the date its 200 percent limit began" in chapter.citation
