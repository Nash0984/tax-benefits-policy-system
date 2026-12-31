"""Staff workspace tasks: scan, confirm, evaluate, review, and the audit switch.

Ported from GitHub main's tests/test_task5_capabilities.py (the staff parts).
"""

from __future__ import annotations

import io
import json
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from policy_system.check_documents.local_document_reading import PayCandidate, extract_document
from policy_system.connect_software.api_models import EvaluationRequest
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.settings import PolicySystemSettings, load_settings, suppress_audit_logging
from policy_system.stored_records.repository import AuditChainVerificationReport
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.staff_access import StaffPrincipal, require_staff_principal
from policy_system.work_a_case.staff_workspace.case_sessions import (
    StaffWorkspaceStore,
    add_document,
    require_document_owner,
    visible_documents,
)


class StaffWorkspaceTaskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository()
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
            ],
            case=DwellingAndCaseFacts(
                jurisdiction="phl",
                as_of_date=date(2026, 11, 29),
                monthly_rent_or_mortgage_cents=90_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=0,
            ),
        )

    def caseworker_app(self) -> Any:
        app, _ = create_app_and_mcp(lambda: self.service)
        principal = StaffPrincipal(
            subject="caseworker-a", role="caseworker", organization_id="org-a"
        )
        app.dependency_overrides[require_staff_principal] = lambda: principal
        return app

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
                    "monthly_wages_cents": 80_000,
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

    def test_staff_scan_stores_the_rule_check_from_the_configured_assessor(self) -> None:
        app = self.caseworker_app()
        calls: list[tuple[Any, ...]] = []

        def assessor(repo: Any, context: Any, document_type: str, fields: Any,
                     status: Any = None, document_types: Any = None) -> dict[str, object]:
            calls.append((context.program, document_type, fields, status, document_types))
            return {"status": "CANDIDATE_FOUND_REQUIRES_REVIEW", "human_review_required": True}

        app.state.staff_document_assessor = assessor
        with TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 200)
            document_id = self.upload_staff_paystub(client, with_rule_context=True)
            record = next(
                item for item in client.get("/api/v1/staff/documents").json()
                if item["document_id"] == document_id
            )
        self.assertEqual(calls, [(
            "SNAP", "paystub", {"gross_pay_cents": 25_000, "pay_frequency": "weekly"},
            "LIMITED_TEXT", ["paystub"],
        )])
        self.assertEqual(
            record["verification_assessment"]["status"], "CANDIDATE_FOUND_REQUIRES_REVIEW",
        )
        self.assertEqual(record["verification_context"]["program"], "SNAP")
        self.assertEqual(self.repo.audit_log, [])

    def test_staff_scan_without_an_assessor_keeps_the_context_and_no_rule_check(self) -> None:
        with TestClient(self.caseworker_app(), base_url="https://testserver") as client:
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 200)
            document_id = self.upload_staff_paystub(client, with_rule_context=True)
            record = next(
                item for item in client.get("/api/v1/staff/documents").json()
                if item["document_id"] == document_id
            )
            partial = client.post(
                "/api/v1/staff/documents", params={"program": "SNAP"},
                content=b"x", headers={"Content-Type": "image/png"},
            )
        self.assertIsNone(record["verification_assessment"])
        self.assertEqual(record["verification_context"]["case_stage"], "initial_application")
        self.assertEqual(partial.status_code, 422)

    def test_audit_switch_and_request_override(self) -> None:
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": ""}):
            self.assertIsNone(self.service.evaluate_household(self.household()).audit_event_id)
            self.assertFalse(load_settings().audit_logging_enabled)
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            self.assertIsNotNone(self.service.evaluate_household(self.household()).audit_event_id)
            with suppress_audit_logging():
                self.assertIsNone(
                    self.service.evaluate_household(self.household()).audit_event_id
                )
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "off"}):
            self.assertIsNone(self.service.evaluate_household(self.household()).audit_event_id)
            self.assertFalse(load_settings().audit_logging_enabled)
        before = len(self.repo.audit_log)
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            result = self.service.evaluate_household_ephemeral(self.household())
        self.assertIsNone(result.audit_event_id)
        self.assertEqual(len(self.repo.audit_log), before)

    def test_unconfigured_oidc_closes_every_staff_route(self) -> None:
        app, _ = create_app_and_mcp(lambda: self.service)
        with (
            patch.dict(os.environ, {"OIDC_ISSUER_URL": "", "OIDC_CLIENT_ID": ""}),
            TestClient(app) as client,
        ):
            for method, path in (
                ("get", "/api/v1/staff/me"),
                ("get", "/api/v1/staff/documents"),
                ("get", "/api/v1/staff/qc-exports/schema?case_type=Active"),
                ("post", "/api/v1/staff/session"),
            ):
                response = client.request(method, path)
                self.assertEqual(response.status_code, 503, path)
                self.assertEqual(response.headers["Cache-Control"], "no-store, private")
            config = client.get("/api/v1/staff/config")
            self.assertEqual(config.json()["configured"], False)
            self.assertEqual(client.get("/auth/login").status_code, 503)

    def test_staff_household_evaluation_applies_confirmed_pay_to_selected_member(self) -> None:
        app = self.caseworker_app()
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
            # The 4.4.0 evaluator decides which facts are missing; the staff route only
            # replaces the selected member's wages, so check the shape, not the field list.
            self.assertTrue(result["missing_fields_summary"])
            eitc = next(card for card in result["program_cards"] if card["program"] == "EITC")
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
                    or source["source_url"].startswith(
                        "http://services.dpw.state.pa.us/oimpolicymanuals/"
                    )
                    for source in authority_sources
                )
            )
            self.assertNotIn("agency_decision", result)
            evaluation_request = evaluate.call_args.args[0]
            wages_by_member = {
                member.person_id: member.monthly_wages_cents
                for member in evaluation_request.members
            }
            self.assertEqual(wages_by_member["member-1"], 50_000)
            self.assertEqual(wages_by_member["member-2"], 100_000)
            self.assertEqual(wages_by_member["child-1"], 0)
            saved = client.get("/api/v1/staff/documents")
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()[0]["state"], "ready_for_review")
            self.assertEqual(saved.json()[0]["pay_conversion"]["monthly_converted_cents"], 100_000)
            self.assertEqual(saved.json()[0]["pay_conversion"]["multiplier_display"], "x4.0")
        self.assertEqual(self.repo.audit_log, [])

    def test_staff_evaluation_rejects_unconfirmed_and_unassigned_document_pay(self) -> None:
        app = self.caseworker_app()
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

    def test_audit_hash_chain_detects_tampering_and_session_expires(self) -> None:
        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            self.repo.record_audit_event(
                "public",
                "pa",
                date(2026, 11, 29),
                datetime.now(UTC),
                {"member_count": 1},
                {"status": "ELIGIBLE"},
                ["7 CFR sec. 273.10"],
            )
        self.assertTrue(self.repo.verify_audit_chain().valid)
        self.repo.audit_log[0]["decision_output"]["status"] = "INELIGIBLE"
        broken: AuditChainVerificationReport = self.repo.verify_audit_chain()
        self.assertFalse(broken.valid)
        self.assertEqual(broken.first_broken_sequence_id, 1)

        store = StaffWorkspaceStore()
        principal = StaffPrincipal(subject="staff-a", role="caseworker", organization_id="org-a")
        session = store.start(self.repo, principal)
        reviewer = StaffPrincipal(subject="reviewer-a", role="reviewer", organization_id="org-a")
        shared_session = store.start(self.repo, reviewer)
        self.assertEqual(shared_session.session_id, session.session_id)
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
        other_org_session = store.start(self.repo, other)
        self.assertNotEqual(other_org_session.session_id, session.session_id)
        session.last_activity -= timedelta(minutes=31)
        with self.assertRaises(KeyError):
            with store.open(self.repo, principal):
                pass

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



if __name__ == "__main__":
    unittest.main()
