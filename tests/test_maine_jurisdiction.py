"""Maine seed rows resolve to the statute and FNS figures they quote."""
from __future__ import annotations

from datetime import UTC, date, datetime

from policy_system.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.repository import verify_parameter_against_quote
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.units import PersonFact

REPO = SeedSqlMemoryRepository()
RECORDED = datetime(2026, 12, 5, tzinfo=UTC)


def _param(key: str, dimension: str, as_of: date):
    resolved = REPO.resolve_parameters(
        jurisdiction="me", as_of=as_of, keys_and_dimensions=[(key, dimension)],
        as_of_recorded=RECORDED,
    )
    return resolved[(key, dimension)]


def test_maine_is_a_state_under_the_federal_baseline() -> None:
    assert REPO.jurisdiction_chain("me") == ["me", "us"]


def test_every_maine_parameter_is_attested_by_its_quote() -> None:
    maine = [p for p in REPO.list_parameter_versions() if p.jurisdiction_code == "me"]
    assert maine
    for param in maine:
        ok, message = verify_parameter_against_quote(param)
        assert ok, message


def test_maine_snap_gross_limit_is_200_percent_in_both_fiscal_years() -> None:
    for as_of in (date(2026, 3, 1), date(2026, 12, 5)):
        gross = _param("snap_gross_limit_bps", "default", as_of)
        assert (gross.jurisdiction_code, gross.value_int) == ("me", 20000)
    earlier = REPO.resolve_parameters(
        jurisdiction="me", as_of=date(2025, 3, 1),
        keys_and_dimensions=[("snap_gross_limit_bps", "default")], as_of_recorded=RECORDED,
    )
    assert ("snap_gross_limit_bps", "default") not in earlier


def test_maine_heating_allowance_is_the_adopted_fy2026_figure_only() -> None:
    fy26 = _param("hcsua_cents", "default", date(2026, 3, 1))
    assert (fy26.jurisdiction_code, fy26.value_int) == ("me", 109600)
    # FFY 2027 ($1,183) is only in proposed Rule #248P, so it stays on the federal default.
    assert _param("hcsua_cents", "default", date(2026, 12, 5)).jurisdiction_code == "us"


def test_maine_children_limit_is_300_percent_in_both_fiscal_years() -> None:
    for as_of in (date(2026, 3, 1), date(2026, 12, 5)):
        assert _param("chip_child_magi_limit_bps", "default", as_of).value_int == 30000


def _state_eitc_cents(members: list[PersonFact]) -> tuple[int, int]:
    evaluation = MultiProgramEvaluator(REPO).evaluate_all(
        members,
        DwellingAndCaseFacts(
            jurisdiction="me", as_of_date=date(2026, 12, 5), as_of_recorded=RECORDED,
        ),
    )
    by_program = {d.program: d for d in evaluation.results}
    return (
        by_program["EITC"].annual_amount_cents,
        by_program["State Earned Income Tax Credit"].annual_amount_cents,
    )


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
        person_id="c", age=6, parent_ids=["a"], claimed_as_dependent_by="a", monthly_wages_cents=0,
        monthly_unearned_income_cents=0, annual_investment_income_cents=0,
    )
    federal, state = _state_eitc_cents([parent, child])
    assert federal > 0
    assert state == federal * 2500 // 10_000
