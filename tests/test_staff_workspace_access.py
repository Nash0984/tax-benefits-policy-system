"""Isolated server authorization tests; these do not establish a real Auth0 login."""
from __future__ import annotations

import io
import json
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.repository import ChapterRevisionDraft
from policy_system.seed_repository import SeedSqlMemoryRepository

SEED = Path(__file__).resolve().parents[1] / "src/policy_system/migrations/002_seed_programs.sql"


class StaticSourceRetriever:
    def __init__(self, sources: dict[str, str]) -> None:
        self.sources = sources

    def retrieve_text(self, url: str) -> str:
        return self.sources[url]


class StaffWorkspaceAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        image = Image.new("RGB", (1600, 500), "white")
        ImageDraw.Draw(image).text(
            (40, 100), "Gross Pay $250.00 Weekly",
            font=ImageFont.load_default(size=80), fill="black",
        )
        output = io.BytesIO()
        image.save(output, format="PNG")
        cls.document = output.getvalue()

    def setUp(self) -> None:
        env = patch.dict(os.environ, {
            "AUTH0_DOMAIN": "identity.auth0.com",
            "AUTH0_CLIENT_ID": "unit-client",
            "AUTH0_CLIENT_SECRET": "unit-client-secret",
            "SESSION_SECRET": "test-session-secret-not-for-deployment",
            "APP_BASE_URL": "https://testserver",
            "AUTH0_AUDIENCE": "https://testserver/api",
            "AUTH0_OWNER_ORGANIZATION_ID": "org-a",
            "POLICY_SYSTEM_AUDIT_LOGGING": "0",
        })
        env.start()
        self.addCleanup(env.stop)
        jwks = patch("policy_system.staff_auth._jwks_client")
        client = jwks.start()
        client.return_value.get_signing_key_from_jwt.return_value = SimpleNamespace(
            key=self.key.public_key(),
        )
        self.addCleanup(jwks.stop)
        self.repo = SeedSqlMemoryRepository(SEED)
        chapter = self.repo.get_chapter_by_slug(
            "pa-snap-bbce-200",
            date(2026, 11, 29),
            "pa",
        )
        assert chapter is not None
        source_retriever = StaticSourceRetriever(
            {chapter.source_url: chapter.verbatim_authority}
        )
        self.app, _ = create_app_and_mcp(
            lambda: PolicyService(self.repo, source_retriever=source_retriever)
        )
        self.clients: list[TestClient] = []
        self.addCleanup(lambda: [client.close() for client in self.clients])

    def browser(self, role: str, subject: str, organization: str = "org-a") -> TestClient:
        now = datetime.now(UTC)
        claims = {
            "iss": "https://identity.auth0.com/", "aud": "https://testserver/api",
            "sub": subject, "sid": "session-" + subject, "exp": now + timedelta(minutes=5),
            "iat": now, "org_id": organization, "permissions": ["staff:" + role],
        }
        token = jwt.encode(claims, self.key, algorithm="RS256")
        client = TestClient(
            self.app, base_url="https://testserver",
            headers={"Authorization": "Bearer " + token},
        )
        self.clients.append(client)
        return client

    def start(self, client: TestClient) -> None:
        response = client.post("/api/v1/staff/session")
        self.assertEqual(response.status_code, 200, response.text)
        cookie = response.headers["set-cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("SameSite=strict", cookie)

    def test_shared_workspace_visibility_review_actions_and_clearing(self) -> None:
        worker = self.browser("caseworker", "worker")
        worker2 = self.browser("caseworker", "worker2")
        reviewer = self.browser("reviewer", "reviewer")
        reviewer2 = self.browser("reviewer", "reviewer2")
        supervisor = self.browser("supervisor", "supervisor")
        owner = self.browser("owner", "owner")
        outsider = self.browser("supervisor", "outsider", "org-b")
        for client in (worker, worker2, reviewer, reviewer2, supervisor, owner, outsider):
            self.start(client)
        uploaded = worker.post(
            "/api/v1/staff/documents", content=self.document,
            headers={"Content-Type": "image/png", "X-Evidence-Scope": json.dumps({
                "intake_id": worker.post("/api/v1/staff/intakes").json()["intake_id"],
                "member_id": "member-1", "fact_reference": "job-1",
                "fact_period_start": "2026-11-01", "fact_period_end": "2026-11-30",
            })},
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        document_id = uploaded.json()["document_id"]
        self.assertEqual(len(worker.get("/api/v1/staff/documents").json()), 1)
        for client in (worker2, reviewer, outsider):
            self.assertEqual(client.get("/api/v1/staff/documents").json(), [])
        for client in (owner, supervisor):
            self.assertEqual(len(client.get("/api/v1/staff/documents").json()), 1)
        confirm_url = f"/api/v1/staff/documents/{document_id}/confirm"
        facts = {
            "confirmed": True, "gross_pay_cents": 25000, "pay_frequency": "weekly",
            "evidence_revision": uploaded.json()["evidence_revision"],
        }
        self.assertEqual(worker2.post(confirm_url, json=facts).status_code, 403)
        self.assertEqual(worker.post(confirm_url, json=facts).status_code, 200)
        sample_url = "/api/v1/staff/review-queue/sample"
        sample = {"sample_size": 1, "reviewer_subject": "reviewer"}
        self.assertEqual(worker.post(sample_url, json=sample).status_code, 403)
        sampled = supervisor.post(sample_url, json=sample)
        self.assertEqual(sampled.status_code, 200, sampled.text)
        self.assertEqual(sampled.json()["document_ids"], [document_id])
        self.assertEqual(len(reviewer.get("/api/v1/staff/documents").json()), 1)
        self.assertEqual(reviewer2.get("/api/v1/staff/documents").json(), [])
        self.assertEqual(worker.post(confirm_url, json=facts).status_code, 409)
        decision = f"/api/v1/staff/review-queue/{document_id}/decision"
        payload = {"decision": "correction_required", "note": "Recheck pay frequency."}
        self.assertEqual(reviewer2.post(decision, json=payload).status_code, 403)
        self.assertEqual(reviewer.post(decision, json=payload).status_code, 200)
        action = supervisor.post("/api/v1/staff/corrective-actions", json={
            "document_id": document_id, "action": "Verify pay frequency against the document.",
        })
        self.assertEqual(action.status_code, 200, action.text)
        resolved = owner.post(
            f"/api/v1/staff/corrective-actions/{document_id}/resolve",
            json={"status": "resolved"},
        )
        self.assertEqual(resolved.status_code, 200, resolved.text)
        report = owner.get("/api/v1/staff/reports")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["actions"][0]["status"], "resolved")
        # Leaving one browser must not erase the organization's shared work.
        self.assertEqual(worker.delete("/api/v1/staff/session").status_code, 200)
        self.assertNotIn("policy_staff_session", worker.cookies)
        self.assertEqual(supervisor.get("/api/v1/staff/session").json()["document_count"], 1)
        self.assertEqual(reviewer.post("/api/v1/staff/workspace/clear").status_code, 403)
        self.assertEqual(supervisor.post("/api/v1/staff/workspace/clear").status_code, 200)
        self.assertEqual(owner.get("/api/v1/staff/session").status_code, 401)
        self.start(owner)
        self.assertEqual(owner.get("/api/v1/staff/documents").json(), [])
        self.assertEqual(owner.post("/api/v1/staff/workspace/clear").status_code, 200)
        self.assertEqual(len(self.repo.audit_log), 0)

    def test_staff_reassessment_uses_transient_snap_recertification_facts(self) -> None:
        worker = self.browser("caseworker", "worker")
        self.start(worker)
        uploaded = worker.post(
            "/api/v1/staff/documents", content=self.document,
            headers={"Content-Type": "image/png"},
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        document_id = uploaded.json()["document_id"]
        transient_amount = 105_001

        response = worker.post(
            f"/api/v1/staff/documents/{document_id}/reassess",
            json={
                "program": "SNAP",
                "jurisdiction": "pa",
                "as_of_date": "2026-12-03",
                "verification_purpose": "gross_nonexempt_income",
                "case_stage": "recertification",
                "document_type": "paystub",
                "candidate_fields": {"gross_pay_cents": 25_000},
                "pay_frequency": "weekly",
                "case_facts": {
                    "income_source_changed": False,
                    "prior_income_cents": 100_000,
                    "current_income_cents": transient_amount,
                    "information_incomplete": False,
                    "information_inaccurate": False,
                    "information_inconsistent": False,
                    "information_outdated": False,
                },
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        assessment = body["verification_assessment"]
        self.assertEqual(
            assessment["case_fact_assessments"][0]["status"],
            "VERIFICATION_TRIGGERED",
        )
        self.assertNotIn("case_facts", body)
        self.assertNotIn(str(transient_amount), response.text)
        self.assertEqual(len(self.repo.audit_log), 0)

    def test_navigator_admin_and_public_cannot_open_staff_records(self) -> None:
        for role in (
            "navigator", "admin", "member", "org:owner", "org:caseworker",
            "org:reviewer", "org:supervisor", "org:partner", "org:navigator",
            "org:admin", "org:member",
        ):
            client = self.browser(role, role.replace(":", "-"))
            self.assertEqual(client.post("/api/v1/staff/session").status_code, 403)
            self.assertEqual(client.get("/api/v1/staff/documents").status_code, 403)
        anonymous = TestClient(self.app, base_url="https://testserver")
        self.addCleanup(anonymous.close)
        self.assertEqual(anonymous.post("/api/v1/staff/session").status_code, 401)
        services = anonymous.get("/api/v1/navigator/services")
        self.assertEqual(services.status_code, 200)
        self.assertEqual(len(services.json()), 4)
        self.assertEqual(len({tuple(s["steps"]) for s in services.json()}), 4)
        invalid = anonymous.post("/api/v1/chat", json={
            "message": "What does SNAP cover?", "audience": "navigator", "service_area": "unlisted",
        })
        self.assertEqual(invalid.status_code, 422)

    def test_idle_expiry_and_invalid_tokens_are_rejected(self) -> None:
        worker = self.browser("caseworker", "worker")
        self.start(worker)
        with patch("policy_system.document_intelligence.datetime") as clock:
            clock.now.return_value = datetime.now(UTC) + timedelta(minutes=31)
            self.assertEqual(worker.get("/api/v1/staff/session").status_code, 401)
        now = datetime.now(UTC)
        claims = {
            "iss": "https://identity.auth0.com/", "aud": "https://testserver/api",
            "sub": "worker", "sid": "session-worker", "exp": now - timedelta(minutes=2),
            "org_id": "org-a", "permissions": ["staff:owner"],
        }
        expired = jwt.encode(claims, self.key, algorithm="RS256")
        self.assertEqual(worker.get(
            "/api/v1/staff/me", headers={"Authorization": "Bearer " + expired},
        ).status_code, 401)
        claims["exp"] = now + timedelta(minutes=2)
        claims["aud"] = "https://unapproved.example.test"
        wrong_origin = jwt.encode(claims, self.key, algorithm="RS256")
        self.assertEqual(worker.get(
            "/api/v1/staff/me", headers={"Authorization": "Bearer " + wrong_origin},
        ).status_code, 401)
        claims["aud"] = "https://testserver/api"
        claims.pop("permissions")
        claims["role"] = "owner"
        claims["org"] = {"id": "org-a", "rol": "owner"}
        unsupported = jwt.encode(claims, self.key, algorithm="RS256")
        self.assertEqual(worker.get(
            "/api/v1/staff/me", headers={"Authorization": "Bearer " + unsupported},
        ).status_code, 403)

    def test_only_owner_in_trusted_organization_can_publish(self) -> None:
        from datetime import date

        chapter = self.repo.get_chapter_by_slug("pa-snap-bbce-200", date(2026, 11, 29), "pa")
        assert chapter is not None
        fields = chapter.model_dump(mode="json")
        draft = {name: fields[name] for name in ChapterRevisionDraft.model_fields}
        parameter = next(
            item for item in self.repo.list_chapter_parameters(
                chapter.chapter_id, date(2026, 11, 29),
            )
            if item.param_key == "snap_gross_limit_bps" and item.dimension == "default"
        )
        payload = {"draft": draft, "parameter_candidates": [{
            "jurisdiction_code": chapter.jurisdiction_code,
            "param_key": parameter.param_key,
            "dimension": parameter.dimension,
            "value_int": parameter.value_int,
            "unit": parameter.unit,
            "effective_from": draft["effective_from"],
            "effective_to": draft["effective_to"],
            "citation": chapter.citation,
            "source_quote": chapter.verbatim_authority,
            "source_url": chapter.source_url,
        }]}
        for role in ("caseworker", "reviewer", "supervisor", "navigator", "admin"):
            response = self.browser(role, role).post("/api/v1/studio/chapters", json=payload)
            self.assertEqual(response.status_code, 403, (role, response.text))
        foreign_owner = self.browser("owner", "foreign-owner", "org-b")
        self.assertFalse(foreign_owner.get("/api/v1/staff/me").json()["can_publish_policy"])
        self.assertEqual(
            foreign_owner.post("/api/v1/studio/chapters", json=payload).status_code, 403,
        )
        owner = self.browser("owner", "owner")
        self.assertTrue(owner.get("/api/v1/staff/me").json()["can_publish_policy"])
        invalid = dict(payload, candidate_params={"snap_gross_limit_bps": 9000})
        self.assertEqual(owner.post("/api/v1/studio/chapters", json=invalid).status_code, 400)
        saved = owner.post("/api/v1/studio/chapters", json=payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertNotEqual(saved.json()["chapter_id"], chapter.chapter_id)
        self.assertEqual(saved.json()["verbatim_authority"], chapter.verbatim_authority)

    def test_service_guidance_changes_without_changing_eligibility(self) -> None:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        payload = {
            "audience": "navigator",
            "members": [{"person_id": "member", "age": 30, "is_primary_applicant": True}],
            "case": {"jurisdiction": "pa", "as_of_date": "2026-11-29"},
        }
        baseline = client.post("/api/v1/evaluate/ephemeral", json=payload)
        self.assertEqual(baseline.status_code, 200, baseline.text)
        steps = []
        for service in ("snap_outreach", "aca_navigation", "benefits_access", "vita"):
            response = client.post(
                "/api/v1/evaluate/ephemeral", json=dict(payload, service_area=service),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["program_cards"], baseline.json()["program_cards"])
            guidance = response.json()["navigator_guidance"]
            self.assertEqual(guidance["service_area"], service)
            steps.append(tuple(guidance["steps"]))
        self.assertEqual(len(set(steps)), 4)


if __name__ == "__main__":
    unittest.main()
