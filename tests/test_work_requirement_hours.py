"""Approved partner hours against the SNAP and Medicaid monthly work rules."""

from __future__ import annotations

import os
import unittest
from typing import Any
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.change_reporting import OBBBA_REQUIRED_MONTHLY_HOURS
from policy_system.decide_eligibility.rules.work_requirement_hours import (
    MONTHLY_HOURS_REQUIRED,
    ApprovedActivityRecord,
    EnrollmentStatus,
    Program,
    assess_work_requirement_hours,
    assess_work_requirement_hours_for_jurisdictions,
    check_form_entry,
)
from policy_system.sign_in_and_access.authentication import OIDCPrincipal
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.partners.certification_records import CertificationFacts
from policy_system.work_a_case.partners.partner_api_routes import partner_store
from policy_system.work_a_case.staff_principal import (
    StaffPrincipal,
    require_staff_principal,
    staff_principal_from_oidc,
)

REPO = SeedSqlMemoryRepository()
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
    def test_one_80_hour_figure_is_shared_with_renewal_rules(self) -> None:
        self.assertEqual(MONTHLY_HOURS_REQUIRED, OBBBA_REQUIRED_MONTHLY_HOURS)
        self.assertEqual(MONTHLY_HOURS_REQUIRED, 80)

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


class JurisdictionReachTests(unittest.TestCase):
    def test_medicaid_rule_does_not_reach_a_territory(self) -> None:
        result = assess_work_requirement_hours_for_jurisdictions(
            REPO, "Medicaid", "2026-11", [record("a", "Medicaid", "work", 90, jurisdiction="pr")]
        )
        self.assertEqual(result.status, "DOES_NOT_APPLY")
        self.assertEqual(result.citations, ["42 CFR 435.550"])

    def test_state_and_city_partners_count(self) -> None:
        result = assess_work_requirement_hours_for_jurisdictions(REPO, "Medicaid", "2026-11", [
            record("a", "Medicaid", "work", 40, jurisdiction="phl"),
            record("b", "Medicaid", "community_service", 40, jurisdiction="pa"),
            record("c", "Medicaid", "work", 40, jurisdiction="pr"),
            record("d", "SNAP", "employment", 40, jurisdiction="pr"),
        ])
        self.assertEqual((result.status, result.counted_hours), ("MET", 80))
        self.assertEqual(result.counted_certification_ids, ["a", "b"])


class FormEntryTests(unittest.TestCase):
    """The partner page's one-month form runs through the same hours count."""

    def check(self, **changes: Any) -> Any:
        entry: dict[str, Any] = dict(
            month="2026-12", jurisdiction="pa", paid_work_hours=0,
            work_program_or_service_hours=0, half_time_student=False, monthly_wages_cents=0,
        )
        return check_form_entry(**(entry | changes))

    def test_paid_work_and_program_hours_add_up_for_both_programs(self) -> None:
        result = self.check(paid_work_hours=45, work_program_or_service_hours=40)
        self.assertTrue(result.meets_standard)
        self.assertEqual(result.total_hours, 85)
        self.assertEqual([r.status for r in result.results], ["MET", "MET"])

    def test_half_time_school_meets_medicaid_only(self) -> None:
        result = self.check(half_time_student=True)
        self.assertTrue(result.meets_standard)
        statuses = {r.program: r.status for r in result.results}
        self.assertEqual(statuses, {"SNAP": "NOT_SHOWN", "Medicaid": "MET"})

    def test_earnings_at_80_hours_of_minimum_wage_meet_by_income(self) -> None:
        self.assertTrue(self.check(monthly_wages_cents=58_000).meets_income_equivalent)
        below = self.check(paid_work_hours=79, monthly_wages_cents=57_999)
        self.assertFalse(below.meets_standard)

    def test_bad_month_is_a_plain_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "year and month"):
            self.check(month="December")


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
        self.app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        self.store = FakeStore()
        self.principal = StaffPrincipal("supervisor", "supervisor", "test-agency")
        self.app.dependency_overrides[partner_store] = lambda: self.store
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
        self.assertEqual(self.store.calls, [("test-agency", "case_A")])

    def test_bad_month_and_partner_role_are_refused(self) -> None:
        bad = self.client.get(
            "/api/v1/partners/cases/case_A/work-requirement", params={"month": "2026-13"}
        )
        self.assertEqual(bad.status_code, 422)
        self.principal = StaffPrincipal("partner", "partner", "test-partner")
        refused = self.client.get(
            "/api/v1/partners/cases/case_A/work-requirement", params={"month": "2026-11"}
        )
        self.assertEqual(refused.status_code, 403)


class PartnerApiAccessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_unsigned_request_is_401(self) -> None:
        env = patch.dict(os.environ, {
            "OIDC_ISSUER_URL": "https://identity.example.test/realms/staff",
            "OIDC_CLIENT_ID": "unit-client",
            "OIDC_CLIENT_SECRET": "unit-client-secret",
            "SESSION_SECRET": "test-session-secret-not-for-deployment",
            "APP_BASE_URL": "https://testserver",
            "OIDC_AUDIENCE": "https://testserver/api",
        })
        with env:
            app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
            with TestClient(app, base_url="https://testserver") as client:
                response = client.get("/api/v1/partners/certifications")
                self.assertEqual(response.status_code, 401)
                broken = client.get(
                    "/api/v1/partners/certifications", headers={"authorization": "Basic abc"}
                )
                self.assertEqual(broken.status_code, 401)

    def test_seed_repository_has_no_partner_storage(self) -> None:
        self.app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "supervisor", "supervisor", "test-agency"
        )
        response = self.client.get("/api/v1/partners/organizations")
        self.assertEqual(response.status_code, 503)
        self.assertIn("PostgreSQL", response.json()["detail"])

    def test_signed_in_roles_map_to_staff_roles_at_their_sign_in_level(self) -> None:
        def principal(role_code: str, aal: str) -> OIDCPrincipal:
            return OIDCPrincipal(
                iss="https://idp.example.gov", sub=f"user:{role_code}", aud="policy-system",
                agency_id="phl-community-works", role_code=role_code, aal_level=aal,
                auth_time=1, iat=1, exp=2, nonce="n",
            )

        self.assertEqual(
            staff_principal_from_oidc(principal("community_navigator", "AAL2")).role, "partner",
        )
        self.assertEqual(
            staff_principal_from_oidc(
                principal("platform_admin", "AAL2"),
                owner_organization_id="phl-community-works",
            ).role,
            "owner",
        )
        self.assertEqual(
            staff_principal_from_oidc(
                principal("platform_admin", "AAL3"),
                owner_organization_id="phl-community-works",
            ).role,
            "owner",
        )
        for role_code, aal in (
            ("supervisor", "AAL1"),          # below the role's AAL2 floor
            ("program_admin", "AAL2"),       # below the role's AAL3 floor
            ("platform_admin", "AAL1"),      # the Owner needs at least AAL2
            ("vita_quality_reviewer", "AAL2"),  # no staff role
        ):
            with self.subTest(role_code=role_code, aal=aal):
                with self.assertRaises(HTTPException) as raised:
                    staff_principal_from_oidc(principal(role_code, aal))
                self.assertEqual(raised.exception.status_code, 403)

if __name__ == "__main__":
    unittest.main()
