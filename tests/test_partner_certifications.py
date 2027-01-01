"""Partner certification records against a real, throwaway PostgreSQL cluster.

The PostgreSQL checks start their own cluster with ``initdb`` in a temporary folder and
stop it afterwards. They are skipped when ``initdb`` is not on PATH or the test runs as
root (``initdb`` refuses root).
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import unittest
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.partners.certification_records import (
    CertificationCorrection,
    CertificationFacts,
    CertificationReview,
    CertificationSubmission,
    PartnerOrganizationRequest,
    PartnerRecordConflict,
    PostgresPartnerStore,
    UnsupportedPartnerJurisdiction,
)
from policy_system.work_a_case.staff_principal import StaffPrincipal

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
POSTGRES_MIGRATIONS = (
    "001_schema.sql",
    "002_seed_programs.sql",
    "005_partner_certifications.sql",
    "006_maine_snap_chapter_correction.sql",
    # 020 adds the saved staff case workspaces, which 048 gives row rules.
    "020_staff_workspace_sessions.sql",
    # 027 adds 3 SSI exclusion rows for January to September 2025, which the seed repository also loads.
    "027_ssi_income_exclusions_from_january_2025.sql",
    # 028 splits 152 SNAP rows for Alaska, Hawaii, Guam and the Virgin Islands into FY2026 and FY2027.
    "028_snap_fy2026_amounts_alaska_hawaii_guam_virgin_islands.sql",
    # 029 splits the Virgin Islands and Ohio SNAP gross income limits by date (two more rows).
    "029_snap_gross_income_limits_virgin_islands_and_ohio.sql",
    "030_snap_gross_income_limit_quotes_from_the_usda_chart.sql",
    # 031 splits the DC parent and caretaker Medicaid limit at January 1, 2026 (one more row).
    "031_dc_medicaid_parent_caretaker_limit_from_january_2026.sql",
    "032_arkansas_165_percent_limit_is_for_elderly_or_disabled_households.sql",
    # 033 splits SNAP utility allowances at October 1, 2026 and adds two Nassau and Suffolk rows.
    "033_snap_utility_allowances_for_fy2027_from_each_agency.sql",
    # 034 adds 210 New York household credit rows.
    "034_new_york_household_credit_for_the_earned_income_credit.sql",
    # 035 gives the Medicare Savings resource limits and Part B premium one row a year.
    "035_medicare_savings_program_figures_by_year.sql",
    # 036 gives 39 SSI state supplements one row a year.
    "036_ssi_state_supplements_by_year.sql",
    # 037 gives state income tax schedules one set of rows a tax year.
    "037_state_income_tax_schedules_by_tax_year.sql",
    # 038 holds Maine's FY2026 utility allowances until its next rule is adopted.
    "038_maine_utility_allowances_until_its_next_rule_is_adopted.sql",
    # 039 gives unemployment maximums, wage bases and weeks one row a period.
    "039_unemployment_figures_by_period_from_each_agency.sql",
    # 040 gives paid leave figures one row a period, with each program's start date.
    "040_paid_leave_figures_by_period_from_each_agency.sql",
    # 041 gives the state median income one row for each federal fiscal year.
    "041_state_median_income_by_fiscal_year.sql",
    # 042 says the Virgin Islands 200 percent gross limit has no confirmed start date.
    "042_virgin_islands_gross_limit_start_date_is_not_confirmed.sql",
    # 043 puts 141 figure quotes in their source's own words.
    "043_figure_quotes_in_the_sources_own_words.sql",
    # 044 gives Philadelphia LOOP its 2025 income limits.
    "044_philadelphia_loop_2025_income_limits.sql",
    # 045 sets California's CHIP limit to 266 percent and adds New Mexico's limit from age 6.
    "045_chip_limits_by_child_age.sql",
    # 046 gives the federal CCDF co-payment cap its dates, January 2025 to July 13, 2026.
    "046_ccdf_copay_cap_until_it_was_rescinded.sql",
    "047_nevada_medicaid_pregnancy_limit_by_period.sql",
    # 048 gives the partner tables and saved workspaces row rules for the runtime role.
    "048_partner_and_workspace_records_kept_to_their_own_organization.sql",
    # 056 gives Utah and New Mexico their published 2027 unemployment figures.
    "056_utah_and_new_mexico_2027_unemployment_figures.sql",
    "057_savers_credit_limits_end_when_the_savers_match_starts.sql",
)
CAN_RUN_POSTGRES = shutil.which("initdb") is not None and os.geteuid() != 0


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

    def test_organization_ids_accept_agency_ids_and_reject_other_text(self) -> None:
        good: dict[str, Any] = dict(
            display_name="Test organization", jurisdiction="pa", retention_months=36,
            retention_basis="Test fixture schedule", retention_confirmed=True,
        )
        for org_id in ("phl-community-works", "org_TestPartner"):
            PartnerOrganizationRequest(partner_org_id=org_id, **good)
        for org_id in ("", "-starts-with-dash", "has space", "x" * 101):
            with self.subTest(org_id=org_id), self.assertRaises(ValidationError):
                PartnerOrganizationRequest(partner_org_id=org_id, **good)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@unittest.skipUnless(CAN_RUN_POSTGRES, "Needs initdb on PATH and a non-root user")
class PartnerPostgresTests(unittest.TestCase):
    connection: Any
    cluster: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        import psycopg
        from isolated_postgres import postgres_subprocess_env

        cls.pg_env = postgres_subprocess_env()
        cls.cluster = tempfile.TemporaryDirectory(prefix="partner-pg-")
        data = Path(cls.cluster.name) / "data"
        cls.port = _free_port()
        subprocess.run(
            ["initdb", "-D", str(data), "-U", "runner", "--auth=trust", "-E", "UTF8"],
            check=True, capture_output=True, env=cls.pg_env,
        )
        subprocess.run(
            ["pg_ctl", "-D", str(data), "-w", "-l", str(Path(cls.cluster.name) / "log"),
             "-o", f"-k {cls.cluster.name} -p {cls.port} -c listen_addresses=''", "start"],
            check=True, capture_output=True, env=cls.pg_env,
        )
        cls.connection = psycopg.connect(
            host=cls.cluster.name, port=cls.port, user="runner", dbname="postgres",
            autocommit=True,
        )
        cls.connection.execute("SET client_min_messages = warning")
        for name in POSTGRES_MIGRATIONS:
            cls.connection.execute((MIGRATIONS / name).read_text("utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.connection.close()
        subprocess.run(
            ["pg_ctl", "-D", str(Path(cls.cluster.name) / "data"), "-w", "-m", "fast", "stop"],
            check=True, capture_output=True, env=cls.pg_env,
        )
        cls.cluster.cleanup()

    def setUp(self) -> None:
        self.transaction = self.connection.transaction(force_rollback=True)
        self.transaction.__enter__()
        self._choose_database_role()
        self.store = PostgresPartnerStore(lambda: nullcontext(self.connection))
        self.supervisor = StaffPrincipal("supervisor", "supervisor", "test-agency")
        self.partner = StaffPrincipal("partner", "partner", "test-partner")
        self.other = StaffPrincipal("other", "supervisor", "other-agency")
        self.owner = StaffPrincipal("owner", "owner", "test-agency")
        self.organization = PartnerOrganizationRequest(
            partner_org_id="test-partner", display_name="Test organization",
            jurisdiction="pa", retention_months=36,
            retention_basis="Test fixture schedule", retention_confirmed=True,
        )
        self.store.register(self.supervisor, self.organization)
        self.store.set_status(
            self.supervisor, "test-partner", "active", "Verified test membership"
        )
        self.facts = CertificationFacts(
            case_reference="case_A", activity="training", start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30), hours=20,
            evidence_reference="reference_A", attested=True,
        )
        self.submission = CertificationSubmission(
            agency_org_id="test-agency", request_id=uuid4(), facts=self.facts
        )

    def _choose_database_role(self) -> None:
        """These checks run as the cluster's superuser, which row rules do not apply to."""

    def tearDown(self) -> None:
        self.transaction.__exit__(None, None, None)

    def test_registration_rules(self) -> None:
        with self.assertRaises(PartnerRecordConflict):
            self.store.register(self.supervisor, self.organization)
        with self.assertRaises(UnsupportedPartnerJurisdiction):
            self.store.register(
                self.supervisor, self.organization.model_copy(update={"jurisdiction": "wy"})
            )
        with self.assertRaises(PermissionError):
            self.store.register(self.partner, self.organization)
        listed = self.store.organizations(self.supervisor)
        self.assertEqual([o["partner_org_id"] for o in listed], ["test-partner"])
        self.assertEqual(self.store.organizations(self.partner)[0]["status"], "active")

    def test_organization_scope_and_owner_exclusion(self) -> None:
        record = self.store.submit(self.partner, self.submission)
        self.assertEqual(self.store.certifications(self.other), [])
        self.assertEqual(len(self.store.certifications(self.supervisor)), 1)
        with self.assertRaises(PermissionError):
            self.store.certifications(self.owner)
        stranger = StaffPrincipal("stranger", "partner", "stranger-org")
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
        self_reviewer = StaffPrincipal(self.partner.subject, "supervisor", "test-agency")
        with self.assertRaises(PartnerRecordConflict):
            self.store.review(self_reviewer, original["certification_id"], CertificationReview(
                revision=1, decision="approved", explanation="Cannot review own submission"
            ))
        self.store.set_status(
            self.supervisor, "test-partner", "suspended", "Verification withdrawn"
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
        # The fixture row is written as the agency, which the row rules require.
        self.connection.execute("SELECT set_config('app.agency_id', 'test-agency', true)")
        self.connection.execute("SELECT set_config('app.role_code', 'supervisor', true)")
        self.connection.execute(
            """INSERT INTO partner_organizations
               (agency_org_id, partner_org_id, display_name, jurisdiction, status,
                retention_months, retention_basis)
               VALUES ('test-agency', 'territory-partner', 'Territory fixture', 'pr',
                       'active', 36, 'Test fixture schedule')"""
        )
        territory = StaffPrincipal("territory", "partner", "territory-partner")
        medicaid = self.facts.model_copy(update={"program": "Medicaid", "activity": "work"})
        with self.assertRaises(UnsupportedPartnerJurisdiction):
            self.store.submit(territory, self.submission.model_copy(update={"facts": medicaid}))
        self.store.submit(territory, self.submission)

    def test_repository_mixin_lends_pool_connections_to_the_store(self) -> None:
        repo = PolicyRepository(self.connection)
        store = repo.partner_store()
        self.assertEqual(len(store.certifications(self.supervisor)), 0)
        store.submit(self.partner, self.submission)
        self.assertEqual(len(self.store.certifications(self.supervisor)), 1)

    def test_postgres_and_seed_agree_on_parameters_and_corrected_maine_chapter(self) -> None:
        repo = PolicyRepository(self.connection)
        seed = SeedSqlMemoryRepository()
        self.assertEqual(
            len(repo.list_all_parameter_records()), len(seed.list_all_parameter_records())
        )
        self.assertEqual(len(repo.list_jurisdictions()), len(seed.list_jurisdictions()))
        as_of = date(2026, 12, 5)
        from_postgres = repo.get_chapter_by_slug("me-snap-bbce-and-options", as_of, "me")
        from_seed = seed.get_chapter_by_slug("me-snap-bbce-and-options", as_of, "me")
        assert from_postgres is not None and from_seed is not None
        self.assertEqual(from_postgres.public_summary, from_seed.public_summary)
        self.assertEqual(from_postgres.verbatim_authority, from_seed.verbatim_authority)
        self.assertIn("200%", from_postgres.public_summary)
        self.assertNotIn("130%", from_postgres.practitioner_guide)


if __name__ == "__main__":
    unittest.main()


class PartnerPostgresRuntimeRoleTests(PartnerPostgresTests):
    """The same checks as the application's own database role, which row rules apply to."""

    def _choose_database_role(self) -> None:
        self.connection.execute("SET LOCAL ROLE policy_app_runtime")

    def setUp(self) -> None:
        super().setUp()
        self.store.register(
            self.other,
            self.organization.model_copy(update={"partner_org_id": "other-partner"}),
        )

    def _count_as(self, table: str, organization: str, role: str) -> int:
        self.connection.execute("SELECT set_config('app.agency_id', %s, true)", (organization,))
        self.connection.execute("SELECT set_config('app.role_code', %s, true)", (role,))
        row = self.connection.execute(f"SELECT count(*) FROM {table}").fetchone()
        return int(row[0]) if row else 0

    def test_the_database_shows_each_organization_only_its_own_rows(self) -> None:
        self.store.submit(self.partner, self.submission)
        self.assertEqual(self._count_as("partner_organizations", "test-agency", "supervisor"), 1)
        self.assertEqual(self._count_as("partner_organizations", "other-agency", "supervisor"), 1)
        self.assertEqual(self._count_as("partner_organizations", "test-partner", "partner"), 1)
        self.assertEqual(self._count_as("partner_certifications", "test-agency", "supervisor"), 1)
        self.assertEqual(self._count_as("partner_certifications", "other-agency", "supervisor"), 0)
        self.assertEqual(self._count_as("partner_certifications", "other-partner", "partner"), 0)
        self.assertEqual(self._count_as("partner_certifications", "", ""), 0)
        self.assertEqual(self._count_as("partner_certifications", "", "retention_job"), 0)
        self.assertGreater(self._count_as("partner_certification_jurisdictions", "", ""), 0)

    def test_a_partner_cannot_write_a_record_for_another_partner(self) -> None:
        import psycopg

        self.connection.execute("SELECT set_config('app.agency_id', 'other-partner', true)")
        self.connection.execute("SELECT set_config('app.role_code', 'partner', true)")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.connection.transaction():
                self.connection.execute(
                    """INSERT INTO partner_certifications (agency_org_id, partner_org_id,
                       request_id, created_by, submitted_by, facts, delete_after)
                       VALUES ('test-agency', 'test-partner', gen_random_uuid(), 'x', 'x',
                       '{}', now() + interval '1 day')"""
                )

    def test_saved_workspaces_are_kept_to_their_organization(self) -> None:
        from types import SimpleNamespace

        from policy_system.work_a_case.staff_workspace.case_sessions import StaffWorkspaceStore

        repo = SimpleNamespace(_checkout=lambda: nullcontext(self.connection))
        workspaces = StaffWorkspaceStore()
        first = workspaces.start(repo, self.supervisor)
        workspaces.start(repo, self.other)
        self.assertEqual(workspaces.start(repo, self.supervisor).session_id, first.session_id)
        self.assertEqual(self._count_as("staff_workspace_sessions", "test-agency", ""), 1)
        self.assertEqual(self._count_as("staff_workspace_sessions", "nobody", ""), 0)
        row = self.connection.execute("SELECT count_staff_workspace_sessions()").fetchone()
        self.assertEqual(row[0] if row else None, 2)
        with workspaces.open(repo, self.other) as session:
            self.assertEqual(session.organization_id, "other-agency")
        workspaces.clear(repo, self.supervisor)
        row = self.connection.execute("SELECT count_staff_workspace_sessions()").fetchone()
        self.assertEqual(row[0] if row else None, 1)
