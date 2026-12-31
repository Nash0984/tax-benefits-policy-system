"""CHIP covers only children whose income is above their Medicaid limit.

A child found eligible or potentially eligible for Medicaid is not a targeted low-income child
(42 CFR 457.310(b)(2)(i)), so CHIP covers children above the Medicaid limit for their age and
within the CHIP limit. The screener counted every child under the CHIP limit as CHIP eligible,
including children who qualify for Children's Medicaid.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.evaluator_params import resolve_scaled_fpl_monthly_cents
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
ON = date(2026, 11, 27)


def _chip(jurisdiction: str, wages: int, child_age: int):  # type: ignore[no-untyped-def]
    members = [
        PersonFact(person_id="p1", age=35, is_primary_applicant=True, monthly_wages_cents=wages,
                   monthly_unearned_income_cents=0),
        PersonFact(person_id="p2", age=child_age, parent_ids=["p1"], claimed_as_dependent_by="p1",
                   monthly_wages_cents=0, monthly_unearned_income_cents=0),
    ]
    results = MultiProgramEvaluator(REPO).evaluate_all(members, DwellingAndCaseFacts(jurisdiction=jurisdiction, as_of_date=ON)).results
    return next(r for r in results if r.program == "CHIP")


def _limit(jurisdiction: str, key: str) -> int:
    fpl, _, _ = resolve_scaled_fpl_monthly_cents(REPO, jurisdiction, ON, 2)
    assert fpl is not None
    bps = REPO.resolve_parameters(jurisdiction, ON, [(key, "default")])[(key, "default")].value_int
    return fpl * bps // 10_000


@pytest.mark.parametrize(
    ("jurisdiction", "child_age", "medicaid_key"),
    [
        ("tx", 10, "medicaid_child_6_18_magi_bps"),
        ("tx", 3, "medicaid_child_1_5_magi_bps"),
        ("pa", 10, "medicaid_child_6_18_magi_bps"),
        ("pa", 0, "medicaid_child_0_1_magi_bps"),
    ],
)
def test_chip_starts_above_the_medicaid_limit_for_the_childs_age(
    jurisdiction: str, child_age: int, medicaid_key: str
) -> None:
    medicaid = _limit(jurisdiction, medicaid_key)
    chip = _limit(jurisdiction, "chip_child_magi_limit_bps")
    within_medicaid = _chip(jurisdiction, medicaid, child_age)
    assert within_medicaid.status == "INELIGIBLE"
    assert "qualify for Medicaid" in within_medicaid.reason
    assert "42 CFR sec. 457.310(b)(2)(i)" in within_medicaid.citations
    assert _chip(jurisdiction, medicaid + 100, child_age).status == "ELIGIBLE"
    assert _chip(jurisdiction, chip, child_age).status == "ELIGIBLE"
    assert _chip(jurisdiction, chip + 100, child_age).status == "INELIGIBLE"
