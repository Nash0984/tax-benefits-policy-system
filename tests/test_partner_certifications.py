"""Real PostgreSQL integration checks; only run against an explicit temporary test socket."""

from __future__ import annotations

import os
import unittest
from datetime import date
from pathlib import Path
from uuid import uuid4

import psycopg
from pydantic import ValidationError

from policy_system.partners import (
    CertificationCorrection,
    CertificationFacts,
    CertificationReview,
    CertificationSubmission,
    PartnerOrganizationRequest,
    PartnerRecordConflict,
    PostgresPartnerStore,
    UnsupportedPartnerJurisdiction,
)
from policy_system.repository import PolicyRepository
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.staff_auth import StaffPrincipal
from policy_system.staleness import audit_parameter_windows, check_regulatory_sources

SOCKET = os.environ.get("POLICY_PARTNER_TEST_SOCKET", "")


class PartnerInputTests(unittest.TestCase):
    def test_invalid_dates_hours_ssn_and_extra_content_are_rejected(self) -> None:
        base = dict(
            case_reference="case_A", activity="training", start_date="2026-11-01",
            end_date="2026-11-30", hours=20, evidence_reference="reference_A", attested=True,
        )
        for change in (
            {"hours": 745}, {"hours": 2.5}, {"end_date": "2026-12-01"},
            {"start_date": "2026-12-01"}, {"hours": 721},
            {"case_reference": "123-45-6789"}, {"raw_document": "not permitted"},
            {"attested": False},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                CertificationFacts(**(base | change))


@unittest.skipUnless(
    SOCKET.startswith("/tmp/policy-partner-pg."), "Requires isolated temporary PostgreSQL"
)
class PartnerPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.connection = psycopg.connect(
            host=SOCKET, port=55439, user="runner", dbname="postgres", autocommit=True,
        )
        migrations = Path("src/policy_system/migrations")
        for name in (
            "001_schema.sql", "002_seed_programs.sql", "004_partner_certifications.sql",
            "014_app_reference_data.sql", "016_partner_certification_jurisdictions.sql",
        ):
            cls.connection.execute((migrations / name).read_text())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.connection.close()

    def setUp(self) -> None:
        self.transaction = self.connection.transaction(force_rollback=True)
        self.transaction.__enter__()
        self.store = PostgresPartnerStore(self.connection)
        self.supervisor = StaffPrincipal("supervisor", "supervisor", "org_TestAgency")
        self.partner = StaffPrincipal("partner", "partner", "org_TestPartner")
        self.other = StaffPrincipal("other", "supervisor", "org_OtherAgency")
        self.owner = StaffPrincipal("owner", "owner", "org_TestAgency")
        self.organization = PartnerOrganizationRequest(
            partner_org_id="org_TestPartner", display_name="Test organization",
            jurisdiction="pa", retention_months=36,
            retention_basis="Test fixture schedule", retention_confirmed=True,
        )
        self.store.register(self.supervisor, self.organization)
        self.store.set_status(
            self.supervisor, "org_TestPartner", "active", "Verified test membership"
        )
        self.facts = CertificationFacts(
            case_reference="case_A", activity="training", start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30), hours=20,
            evidence_reference="reference_A", attested=True,
        )
        self.submission = CertificationSubmission(
            agency_org_id="org_TestAgency", request_id=uuid4(), facts=self.facts
        )

    def tearDown(self) -> None:
        self.transaction.__exit__(None, None, None)

    def test_organization_scope_and_owner_exclusion(self) -> None:
        record = self.store.submit(self.partner, self.submission)
        self.assertEqual(self.store.certifications(self.other), [])
        self.assertEqual(len(self.store.certifications(self.supervisor)), 1)
        with self.assertRaises(PermissionError):
            self.store.certifications(self.owner)
        stranger = StaffPrincipal("stranger", "partner", "org_Stranger")
        with self.assertRaises(PermissionError):
            self.store.submit(stranger, self.submission)
        with self.assertRaises(PartnerRecordConflict):
            self.store.review(self.other, record["certification_id"], CertificationReview(
                revision=1, decision="approved", explanation="No cross-organization access"
            ))

    def test_retry_is_idempotent_and_changed_facts_conflict(self) -> None:
        first = self.store.submit(self.partner, self.submission)
        second = self.store.submit(self.partner, self.submission)
        self.assertEqual(first["certification_id"], second["certification_id"])
        changed = self.submission.model_copy(update={
            "facts": self.facts.model_copy(update={"hours": 21}),
        })
        with self.assertRaises(PartnerRecordConflict):
            self.store.submit(self.partner, changed)
        self.assertEqual(len(self.store.certifications(self.partner)), 1)

    def test_review_correction_and_stale_revision(self) -> None:
        original = self.store.submit(self.partner, self.submission)
        record_id = original["certification_id"]
        correction = self.store.review(self.supervisor, record_id, CertificationReview(
            revision=1, decision="needs_correction", explanation="Correct the reported hours"
        ))
        self.assertEqual(correction["revision"], 2)
        with self.assertRaises(PartnerRecordConflict):
            self.store.correct(self.partner, record_id, CertificationCorrection(
                revision=1, facts=self.facts
            ))
        corrected = self.store.correct(self.partner, record_id, CertificationCorrection(
            revision=2, facts=self.facts.model_copy(update={"hours": 24})
        ))
        self.assertEqual(corrected["status"], "pending")
        reviewed = self.store.review(self.supervisor, record_id, CertificationReview(
            revision=3, decision="approved", explanation="Evidence reference reviewed"
        ))
        self.assertEqual(reviewed["facts"]["hours"], 24)
        self.assertEqual(len(reviewed["review_history"]), 3)
        self.assertEqual(reviewed["status"], "approved")
        with self.assertRaises(PartnerRecordConflict):
            self.store.review(self.supervisor, record_id, CertificationReview(
                revision=4, decision="approved", explanation="Cannot review twice"
            ))

    def test_independent_review_and_suspension(self) -> None:
        original = self.store.submit(self.partner, self.submission)
        self_reviewer = StaffPrincipal(self.partner.subject, "supervisor", "org_TestAgency")
        with self.assertRaises(PartnerRecordConflict):
            self.store.review(self_reviewer, original["certification_id"], CertificationReview(
                revision=1, decision="approved", explanation="Cannot review own submission"
            ))
        self.store.set_status(
            self.supervisor, "org_TestPartner", "suspended", "Verification withdrawn"
        )
        with self.assertRaises(PermissionError):
            another = self.submission.model_copy(update={"request_id": uuid4()})
            self.store.submit(self.partner, another)
        self.assertEqual(self.store.certifications(self.partner), [])
        self.assertEqual(len(self.store.certifications(self.supervisor)), 1)

    def test_retention_preview_holds_and_actual_deletion(self) -> None:
        held = self.store.submit(self.partner, self.submission)
        due = self.store.submit(
            self.partner, self.submission.model_copy(update={"request_id": uuid4()})
        )
        future = self.store.submit(
            self.partner, self.submission.model_copy(update={"request_id": uuid4()})
        )
        self.connection.execute(
            "UPDATE partner_certifications SET delete_after = now() - interval '1 second'"
            " WHERE certification_id = ANY(%s::uuid[])",
            ([held["certification_id"], due["certification_id"]],),
        )
        self.store.set_hold(self.supervisor, held["certification_id"], True)
        self.assertEqual(self.store.purge_due(), 1)
        self.assertEqual(len(self.store.certifications(self.partner)), 3)
        self.assertEqual(self.store.purge_due(execute=True), 1)
        remaining = {r["certification_id"] for r in self.store.certifications(self.partner)}
        self.assertEqual(remaining, {held["certification_id"], future["certification_id"]})
        self.assertEqual(self.store.purge_due(execute=True), 0)

    def test_only_approved_records_reach_the_work_requirement_count(self) -> None:
        medicaid = self.facts.model_copy(update={
            "program": "Medicaid", "activity": "work", "hours": 50,
        })
        approved = self.store.submit(self.partner, self.submission.model_copy(update={
            "request_id": uuid4(), "facts": medicaid,
        }))
        self.store.submit(self.partner, self.submission)
        self.store.review(self.supervisor, approved["certification_id"], CertificationReview(
            revision=1, decision="approved", explanation="Employer hours reference checked"
        ))
        counted = self.store.approved_activity(self.supervisor, "case_A")
        self.assertEqual([r.certification_id for r in counted],
                         [str(approved["certification_id"])])
        self.assertEqual((counted[0].program, counted[0].month, counted[0].hours),
                         ("Medicaid", "2026-11", 50))
        self.assertEqual(self.store.approved_activity(self.other, "case_A"), [])
        with self.assertRaises(PermissionError):
            self.store.approved_activity(self.partner, "case_A")

    def test_medicaid_records_are_refused_for_a_territory_partner(self) -> None:
        self.connection.execute(
            """INSERT INTO partner_organizations
               (agency_org_id, partner_org_id, display_name, jurisdiction, status,
                retention_months, retention_basis)
               VALUES ('org_TestAgency', 'org_TerritoryPartner', 'Territory fixture', 'pr',
                       'active', 36, 'Test fixture schedule')"""
        )
        territory = StaffPrincipal("territory", "partner", "org_TerritoryPartner")
        medicaid = self.facts.model_copy(update={"program": "Medicaid", "activity": "work"})
        with self.assertRaises(UnsupportedPartnerJurisdiction):
            self.store.submit(territory, self.submission.model_copy(update={"facts": medicaid}))
        self.store.submit(territory, self.submission)

    def test_policy_adapters_agree_on_all_seed_records_and_linked_chapters(self) -> None:
        repo = PolicyRepository(self.connection)
        seed = SeedSqlMemoryRepository()
        self.assertEqual(len(repo.list_parameter_versions()), len(seed.list_parameter_versions()))
        self.assertEqual(len(repo.list_chapter_versions()), len(seed.list_chapter_versions()))
        self.assertEqual(
            audit_parameter_windows(repo, date(2026, 12, 1)).counts,
            audit_parameter_windows(seed, date(2026, 12, 1)).counts,
        )
        report = check_regulatory_sources(repo, date(2026, 12, 1), live=False)
        self.assertEqual(report.live_api_status, "NOT_REQUESTED")
        self.assertTrue(report.findings)
