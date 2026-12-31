"""Maine seed rows resolve to the statute and FNS figures they quote.

Ported from GitHub main. Where the two versions hold different figures, the expected
value here is the one checked against the primary source; docs/maine_source_notes.md
gives each source.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.repository_models import (
    ParameterRecord,
    verify_parameter_against_quote,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
RECORDED = datetime(2026, 12, 5, tzinfo=UTC)


def _param(key: str, dimension: str, as_of: date) -> ParameterRecord:
    resolved = REPO.resolve_parameters("me", as_of, [(key, dimension)], RECORDED)
    return resolved[(key, dimension)]


def test_maine_is_a_state_under_the_federal_baseline() -> None:
    assert REPO.jurisdiction_chain("me") == ["me", "us"]


def test_every_maine_parameter_is_attested_by_its_quote() -> None:
    maine = [p for p in REPO.list_all_parameter_records() if p.jurisdiction_code == "me"]
    assert maine
    for param in maine:
        ok, message = verify_parameter_against_quote(param)
        assert ok, message


def test_maine_snap_gross_limit_is_200_percent_in_both_fiscal_years() -> None:
    for as_of in (date(2026, 3, 1), date(2026, 12, 5)):
        gross = _param("snap_gross_limit_bps", "default", as_of)
        assert (gross.jurisdiction_code, gross.value_int) == ("me", 20000)


def test_maine_snap_chapter_text_matches_its_200_percent_figure() -> None:
    chapter = REPO.get_chapter_by_slug("me-snap-bbce-and-options", date(2026, 12, 5), "me")
    assert chapter is not None
    assert "200%" in chapter.public_summary
    assert "130%" not in chapter.public_summary + chapter.practitioner_guide


def test_maine_heating_allowance_is_the_adopted_fy2026_figure() -> None:
    # 10-144 CMR ch. 301 sec. 999-3, Chart 8 (Rule #244A) and the FNS FY2026 table: $1,096.
    fy26 = _param("hcsua_cents", "default", date(2026, 3, 1))
    assert (fy26.jurisdiction_code, fy26.value_int) == ("me", 109600)


def test_maine_children_limit_is_300_percent_plus_the_5_point_disregard() -> None:
    # 22 M.R.S. sec. 3174-G(1)(B) and the CMS eligibility-levels table give 300%. The seed
    # stores 305%: the CHIP check compares income to this ceiling with no separate 5-point
    # MAGI disregard step, so the ceiling carries it, as the federal adult figure (138%) does.
    for as_of in (date(2026, 3, 1), date(2026, 12, 5)):
        assert _param("chip_child_magi_limit_bps", "default", as_of).value_int == 30500


def _state_eitc_cents(members: list[PersonFact]) -> tuple[int, int]:
    evaluation = MultiProgramEvaluator(REPO).evaluate_all(
        members,
        DwellingAndCaseFacts(
            jurisdiction="me", as_of_date=date(2026, 12, 5), as_of_recorded=RECORDED,
        ),
    )
    by_program = {d.program: d for d in evaluation.results}
    federal = by_program["EITC"].annual_amount_cents
    state = by_program["State Earned Income Tax Credit"].annual_amount_cents
    assert federal is not None and state is not None
    return federal, state


def test_maine_credit_is_50_percent_without_a_qualifying_child() -> None:
    worker = PersonFact(
        person_id="a", age=40, is_primary_applicant=True, monthly_wages_cents=100_000,
        monthly_unearned_income_cents=0, annual_investment_income_cents=0,
    )
    federal, state = _state_eitc_cents([worker])
    assert federal > 0
    assert state == federal * 5000 // 10_000


def test_maine_credit_is_25_percent_with_a_qualifying_child() -> None:
    parent = PersonFact(
        person_id="a", age=35, is_primary_applicant=True, monthly_wages_cents=180_000,
        monthly_unearned_income_cents=0, annual_investment_income_cents=0,
    )
    child = PersonFact(
        person_id="c", age=6, parent_ids=["a"], claimed_as_dependent_by="a",
        monthly_wages_cents=0, monthly_unearned_income_cents=0,
        annual_investment_income_cents=0,
    )
    federal, state = _state_eitc_cents([parent, child])
    assert federal > 0
    assert state == federal * 2500 // 10_000
