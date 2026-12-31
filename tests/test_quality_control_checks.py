"""Pre-issuance QC states, initial-month proration methods and application-output checks.

Ported from GitHub main's qc.py tests. 7 CFR 273.10(a)(1)(ii) lets the State agency prorate the
initial month over a standard 30-day month or the exact calendar month; (a)(1)(iii)(C) issues
nothing when the result is under $10.
"""

from __future__ import annotations

import unittest
from datetime import date

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.repository import PolicyChapterRecord
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.quality_control.application_result_checks import (
    run_application_qc_checks,
)
from policy_system.work_a_case.quality_control.pre_issuance import (
    prorate_initial_snap_allotment,
    run_pre_issuance_qc_check,
)

REPO = SeedSqlMemoryRepository()


def _evaluation(wages_cents: int = 150_000) -> MultiProgramEvaluation:
    members = [
        PersonFact(
            person_id="p1", age=34, is_primary_applicant=True,
            purchases_and_prepares_together=True, monthly_wages_cents=wages_cents,
            monthly_unearned_income_cents=0,
        )
    ]
    case = DwellingAndCaseFacts(
        jurisdiction="pa", as_of_date=date(2026, 11, 29), monthly_rent_or_mortgage_cents=90_000,
        has_heating_cooling_or_liheap_gt_20=True, countable_resources_cents=0,
    )
    return MultiProgramEvaluator(REPO).evaluate_all(members, case)


class InitialProrationTests(unittest.TestCase):
    def test_standard_and_exact_methods_round_down_to_whole_dollars(self) -> None:
        standard = prorate_initial_snap_allotment(REPO, "pa", date(2026, 2, 15), 25_000, 15)
        exact = prorate_initial_snap_allotment(
            REPO, "pa", date(2026, 2, 15), 25_000, 15, method="exact_calendar_month"
        )
        self.assertEqual((standard.prorated_issued_cents, standard.proration_denominator_days),
                         (13_300, 30))
        self.assertEqual((exact.prorated_issued_cents, exact.proration_denominator_days),
                         (12_500, 28))

    def test_under_ten_dollars_issues_nothing_and_bad_days_are_rejected(self) -> None:
        suppressed = prorate_initial_snap_allotment(REPO, "pa", date(2026, 3, 31), 20_000, 31)
        self.assertEqual(suppressed.prorated_issued_cents, 0)
        self.assertTrue(suppressed.suppressed_under_minimum)
        with self.assertRaises(ValueError):
            prorate_initial_snap_allotment(
                REPO, "pa", date(2026, 2, 1), 20_000, 30, method="exact_calendar_month"
            )
        with self.assertRaises(ValueError):
            prorate_initial_snap_allotment(REPO, "pa", date(2026, 2, 1), -1, 3)


class PreIssuanceDispositionTests(unittest.TestCase):
    def test_missing_inputs_make_the_report_incomplete_not_cleared(self) -> None:
        report = run_pre_issuance_qc_check(REPO, _evaluation())
        self.assertEqual(report.disposition, "INCOMPLETE")
        self.assertEqual(report.checks_completed, [])
        self.assertEqual(len(report.incomplete_reasons), 2)

    def test_completed_checks_without_findings_say_only_that(self) -> None:
        report = run_pre_issuance_qc_check(REPO, _evaluation(), 150_000, 0)
        self.assertEqual(report.disposition, "NO_FLAGS_FOR_COMPLETED_CHECKS")
        self.assertEqual(report.checks_completed, ["external_wage_match", "shelter_internet_fee"])

    def test_findings_hold_the_case_and_negative_inputs_are_refused(self) -> None:
        report = run_pre_issuance_qc_check(REPO, _evaluation(), 250_000, 0)
        self.assertEqual(report.disposition, "HOLD_FOR_SUPERVISOR_REVIEW")
        with self.assertRaises(ValueError):
            run_pre_issuance_qc_check(REPO, _evaluation(), -1, 0)

    def test_api_refuses_negative_amounts(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        member = PersonFact(
            person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=150_000,
            monthly_unearned_income_cents=0,
        ).model_dump(mode="json")
        payload = {
            "members": [member],
            "case": {"jurisdiction": "pa", "as_of_date": "2026-11-29"},
            "external_wage_match_cents": -5,
        }
        with TestClient(app) as client:
            self.assertEqual(client.post("/api/v1/qc/pre-issuance", json=payload).status_code, 422)


class PayConversionPostTests(unittest.TestCase):
    def test_post_keeps_the_amount_out_of_the_address_and_matches_get(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        body = {"raw_pay_cents": 100_000, "frequency": "biweekly", "jurisdiction": "us",
                "as_of_date": "2026-11-29", "conversion_mode": "federal_273_10_default"}
        with TestClient(app) as client:
            posted = client.post("/api/v1/qc/convert-pay", json=body)
            fetched = client.get("/api/v1/qc/convert-pay", params={**body, "as_of": "2026-11-29"})
            refused = client.post("/api/v1/qc/convert-pay", json={**body, "raw_pay_cents": -1})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual(posted.json()["monthly_converted_cents"],
                         fetched.json()["monthly_converted_cents"])
        self.assertEqual(refused.status_code, 422)

    def test_pennsylvania_conversion_uses_the_state_rule_by_default(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        with TestClient(app) as client:
            weekly = client.post(
                "/api/v1/qc/convert-pay",
                json={"raw_pay_cents": 100_000, "frequency": "weekly", "jurisdiction": "pa",
                      "as_of_date": "2026-11-29"},
            )
            biweekly = client.post(
                "/api/v1/qc/convert-pay",
                json={"raw_pay_cents": 100_000, "frequency": "biweekly", "jurisdiction": "pa",
                      "as_of_date": "2026-11-29"},
            )
            weekly_fy26 = client.post(
                "/api/v1/qc/convert-pay",
                json={"raw_pay_cents": 100_000, "frequency": "weekly", "jurisdiction": "pa",
                      "as_of_date": "2026-03-15"},
            )
        self.assertEqual(weekly.status_code, 200, weekly.text)
        self.assertEqual(weekly.json()["monthly_converted_cents"], 400_000)
        self.assertEqual(weekly.json()["multiplier_display"], "x4.0")
        self.assertEqual(biweekly.status_code, 200, biweekly.text)
        self.assertEqual(biweekly.json()["monthly_converted_cents"], 200_000)
        self.assertEqual(biweekly.json()["multiplier_display"], "x2.0")
        self.assertIn("PA DHS SNAP Handbook", biweekly.json()["citation"])
        self.assertEqual(weekly_fy26.status_code, 200, weekly_fy26.text)
        self.assertEqual(weekly_fy26.json()["monthly_converted_cents"], 400_000)
        self.assertEqual(weekly_fy26.json()["multiplier_display"], "x4.0")


class ApplicationResultCheckTests(unittest.TestCase):
    def test_every_program_result_gets_a_status_and_the_report_counts_them(self) -> None:
        evaluation = _evaluation()
        chapters_by_program: dict[str, list[PolicyChapterRecord]] = {}
        for chapter in REPO.list_chapters(as_of=date(2026, 11, 29), jurisdiction="pa"):
            chapters_by_program.setdefault(chapter.program, []).append(chapter)
        report = run_application_qc_checks(evaluation, chapters_by_program)
        self.assertEqual(report.program_count, len(evaluation.results))
        self.assertEqual(
            report.checked_count + report.incomplete_count + report.review_count,
            report.program_count,
        )
        snap = next(item for item in report.results if item.program == "SNAP")
        self.assertIn(snap.status, {"CHECKED", "INCOMPLETE", "REVIEW"})

    def test_household_evaluation_returns_the_application_checks(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        member = PersonFact(
            person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=150_000,
            monthly_unearned_income_cents=0,
        ).model_dump(mode="json")
        payload = {
            "audience": "caseworker",
            "members": [member],
            "case": {"jurisdiction": "pa", "as_of_date": "2026-11-29"},
        }
        with TestClient(app) as client:
            body = client.post("/api/v1/evaluate", json=payload).json()
        self.assertIn(body["application_qc"]["overall_status"],
                      {"CHECKED", "INCOMPLETE", "NEEDS_REVIEW"})


if __name__ == "__main__":
    unittest.main()
