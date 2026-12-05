"""Approved partner hours against the SNAP and Medicaid monthly work rules."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.evaluator import MultiProgramEvaluator
from policy_system.partner_routes import _store
from policy_system.partners import CertificationFacts
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.staff_auth import StaffPrincipal, require_staff_principal
from policy_system.work_requirement_hours import (
    ApprovedActivityRecord,
    EnrollmentStatus,
    Program,
    assess_work_requirement_hours,
)

SEED = Path(__file__).resolve().parents[1] / "src/policy_system/migrations/002_seed_programs.sql"
BASE: dict[str, Any] = dict(
    case_reference="case_A", start_date="2026-11-01", end_date="2026-11-30",
    evidence_reference="reference_A", attested=True,
)


def record(
    identifier: str, program: Program, activity: str, hours: int | None = None,
    enrollment: EnrollmentStatus | None = None, month: str = "2026-11",
    jurisdiction: str = "pa",
) -> ApprovedActivityRecord:
    return ApprovedActivityRecord(
        certification_id=identifier, program=program, activity=activity, month=month,
        hours=hours, enrollment_status=enrollment, jurisdiction=jurisdiction,
    )


class CertificationProgramTests(unittest.TestCase):
    def test_existing_snap_facts_keep_working(self) -> None:
        facts = CertificationFacts(**BASE, activity="training", hours=20)
        self.assertEqual(facts.program, "SNAP")
        self.assertNotIn("enrollment_status", facts.to_record())

    def test_medicaid_uses_regulation_activities(self) -> None:
        for activity in ("work", "community_service", "work_program"):
            with self.subTest(activity=activity):
                CertificationFacts(**BASE, program="Medicaid", activity=activity, hours=40)
        for change in (
            {"program": "Medicaid", "activity": "workfare", "hours": 40},
            {"program": "SNAP", "activity": "work_program", "hours": 40},
            {"program": "Medicaid", "activity": "work"},
            {"program": "Medicaid", "activity": "educational_program", "hours": 10},
            {"program": "Medicaid", "activity": "educational_program",
             "enrollment_status": "less_than_half_time"},
            {"program": "Medicaid", "activity": "work", "hours": 10,
             "enrollment_status": "at_least_half_time"},
            {"program": "TANF", "activity": "work", "hours": 10},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                CertificationFacts(**(BASE | change))

    def test_half_time_school_needs_no_hours(self) -> None:
        facts = CertificationFacts(
            **BASE, program="Medicaid", activity="educational_program",
            enrollment_status="at_least_half_time",
        )
        self.assertNotIn("hours", facts.to_record())


class WorkRequirementHoursTests(unittest.TestCase):
    def test_snap_combines_working_and_work_program_hours(self) -> None:
        result = assess_work_requirement_hours("SNAP", "2026-11", [
            record("a", "SNAP", "employment", 50), record("b", "SNAP", "training", 30),
            record("c", "SNAP", "employment", 60, month="2026-10"),
        ])
        self.assertEqual((result.status, result.counted_hours), ("MET", 80))
        self.assertEqual(result.counted_certification_ids, ["a", "b"])

    def test_snap_short_of_80_is_not_shown_not_failed(self) -> None:
        result = assess_work_requirement_hours(
            "SNAP", "2026-11", [record("a", "SNAP", "community_service", 79)]
        )
        self.assertEqual(result.status, "NOT_SHOWN")
        self.assertIn("does not mean", result.reason)

    def test_snap_workfare_fulfills_without_hour_count(self) -> None:
        result = assess_work_requirement_hours(
            "SNAP", "2026-11", [record("a", "SNAP", "workfare", 12)]
        )
        self.assertEqual(result.status, "MET")
        self.assertIn("7 CFR 273.24(a)(1)(iv)", result.reason)

    def test_medicaid_half_time_school_meets_month(self) -> None:
        result = assess_work_requirement_hours("Medicaid", "2026-11", [
            record("a", "Medicaid", "educational_program", enrollment="at_least_half_time"),
        ])
        self.assertEqual(result.status, "MET")

    def test_medicaid_combines_less_than_half_time_school_hours(self) -> None:
        result = assess_work_requirement_hours("Medicaid", "2026-11", [
            record("a", "Medicaid", "educational_program", 26, "less_than_half_time"),
            record("b", "Medicaid", "work", 30), record("c", "Medicaid", "work_program", 24),
        ])
        self.assertEqual((result.status, result.counted_hours), ("MET", 80))

    def test_one_snap_record_counts_toward_medicaid(self) -> None:
        result = assess_work_requirement_hours("Medicaid", "2026-11", [
            record("a", "SNAP", "employment", 50), record("b", "SNAP", "training", 30),
            record("c", "SNAP", "workfare", 40),
        ])
        self.assertEqual((result.status, result.counted_hours), ("MET", 80))
        self.assertEqual(result.counted_certification_ids, ["a", "b"])

    def test_one_medicaid_record_counts_toward_snap_except_school(self) -> None:
        result = assess_work_requirement_hours("SNAP", "2026-11", [
            record("a", "Medicaid", "work", 40), record("b", "Medicaid", "work_program", 30),
            record("c", "Medicaid", "educational_program", 20, "less_than_half_time"),
            record("d", "Medicaid", "educational_program", None, "at_least_half_time"),
        ])
        self.assertEqual((result.status, result.counted_hours), ("NOT_SHOWN", 70))
        self.assertEqual(result.counted_certification_ids, ["a", "b"])


class EvaluatorConnectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.evaluator = MultiProgramEvaluator(SeedSqlMemoryRepository(SEED))

    def test_medicaid_rule_does_not_reach_a_territory(self) -> None:
        result = self.evaluator.evaluate_work_requirement_hours(
            "Medicaid", "2026-11", [record("a", "Medicaid", "work", 90, jurisdiction="pr")]
        )
        self.assertEqual(result.status, "DOES_NOT_APPLY")
        self.assertEqual(result.citations, ["42 CFR 435.550"])

    def test_state_and_city_partners_count(self) -> None:
        result = self.evaluator.evaluate_work_requirement_hours("Medicaid", "2026-11", [
            record("a", "Medicaid", "work", 40, jurisdiction="phl"),
            record("b", "Medicaid", "community_service", 40, jurisdiction="pa"),
            record("c", "Medicaid", "work", 40, jurisdiction="pr"),
            record("d", "SNAP", "employment", 40, jurisdiction="pr"),
        ])
        self.assertEqual((result.status, result.counted_hours), ("MET", 80))
        self.assertEqual(result.counted_certification_ids, ["a", "b"])


class FakeStore:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def approved_activity(
        self, principal: StaffPrincipal, case_reference: str
    ) -> list[ApprovedActivityRecord]:
        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can count approved certifications.")
        self.calls.append((principal.organization_id or "", case_reference))
        return [record("a", "Medicaid", "work", 80), record("b", "SNAP", "employment", 20)]


class WorkRequirementRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        repo = SeedSqlMemoryRepository(SEED)
        self.app, _ = create_app_and_mcp(lambda: PolicyService(repo))
        self.store = FakeStore()
        self.principal = StaffPrincipal("supervisor", "supervisor", "org_TestAgency")
        self.app.dependency_overrides[_store] = lambda: self.store
        self.app.dependency_overrides[require_staff_principal] = lambda: self.principal
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_supervisor_gets_each_program_result(self) -> None:
        response = self.client.get(
            "/api/v1/partners/cases/case_A/work-requirement", params={"month": "2026-11"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        results = {r["program"]: r for r in response.json()["results"]}
        self.assertEqual(results["Medicaid"]["status"], "MET")
        self.assertEqual((results["SNAP"]["status"], results["SNAP"]["counted_hours"]),
                         ("MET", 100))
        self.assertEqual(self.store.calls, [("org_TestAgency", "case_A")])

    def test_bad_month_and_partner_role_are_refused(self) -> None:
        bad = self.client.get(
            "/api/v1/partners/cases/case_A/work-requirement", params={"month": "2026-13"}
        )
        self.assertEqual(bad.status_code, 422)
        self.principal = StaffPrincipal("partner", "partner", "org_TestPartner")
        refused = self.client.get(
            "/api/v1/partners/cases/case_A/work-requirement", params={"month": "2026-11"}
        )
        self.assertEqual(refused.status_code, 403)


if __name__ == "__main__":
    unittest.main()
