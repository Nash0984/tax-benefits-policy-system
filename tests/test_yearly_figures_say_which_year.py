"""Pages and results say which year's amount a yearly figure uses, when it may be out of date.

Many figures change every year by law, yet about 1,750 of them hold one amount for several
years because only one year's source was found. Until each has its own year, a result or page
dated after the year its source covers says which year's amount it uses and that the current one
is not confirmed (rules/figure_years.py). Every dollar figure is placed in one of three groups:
yearly by law, changed by a legislature or agency, or fixed.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.figure_years import (
    CHANGED_BY_LEGISLATURE_OR_AGENCY,
    FIXED,
    ONE_YEAR_DAYS,
    YEARLY_BY_LAW,
    figure_year_note,
    held_for_several_years,
    source_year,
)
from policy_system.stored_records.repository_models import ParameterRecord
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
CURRENT = [row for row, _, _, _, end in REPO.parameters if end is None]
# Figures recorded after this change must carry their own year.
THIS_CHANGE = date(2026, 12, 26)


def test_every_dollar_figure_is_in_exactly_one_group() -> None:
    groups = (set(YEARLY_BY_LAW), set(CHANGED_BY_LEGISLATURE_OR_AGENCY), set(FIXED))
    keys = {row.param_key for row in CURRENT if row.unit == "cents"}
    assert sorted(key for key in keys if sum(key in group for group in groups) != 1) == []


def test_no_yearly_figure_is_stored_without_an_end_date() -> None:
    assert [
        (row.jurisdiction_code, row.param_key, row.dimension)
        for row in CURRENT
        if row.param_key in YEARLY_BY_LAW and row.effective_to is None
    ] == []


def test_a_yearly_figure_recorded_from_now_on_covers_one_year_and_names_it() -> None:
    late = [
        row for row in CURRENT if row.param_key in YEARLY_BY_LAW and row.checked_date > THIS_CHANGE
    ]
    assert [
        (row.jurisdiction_code, row.param_key, row.dimension, row.effective_from)
        for row in late
        if held_for_several_years(row) or source_year(row) is None
    ] == []


def _yearly_row(citation: str, quote: str) -> ParameterRecord:
    row = next(
        r
        for r in CURRENT
        if r.param_key in YEARLY_BY_LAW and held_for_several_years(r)
    )
    # Named as the state median income so each test reads one plain name.
    return row.model_copy(
        update={
            "param_key": "smi_100_annual_cents",
            "citation": citation,
            "source_quote": quote,
            "source_url": "https://www.acf.hhs.gov/",
        }
    )


@pytest.mark.parametrize(
    ("citation", "quote", "year", "last_day"),
    [
        (
            "IRS Rev. Proc. 2025-32",
            "For tax year 2026, the amount is $1,000.",
            "2026",
            date(2026, 12, 31),
        ),
        ("USDA FNS FY 2027 SNAP COLA Memo", "The limit is $3,000.", "FY2027", date(2027, 9, 30)),
        ("Ala. Code sec. 40-18-5", "The deduction is $2,500.", None, None),
    ],
)
def test_the_year_comes_from_the_sources_own_words(
    citation: str, quote: str, year: str | None, last_day: date | None
) -> None:
    found = source_year(_yearly_row(citation, quote))
    assert ((found.label, found.last_day) if found else (None, None)) == (year, last_day)


def test_a_page_dated_after_the_source_year_says_which_year_it_uses() -> None:
    row = _yearly_row("CMS 2025 Medicare Savings Programs notice", "The limit is $9,660.")
    assert figure_year_note(row, date(2025, 12, 31)) is None
    note = figure_year_note(row, date(2026, 3, 1))
    assert note == (
        "This uses the 2025 amount of the state median income. "
        "The amount for 2026 is not confirmed."
    )


def test_a_page_dated_before_the_source_year_says_a_later_years_amount_is_used() -> None:
    row = _yearly_row(
        "CMS Informational Bulletin, November 24, 2026",
        "Effective January 1, 2027, the resource standards for single and married QMBs, SLMBs, "
        "and QIs will be, respectively, $10,320 and $15,470.",
    )
    assert figure_year_note(row, date(2027, 6, 1)) is None
    assert figure_year_note(row, date(2026, 3, 1)) == (
        "This uses the 2027 amount of the state median income. "
        "The amount for 2026 is not confirmed."
    )


def test_a_fiscal_year_source_names_the_current_fiscal_year() -> None:
    row = _yearly_row("USDA FNS SNAP Standard Utility Allowances Table FY26", "FY2026 HCSUA $512.")
    assert figure_year_note(row, date(2026, 12, 5)) == (
        "This uses the FY2026 amount of the state median income. "
        "The amount for FY2027 is not confirmed."
    )


def test_a_utility_allowance_with_no_fy2027_amount_says_so() -> None:
    # Guam's agency has published no FY2027 utility allowances (migration 033).
    guam = next(
        r
        for r in CURRENT
        if (r.jurisdiction_code, r.param_key) == ("gu", "tua_cents") and held_for_several_years(r)
    )
    note = figure_year_note(guam, date(2026, 12, 5))
    assert note is not None and "The amount for FY2027 is not confirmed." in note


def test_a_source_with_no_year_gives_the_date_it_was_checked() -> None:
    row = _yearly_row("42 U.S.C. sec. 1396d(p)(1)(C)", "The limit is $10,320.").model_copy(
        update={"checked_date": date(2026, 12, 8)}
    )
    assert figure_year_note(row, date(2026, 12, 31)) is None
    assert "last checked on December 8, 2026" in (figure_year_note(row, date(2027, 2, 1)) or "")


def test_figures_with_their_own_year_and_other_groups_get_no_note() -> None:
    dated = next(
        r
        for r in CURRENT
        if r.param_key in YEARLY_BY_LAW
        and not held_for_several_years(r)
        and r.effective_to is not None
        and r.effective_to > date(2026, 12, 26)
    )
    assert figure_year_note(dated, dated.effective_to - timedelta(days=1)) is None
    fixed = next(r for r in CURRENT if r.param_key in FIXED)
    assert figure_year_note(fixed, date(2030, 1, 1)) is None
    assert ONE_YEAR_DAYS == 400


def test_the_result_card_and_the_chapter_page_show_the_note() -> None:
    service = PolicyService(REPO)
    app, _ = create_app_and_mcp(lambda: service)
    client = TestClient(app)
    body = {
        "audience": "public",
        "members": [
            {
                "person_id": "p1",
                "age": 70,
                "is_primary_applicant": True,
                "is_elderly_or_disabled": True,
                "monthly_wages_cents": 0,
                "monthly_unearned_income_cents": 120_000,
            },
        ],
        "case": {
            "jurisdiction": "pa",
            "as_of_date": "2027-02-01",
            "as_of_recorded": datetime(2026, 12, 27, tzinfo=UTC).isoformat(),
            "monthly_rent_or_mortgage_cents": 50_000,
            "has_heating_cooling_or_liheap_gt_20": True,
            "countable_resources_cents": 100_000,
        },
    }
    response = client.post("/api/v1/evaluate", json=body)
    assert response.status_code == 200, response.text
    cards = {card["program"]: card for card in response.json()["program_cards"]}
    snap = cards["SNAP"]
    assert any("standard medical deduction" in note for note in snap["figure_year_notes"])
    assert "The amount for FY2027 is not confirmed." in snap["explanation"]
    # Migration 035 gave the Medicare Savings resource limit its 2027 amount, so no note.
    msp = cards["Medicare Savings Programs"]
    assert not any("resource limit" in note for note in msp["figure_year_notes"])
