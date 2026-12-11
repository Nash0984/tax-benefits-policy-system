from __future__ import annotations

import io
import json
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from policy_system.api_and_mcp import (
    ChatRequest,
    DwellingAndCaseFacts,
    EvaluationRequest,
    PolicyService,
    RuleMapRequest,
    create_app_and_mcp,
)
from policy_system.document_intelligence import (
    EphemeralStaffSessions,
    PayCandidate,
    add_document,
    extract_document,
    require_document_owner,
    visible_documents,
)
from policy_system.qc import prorate_initial_snap_allotment
from policy_system.repository import AuditChainVerificationReport
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings
from policy_system.staff_auth import StaffPrincipal, require_staff_principal
from policy_system.units import PersonFact, partition_household_units

ROOT = Path(__file__).resolve().parents[1]
SEEDS = ROOT / "src" / "policy_system" / "migrations" / "002_seed_programs.sql"


class TestTask5Capabilities(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository(SEEDS)
        self.service = PolicyService(self.repo, settings=PolicySystemSettings())

    def household(self) -> EvaluationRequest:
        return EvaluationRequest(
            members=[
                PersonFact(
                    person_id="member-1",
                    age=34,
                    is_primary_applicant=True,
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=200_000,
                    monthly_unearned_income_cents=0,
                ),
                PersonFact(
                    person_id="child-1",
                    age=8,
                    parent_ids=["member-1"],
                    claimed_as_dependent_by="member-1",
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                ),
            ],
            case=DwellingAndCaseFacts(
                jurisdiction="phl",
                as_of_date=date(2026, 11, 29),
                monthly_rent_or_mortgage_cents=90_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=0,
            ),
        )

    def upload_staff_paystub(self, client: TestClient, with_rule_context: bool = False) -> str:
        image = Image.new("RGB", (1600, 500), "white")
        ImageDraw.Draw(image).text(
            (40, 100),
            "Gross Pay $250.00 Weekly",
            font=ImageFont.load_default(size=80),
            fill="black",
        )
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        path = "/api/v1/staff/documents"
        evidence_scope = {
            "intake_id": client.post("/api/v1/staff/intakes").json()["intake_id"],
            "member_id": "member-2",
            "fact_reference": "job-1",
            "fact_period_start": "2026-11-01",
            "fact_period_end": "2026-11-30",
        }
        params = {}
        if with_rule_context:
            params.update({
                "program": "SNAP", "jurisdiction": "pa", "as_of_date": "2026-11-29",
                "verification_purpose": "gross_nonexempt_income",
                "case_stage": "initial_application",
            })
        response = client.post(
            path,
            params=params,
            content=buffer.getvalue(),
            headers={
                "Content-Type": "image/png", "X-Evidence-Scope": json.dumps(evidence_scope),
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["document_id"]

    def staff_confirmation_payload(self, client: TestClient, document_id: str) -> dict[str, object]:
        record = next(
            item for item in client.get("/api/v1/staff/documents").json()
            if item["document_id"] == document_id
        )
        return {
            "confirmed": True, "gross_pay_cents": 25_000, "pay_frequency": "weekly",
            "evidence_revision": record["evidence_revision"],
        }

    def test_staff_scan_returns_transient_source_rule_assessment(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        principal = StaffPrincipal(
            subject="caseworker-a", role="caseworker", organization_id="org-a"
        )
        app.dependency_overrides[require_staff_principal] = lambda: principal
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 200)
            document_id = self.upload_staff_paystub(client, with_rule_context=True)
            documents = client.get("/api/v1/staff/documents").json()
            record = next(item for item in documents if item["document_id"] == document_id)
            self.assertEqual(
                record["verification_assessment"]["status"],
                "CANDIDATE_FOUND_REQUIRES_REVIEW",
            )
            self.assertEqual(
                record["verification_assessment"]["citation"],
                "7 CFR § 273.2(f)(1)(i)",
            )
            self.assertTrue(record["verification_assessment"]["human_review_required"])
            self.assertEqual(record["extraction_quality"]["status"], "LIMITED_TEXT")
            self.assertEqual(self.repo.audit_log, [])

    def test_staff_recheck_corrects_candidates_and_clears_prior_confirmation(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        principal = StaffPrincipal(
            subject="caseworker-a", role="caseworker", organization_id="org-a"
        )
        app.dependency_overrides[require_staff_principal] = lambda: principal
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 200)
            document_id = self.upload_staff_paystub(client, with_rule_context=True)
            confirmed = client.post(
                f"/api/v1/staff/documents/{document_id}/confirm",
                json=self.staff_confirmation_payload(client, document_id),
            )
            self.assertEqual(confirmed.status_code, 200, confirmed.text)

            response = client.post(
                f"/api/v1/staff/documents/{document_id}/reassess",
                json={
                    "program": "SNAP",
                    "jurisdiction": "pa",
                    "as_of_date": "2026-11-29",
                    "verification_purpose": "gross_nonexempt_income",
                    "case_stage": "initial_application",
                    "document_type": "paystub",
                    "candidate_fields": {"gross_pay_cents": 30_000},
                    "pay_frequency": "biweekly",
                },
            )

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["document_type"], "paystub")
            self.assertEqual(result["pay_candidate"]["gross_pay_cents"], 30_000)
            self.assertEqual(result["pay_candidate"]["pay_frequency"], "biweekly")
            self.assertEqual(
                result["verification_assessment"]["status"],
                "CANDIDATE_FOUND_REQUIRES_REVIEW",
            )
            self.assertEqual(
                result["verification_assessment"]["requirements"][0]["status"],
                "UNCERTAIN_EXTRACTION",
            )
            self.assertIsNone(result["worker_confirmed_by"])
            self.assertIsNone(result["confirmed_pay"])
            self.assertIsNone(result["evaluation"])
            self.assertEqual(result["state"], "needs_worker_confirmation")
            self.assertEqual(self.repo.audit_log, [])

    def staff_evaluation_payload(self, member_id: str = "member-2") -> dict[str, object]:
        return {
            "members": [
                {
                    "person_id": "member-1",
                    "age": 34,
                    "is_primary_applicant": True,
                    "spouse_id": "member-2",
                    "purchases_and_prepares_together": True,
                    "monthly_wages_cents": 50_000,
                    "monthly_unearned_income_cents": 0,
                    "annual_investment_income_cents": 0,
                    "is_student": False,
                    "is_elderly_or_disabled": False,
                    "has_schedule_c_inventory_or_employees": False,
                    "has_rental_or_k1_income": False,
                },
                {
                    "person_id": "member-2",
                    "age": 32,
                    "spouse_id": "member-1",
                    "purchases_and_prepares_together": True,
                    "monthly_wages_cents": 100_000,
                    "monthly_unearned_income_cents": 0,
                    "annual_investment_income_cents": 0,
                    "is_student": False,
                    "is_elderly_or_disabled": False,
                    "has_schedule_c_inventory_or_employees": False,
                    "has_rental_or_k1_income": False,
                },
                {
                    "person_id": "child-1",
                    "age": 8,
                    "parent_ids": ["member-1", "member-2"],
                    "unresolved_facts": ["claimed_as_dependent_by"],
                    "purchases_and_prepares_together": True,
                    "monthly_wages_cents": 0,
                    "monthly_unearned_income_cents": 0,
                    "annual_investment_income_cents": 0,
                    "is_student": False,
                    "is_elderly_or_disabled": False,
                    "has_schedule_c_inventory_or_employees": False,
                    "has_rental_or_k1_income": False,
                },
            ],
            "case": {
                "jurisdiction": "phl",
                "as_of_date": "2026-11-29",
                "monthly_rent_or_mortgage_cents": 90_000,
                "has_heating_cooling_or_liheap_gt_20": True,
                "federal_income_tax_liability_cents": 0,
            },
            "member_id": member_id,
            "confirm_replace_monthly_wages": True,
        }

    def test_staff_household_evaluation_applies_confirmed_pay_to_selected_member(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        principal = StaffPrincipal(
            subject="caseworker-a", role="caseworker", organization_id="org-a"
        )
        app.dependency_overrides[require_staff_principal] = lambda: principal
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 200)
            document_id = self.upload_staff_paystub(client)
            confirmed = client.post(
                f"/api/v1/staff/documents/{document_id}/confirm",
                json=self.staff_confirmation_payload(client, document_id),
            )
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            with patch.object(
                self.service,
                "evaluate_household_ephemeral",
                wraps=self.service.evaluate_household_ephemeral,
            ) as evaluate:
                response = client.post(
                    f"/api/v1/staff/documents/{document_id}/evaluate",
                    json=self.staff_evaluation_payload(),
                )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertIsNone(result["audit_event_id"])
            self.assertIn("3 member(s)", result["household_units"]["snap_unit_summary"])
            self.assertIn("child-1.claimed_as_dependent_by", result["missing_fields_summary"])
            eitc = next(card for card in result["program_cards"] if card["program"] == "EITC")
            self.assertEqual(eitc["status"], "MISSING_FACTS")
            self.assertIn("child-1.claimed_as_dependent_by", eitc["missing_fields"])
            self.assertTrue(eitc["explanation"])
            authority_sources = [
                source
                for card in result["program_cards"]
                for source in card["authority_drawers"]
            ]
            self.assertTrue(authority_sources)
            self.assertTrue(
                all(
                    source["source_url"].startswith("https://")
                    for source in authority_sources
                )
            )
            self.assertNotIn("agency_decision", result)
            self.assertIn("not an agency decision", client.get("/staff").text)
            evaluation_request = evaluate.call_args.args[0]
            wages_by_member = {
                member.person_id: member.monthly_wages_cents
                for member in evaluation_request.members
            }
            self.assertEqual(wages_by_member["member-1"], 50_000)
            self.assertEqual(wages_by_member["member-2"], 107_500)
            self.assertEqual(wages_by_member["child-1"], 0)
            saved = client.get("/api/v1/staff/documents")
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()[0]["state"], "ready_for_review")
        self.assertEqual(self.repo.audit_log, [])

    def test_staff_evaluation_rejects_unconfirmed_and_unassigned_document_pay(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        principal = StaffPrincipal(
            subject="caseworker-a", role="caseworker", organization_id="org-a"
        )
        app.dependency_overrides[require_staff_principal] = lambda: principal
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 200)
            document_id = self.upload_staff_paystub(client)
            unconfirmed = client.post(
                f"/api/v1/staff/documents/{document_id}/evaluate",
                json=self.staff_evaluation_payload(),
            )
            self.assertEqual(unconfirmed.status_code, 409, unconfirmed.text)
            confirmed = client.post(
                f"/api/v1/staff/documents/{document_id}/confirm",
                json=self.staff_confirmation_payload(client, document_id),
            )
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            unchecked = self.staff_evaluation_payload()
            unchecked["confirm_replace_monthly_wages"] = False
            missing_confirmation = client.post(
                f"/api/v1/staff/documents/{document_id}/evaluate",
                json=unchecked,
            )
            self.assertEqual(missing_confirmation.status_code, 400, missing_confirmation.text)
            wrong_member = client.post(
                f"/api/v1/staff/documents/{document_id}/evaluate",
                json=self.staff_evaluation_payload("not-in-roster"),
            )
            self.assertEqual(wrong_member.status_code, 422, wrong_member.text)
            duplicate_members = self.staff_evaluation_payload()
            duplicate_members["members"] = [
                duplicate_members["members"][0],
                duplicate_members["members"][0],
            ]
            duplicate_ids = client.post(
                f"/api/v1/staff/documents/{document_id}/evaluate",
                json=duplicate_members,
            )
            self.assertEqual(duplicate_ids.status_code, 422, duplicate_ids.text)

    def test_capabilities_directory_and_referrals_are_registered(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        with TestClient(app) as client:
            for path in (
                "/capabilities", "/analysis", "/developer", "/staff", "/cliffs", "/notices",
            ):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertIn('id="main-content"', response.text)
            staff_page = client.get("/staff").text
            self.assertIn('id="household-members"', staff_page)
            self.assertIn('id="confirmed-pay-member"', staff_page)
            self.assertIn("Authority and source links", staff_page)
            capabilities = client.get("/api/v1/capabilities").json()
            self.assertTrue(any(item["href"] == "/staff/documents" for item in capabilities))
            self.assertTrue(any(item["href"] == "/admin/brand-options" for item in capabilities))
            self.assertIn('id="document-work"', staff_page)
            self.assertTrue(any(item["href"] == "/document-scan" for item in capabilities))
            response = client.get(
                "/api/v1/next-steps",
                params={"jurisdiction": "phl", "program": "SNAP"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["referrals"][0]["scope"], "program")
            self.assertEqual(
                response.json()["referrals"][0]["url"],
                "https://www.compass.dhs.pa.gov/",
            )
            generic = client.get(
                "/api/v1/next-steps",
                params={"jurisdiction": "tx", "program": "unlisted program"},
            )
            self.assertEqual(generic.status_code, 200)
            self.assertEqual(generic.json()["referrals"][0]["scope"], "general")
            uncovered = client.get(
                "/api/v1/next-steps",
                params={"jurisdiction": "zz", "program": "SNAP"},
            )
            self.assertEqual(uncovered.status_code, 404)
            detail = uncovered.json()["detail"]
            self.assertIn("'zz'", detail)
            self.assertIn("not a covered jurisdiction", detail)
            self.assertIn("Pennsylvania (pa)", detail)
            self.assertIn("Federal rules apply as the fallback", detail)
            catalog = client.get("/api/v1/integration-catalog").json()
            cliff_methods = next(
                route["methods"] for route in catalog["rest"]
                if route["path"] == "/api/v1/cliffs"
            )
            self.assertIn("POST", cliff_methods)
            self.assertIn("analyze_joint_benefit_cliffs", catalog["mcp_tools"])

    def test_new_pages_and_task_referrals_are_registered(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        with TestClient(app) as client:
            for path in (
                "/tasks", "/capabilities", "/analysis", "/developer", "/staff", "/document-scan",
                "/cliffs", "/notices", "/proration", "/denial-proof", "/pre-issuance",
                "/property-relief",
            ):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertIn('id="main-content"', response.text)
            staff_page = client.get("/staff").text
            self.assertIn('id="household-members"', staff_page)
            self.assertIn('id="confirmed-pay-member"', staff_page)
            self.assertIn("Authority and source links", staff_page)
            tasks = client.get("/api/v1/tasks").json()
            self.assertTrue(any(task["href"] == "/staff/documents" for task in tasks))
            self.assertTrue(any(task["href"] == "/admin/brand-options" for task in tasks))
            self.assertIn('id="document-work"', staff_page)
            self.assertTrue(any(task["href"] == "/document-scan" for task in tasks))
            capabilities = client.get("/api/v1/capabilities").json()
            self.assertEqual(capabilities, tasks)
            response = client.get(
                "/api/v1/next-steps",
                params={"jurisdiction": "phl", "program": "SNAP"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["referrals"][0]["scope"], "program")
            self.assertEqual(
                response.json()["referrals"][0]["url"],
                "https://www.compass.dhs.pa.gov/",
            )
            generic = client.get(
                "/api/v1/next-steps",
                params={"jurisdiction": "tx", "program": "unlisted program"},
            )
            self.assertEqual(generic.status_code, 200)
            self.assertEqual(generic.json()["referrals"][0]["scope"], "general")
            catalog = client.get("/api/v1/integration-catalog").json()
            cliff_methods = next(
                route["methods"] for route in catalog["rest"]
                if route["path"] == "/api/v1/cliffs"
            )
            self.assertIn("POST", cliff_methods)
            self.assertIn("analyze_joint_benefit_cliffs", catalog["mcp_tools"])

    def test_integration_catalog_matches_live_routes_and_mcp_registrations(self) -> None:
        app, mcp = create_app_and_mcp(lambda: self.service)
        with TestClient(app) as client:
            catalog = client.get("/api/v1/integration-catalog").json()

        expected_paths = {
            path for path in app.openapi()["paths"] if path.startswith("/api/v1/")
        }
        self.assertEqual({route["path"] for route in catalog["rest"]}, expected_paths)
        self.assertEqual(catalog["mcp_tools"], mcp.registered_tool_names)
        self.assertEqual(catalog["mcp_resources"], mcp.registered_resources)

        routes = {route["path"]: route for route in catalog["rest"]}
        self.assertIn("/api/v1/documents/analyze", routes)
        self.assertIn("/api/v1/admin/branding", routes)
        self.assertIn("/api/v1/partners/certifications", routes)
        self.assertEqual(
            routes["/api/v1/staff/config"]["operations"],
            [{"method": "GET", "access": "Public setup information"}],
        )
        source_access = {
            item["method"]: item["access"]
            for item in routes["/api/v1/staleness/sources"]["operations"]
        }
        self.assertEqual(source_access["GET"], "Public")
        self.assertIn("Owner", source_access["POST"])
        self.assertTrue(
            any(
                "Owner" in operation["access"]
                for operation in routes["/api/v1/admin/branding"]["operations"]
            )
        )

    def test_public_defaults_use_current_rules_and_do_not_assume_a_comparison(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        with TestClient(app) as client:
            provenance = client.get("/api/v1/manual/provenance")
            search = client.get("/api/v1/manual/search", params={"q": "SNAP"})

        self.assertEqual(provenance.status_code, 200, provenance.text)
        self.assertEqual(provenance.json()["as_of_date"], date.today().isoformat())
        self.assertEqual(search.status_code, 200, search.text)
        self.assertEqual(search.json()["audience"], "public")
        self.assertEqual(ChatRequest(message="What is SNAP?").audience, "public")
        self.assertEqual(ChatRequest(message="What is SNAP?").as_of_date, date.today())
        self.assertEqual(self.household().audience, "public")
        self.assertIsNone(RuleMapRequest.model_fields["compare_as_of_date"].default)

    def test_ephemeral_evaluation_and_notice_do_not_add_audit_rows(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        before = len(self.repo.audit_log)
        with (
            patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "true"}),
            patch.object(
                self.repo,
                "record_audit_event",
                side_effect=AssertionError("Public calculations must not request audit writes"),
            ) as audit_write,
            TestClient(app) as client,
        ):
            screener = client.get("/screener").text
            self.assertIn('PolicyUI.apiPost("/api/v1/evaluate/ephemeral"', screener)
            self.assertNotIn('PolicyUI.apiPost("/api/v1/evaluate",', screener)
            evaluation = client.post(
                "/api/v1/evaluate/ephemeral",
                json=self.household().model_dump(mode="json"),
            )
            self.assertEqual(evaluation.status_code, 200, evaluation.text)
            self.assertIsNone(evaluation.json()["audit_event_id"])
            notice = client.post(
                "/api/v1/notices/draft",
                json={
                    "program": "SNAP",
                    "members": self.household().model_dump(mode="json")["members"],
                    "case": self.household().model_dump(mode="json")["case"],
                },
            )
            self.assertEqual(notice.status_code, 200, notice.text)
            self.assertEqual(notice.json()["notice_status"], "DRAFT_ONLY_NOT_AN_AGENCY_NOTICE")
            self.assertTrue(notice.json()["citations"])
            audit_write.assert_not_called()
        self.assertEqual(len(self.repo.audit_log), before)

    def test_ephemeral_evaluation_rejects_duplicate_ids_and_impossible_facts(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        payload = self.household().model_dump(mode="json")
        payload["members"][0]["monthly_wages_cents"] = 100_000
        duplicate = self.household().model_dump(mode="json")
        duplicate["members"][1]["person_id"] = duplicate["members"][0]["person_id"]
        negative_age = self.household().model_dump(mode="json")
        negative_age["members"][0]["age"] = -5
        negative_wages = self.household().model_dump(mode="json")
        negative_wages["members"][0]["monthly_wages_cents"] = -100_000
        with TestClient(app) as client:
            accepted = client.post("/api/v1/evaluate/ephemeral", json=payload)
            self.assertEqual(accepted.status_code, 200, accepted.text)
            self.assertEqual(
                next(card for card in accepted.json()["program_cards"]
                     if card["program"] == "SNAP")["monthly_display"],
                "$562.00",
            )
            for invalid in (duplicate, negative_age, negative_wages):
                response = client.post("/api/v1/evaluate/ephemeral", json=invalid)
                self.assertEqual(response.status_code, 422, response.text)

        duplicate_members = [
            PersonFact(person_id="same"),
            PersonFact(person_id="different").model_copy(update={"person_id": "same"}),
        ]
        with self.assertRaisesRegex(ValueError, "unique person ID"):
            partition_household_units(duplicate_members)

    def test_initial_proration_requires_agency_method_and_rounds_down(self) -> None:
        standard = prorate_initial_snap_allotment(
            25_000,
            date(2026, 2, 15),
            "standard_30_day",
        )
        exact = prorate_initial_snap_allotment(
            25_000,
            date(2026, 2, 15),
            "exact_calendar_month",
        )
        self.assertEqual(standard.prorated_issued_cents, 13_300)
        self.assertEqual(exact.prorated_issued_cents, 12_500)
        suppressed = prorate_initial_snap_allotment(
            20_000,
            date(2026, 3, 31),
            "standard_30_day",
        )
        self.assertTrue(suppressed.suppressed_under_minimum)
        self.assertEqual(suppressed.prorated_issued_cents, 0)

    def test_audit_hash_chain_detects_tampering_and_session_expires(self) -> None:
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            self.repo.record_audit_event(
                "public",
                "pa",
                date(2026, 11, 29),
                datetime.now(UTC),
                {"member_count": 1},
                {"status": "ELIGIBLE"},
                ["7 CFR § 273.10"],
            )
        self.assertTrue(self.repo.verify_audit_chain().valid)
        self.repo.audit_log[0]["decision_output"]["status"] = "INELIGIBLE"
        broken: AuditChainVerificationReport = self.repo.verify_audit_chain()
        self.assertFalse(broken.valid)
        self.assertEqual(broken.first_broken_sequence_id, 1)

        sessions = EphemeralStaffSessions()
        principal = StaffPrincipal(subject="staff-a", role="caseworker", organization_id="org-a")
        session = sessions.start(principal)
        reviewer = StaffPrincipal(subject="reviewer-a", role="reviewer", organization_id="org-a")
        shared_session = sessions.start(reviewer)
        self.assertIs(shared_session, session)
        record = add_document(
            session,
            principal.subject,
            "paystub",
            "Gross Pay $250 weekly",
            PayCandidate(gross_pay_cents=25_000, pay_frequency="weekly"),
            "local_ocr",
        )
        self.assertEqual(len(visible_documents(session, principal)), 1)
        self.assertEqual(visible_documents(session, reviewer), [])
        record.sampled_for_review = True
        record.assigned_reviewer = reviewer.subject
        self.assertEqual(
            [item.document_id for item in visible_documents(session, reviewer)],
            [record.document_id],
        )
        other_caseworker = StaffPrincipal(
            subject="staff-b",
            role="caseworker",
            organization_id="org-a",
        )
        self.assertEqual(visible_documents(session, other_caseworker), [])
        with self.assertRaises(PermissionError):
            require_document_owner(record, other_caseworker)
        require_document_owner(record, StaffPrincipal(
            subject="supervisor-a",
            role="supervisor",
            organization_id="org-a",
        ))
        other = StaffPrincipal(subject="staff-b", role="reviewer", organization_id="org-b")
        with self.assertRaises(PermissionError):
            sessions.get(session.session_id, other)
        other_org_session = sessions.start(other)
        self.assertNotEqual(other_org_session.session_id, session.session_id)
        session.last_activity -= timedelta(minutes=31)
        self.assertEqual(sessions.purge_expired(), 1)
        with self.assertRaises(KeyError):
            sessions.get(session.session_id, principal)

    def test_local_ocr_extracts_a_worker_confirmable_pay_candidate(self) -> None:
        image = Image.new("RGB", (1600, 500), "white")
        ImageDraw.Draw(image).text(
            (40, 100),
            "Gross Pay $250.00 Weekly",
            font=ImageFont.load_default(size=80),
            fill="black",
        )
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        document_type, extracted_text, candidate, method, document_types = extract_document(
            buffer.getvalue(),
            "image/png",
        )
        self.assertEqual(document_type, "paystub")
        self.assertEqual(document_types, ["paystub"])
        self.assertEqual(candidate.gross_pay_cents, 25_000)
        self.assertEqual(candidate.pay_frequency, "weekly")
        self.assertEqual(method, "local_ocr")
        self.assertIn("Gross Pay", extracted_text)

    def test_mcp_tool_schemas_and_staff_auth_fail_closed(self) -> None:
        _, mcp = create_app_and_mcp(lambda: self.service)
        self.assertIn("prorate_initial_snap", mcp.registered_tool_names)
        self.assertIn("analyze_joint_benefit_cliffs", mcp.registered_tool_names)

        app, _ = create_app_and_mcp(lambda: self.service)
        with patch.dict(
            os.environ,
            {
                "AUTH0_DOMAIN": "",
                "AUTH0_CLIENT_ID": "",
                "AUTH0_CLIENT_SECRET": "",
            },
        ):
            with TestClient(app) as client:
                response = client.get("/api/v1/staff/me")
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
