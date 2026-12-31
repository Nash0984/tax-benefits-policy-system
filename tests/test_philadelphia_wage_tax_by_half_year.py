"""Philadelphia's wage tax rate changes each July 1, so a tax year is taxed half at each rate.

The City's Wage Tax page lists "July 1, 2026: 3.735%" and "July 1, 2025: 3.74%" for residents.
The refund worked out the tax withheld with the rate on the date of the case for the whole year,
so a case dated in July 2026 taxed all of 2026 at 3.735%. Wages paid evenly through tax year
2026 are taxed 3.74% to June 30 and 3.735% from July 1.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.evaluator_params import (
    phl_wage_tax_withheld_cents,
    resolve_phl_wage_tax_year_rates_ppm,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_programs_tax import build_phl_wage_tax_refund_rule_ir
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


@pytest.mark.parametrize(
    ("on", "rates"),
    [
        (date(2026, 3, 1), (37_400, 37_350)),
        (date(2026, 11, 27), (37_400, 37_350)),
        (date(2025, 8, 1), (37_500, 37_400)),
    ],
)
def test_each_half_of_the_tax_year_has_its_rate(on: date, rates: tuple[int, int]) -> None:
    found = resolve_phl_wage_tax_year_rates_ppm(REPO, on, "resident")
    assert found is not None and found[:2] == rates


def test_even_wages_are_taxed_half_at_each_rate() -> None:
    assert phl_wage_tax_withheld_cents(2_160_000, 37_400, 37_350) == 80_730
    assert phl_wage_tax_withheld_cents(2_160_000, 37_350, 37_350) == 80_676


def _refund_case(on: date):  # type: ignore[no-untyped-def]
    members = [
        PersonFact(person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=180_000,
                   monthly_unearned_income_cents=0),
        *[
            PersonFact(person_id=f"c{i}", age=6 + i, parent_ids=["p1"], claimed_as_dependent_by="p1",
                       monthly_wages_cents=0, monthly_unearned_income_cents=0)
            for i in (1, 2)
        ],
    ]
    case = DwellingAndCaseFacts(jurisdiction="phl", as_of_date=on, is_phl_resident=True)
    results = MultiProgramEvaluator(REPO).evaluate_all(members, case).results
    return next(r for r in results if r.program == "Philadelphia Wage Tax Refund")


def test_the_screener_and_the_rule_map_agree_on_tax_year_2026() -> None:
    refund = _refund_case(date(2026, 7, 15))
    withheld = {line.step: line.amount_cents for line in refund.worksheet}["phl_wage_tax_withheld"]
    assert withheld == 80_730
    spec, values = build_phl_wage_tax_refund_rule_ir(REPO, "phl", date(2026, 7, 15), "head_of_household", 2)
    out = evaluate_concrete(spec, values, {"annual_phl_wages_cents": 2_160_000, "sp_eligibility_income_cents": 2_160_000})
    assert {line.step: line.amount_cents for line in out.worksheet}["phl_withheld_wage_tax"] == 80_730
