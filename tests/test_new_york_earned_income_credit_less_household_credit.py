"""New York's earned income credit is reduced by the household credit, up to the state tax.

Form IT-215 line 12 is 30% of the federal credit; line 15 takes the smaller of the New York State
tax (Worksheet B) and the New York State household credit (Form IT-201, line 40); line 16, the
allowable credit, subtracts line 15 from line 12 (N.Y. Tax Law sec. 606(b) and (d)). The
Navigator paid the full 30%. Migration 034 holds household credit tables 1 and 2 from the IT-201-I.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.new_york_earned_income_credit_ir import (
    nys_household_credit_rows,
)
from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
ON = date(2026, 11, 27)


@pytest.mark.parametrize(
    ("status", "dependents", "agi_dollars", "credit"),
    [
        ("single", 0, 4_000, 7_500),
        ("single", 0, 26_000, 2_000),
        ("single", 0, 28_001, 0),
        ("head_of_household", 2, 24_000, 7_000),
        ("head_of_household", 2, 31_000, 3_000),
        ("married_filing_jointly", 7, 10_000, 15_000 + 2 * 1_500),
        ("head_of_household", 1, 32_001, 0),
    ],
)
def test_the_household_credit_comes_from_the_it201_tables(
    status: str, dependents: int, agi_dollars: int, credit: int
) -> None:
    rows = nys_household_credit_rows(REPO, "ny", ON, status, dependents)  # type: ignore[arg-type]
    found = next((amount for upper, amount in rows if agi_dollars * 100 <= upper), 0)
    assert found == credit


def test_every_household_credit_row_holds_its_quote() -> None:
    rows = [r for r, _, _, _, end in REPO.parameters if end is None and r.param_key == "nys_household_credit_cents"]
    assert len(rows) == 210
    assert all(verify_parameter_against_quote(r)[0] for r in rows)


def _state_eitc(wages: int, children: int, jurisdiction: str = "nyc"):  # type: ignore[no-untyped-def]
    members = [PersonFact(person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=wages,
                          monthly_unearned_income_cents=0)]
    members += [
        PersonFact(person_id=f"c{i}", age=6 + i, parent_ids=["p1"], claimed_as_dependent_by="p1",
                   monthly_wages_cents=0, monthly_unearned_income_cents=0)
        for i in range(children)
    ]
    case = DwellingAndCaseFacts(jurisdiction=jurisdiction, as_of_date=ON, federal_income_tax_liability_cents=0)
    results = MultiProgramEvaluator(REPO).evaluate_all(members, case).results
    det = next(r for r in results if r.program == "State Earned Income Tax Credit")
    return {line.step: line.amount_cents for line in det.worksheet}


def test_the_credit_is_30_percent_less_the_household_credit() -> None:
    # $24,000 head of household with 2 children: 30% of $7,288 is $2,186.40, and the household
    # credit for 3 people at $22,000 to $25,000 is $70, less than the state tax.
    steps = _state_eitc(200_000, 2)
    assert steps["nys_eitc_before_household_credit"] == 218_640
    assert steps["nys_household_credit"] == 7_000
    assert steps["nys_eitc"] == 211_640


def test_a_household_with_no_state_tax_keeps_the_full_30_percent() -> None:
    # $9,000 with 2 children owes no New York tax, so line 15 is $0 though the household credit
    # is $105.
    steps = _state_eitc(75_000, 2, "ny")
    assert steps["nys_household_credit"] > 0
    assert steps["state_eitc"] == steps["nys_eitc_before_household_credit"]
