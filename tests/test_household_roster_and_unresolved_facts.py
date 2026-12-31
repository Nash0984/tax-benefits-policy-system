"""Roster checks and facts marked as not known yet, ported from GitHub main's units module."""

from __future__ import annotations

import unittest
from datetime import date
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _adult(person_id: str, **updates: Any) -> PersonFact:
    return PersonFact(
        person_id=person_id, age=34, is_primary_applicant=person_id == "p1",
        purchases_and_prepares_together=True, monthly_wages_cents=150_000,
        monthly_unearned_income_cents=0, **updates,
    )


class RosterValidationTests(unittest.TestCase):
    def test_person_ids_must_be_unique_nonblank_and_trimmed(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique person ID"):
            partition_household_units([_adult("p1"), _adult("p1")])
        for bad in ("", "   ", " p1", "p1 "):
            with self.assertRaises(ValidationError):
                PersonFact(person_id=bad)

    def test_negative_or_text_age_and_wages_are_rejected(self) -> None:
        for field, value in (("age", -1), ("monthly_wages_cents", -100_000), ("age", "34")):
            with self.assertRaises(ValidationError):
                PersonFact.model_validate({"person_id": "p1", field: value})

    def test_api_answers_422_for_a_duplicate_roster(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        member = _adult("p1").model_dump(mode="json")
        payload = {
            "audience": "caseworker",
            "members": [member, member],
            "case": {"jurisdiction": "pa", "as_of_date": "2026-11-29"},
        }
        with TestClient(app) as client:
            response = client.post("/api/v1/evaluate", json=payload)
        self.assertEqual(response.status_code, 422, response.text)


class UnresolvedFactTests(unittest.TestCase):
    def test_unknown_dependency_claim_is_missing_for_the_tax_unit(self) -> None:
        child = PersonFact(
            person_id="c1", age=8, parent_ids=["p1"], unresolved_facts={"claimed_as_dependent_by"},
            monthly_wages_cents=0, monthly_unearned_income_cents=0,
        )
        units = partition_household_units([_adult("p1"), child])
        self.assertIn("c1.claimed_as_dependent_by", units.irs_missing_facts)
        self.assertNotIn("c1", units.irs_qualifying_child_ids)

    def test_unknown_student_status_at_20_is_missing_for_the_tax_unit(self) -> None:
        student = PersonFact(
            person_id="c1", age=20, parent_ids=["p1"], claimed_as_dependent_by="p1",
            unresolved_facts={"is_student"}, monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        )
        units = partition_household_units([_adult("p1"), student])
        self.assertIn("c1.is_student", units.irs_missing_facts)

    def test_unknown_spouse_and_disability_hold_the_snap_result(self) -> None:
        units = partition_household_units([_adult("p1", unresolved_facts={"spouse_id"})])
        self.assertIn("p1.spouse_id", units.snap_missing_facts)

        case = DwellingAndCaseFacts(
            jurisdiction="pa", as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=90_000, has_heating_cooling_or_liheap_gt_20=True,
            countable_resources_cents=0,
        )
        result = next(
            item
            for item in MultiProgramEvaluator(REPO).evaluate_all(
                [_adult("p1", unresolved_facts={"is_elderly_or_disabled"})], case
            ).results
            if item.program == "SNAP"
        )
        self.assertEqual(result.status, "MISSING_FACTS")
        self.assertIn("p1.is_elderly_or_disabled", result.missing_fields)

    def test_unresolved_facts_stay_out_of_serialized_output(self) -> None:
        member = _adult("p1", unresolved_facts={"spouse_id"})
        self.assertNotIn("unresolved_facts", member.model_dump())


if __name__ == "__main__":
    unittest.main()
