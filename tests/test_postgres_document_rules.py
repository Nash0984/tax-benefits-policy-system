"""Document rule and reference data migrations on an isolated PostgreSQL server.

Ported from GitHub main's test_postgres_policy_publishing.py (its document rule and reference
data tests). Main's chapter publication tests in that file exercise typed parameter
replacement, which 4.4.0's publish_chapter_revision does not offer; they are not ported here.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class PostgresDocumentRuleMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.initdb = shutil.which("initdb")
        cls.pg_ctl = shutil.which("pg_ctl")
        if not cls.initdb or not cls.pg_ctl:
            raise unittest.SkipTest(
                "PostgreSQL server tools are required for publication integration tests."
            )
        from isolated_postgres import postgres_subprocess_env

        cls.pg_env = postgres_subprocess_env()
        cls.directory = tempfile.TemporaryDirectory(prefix="document-rules-postgres-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        cls.data = cls.root / "data"
        subprocess.run(
            [cls.initdb, "-D", str(cls.data), "-U", "policy_test",
             "--auth-local=trust", "--auth-host=reject",
             "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True, text=True, env=cls.pg_env,
        )
        subprocess.run(
            [cls.pg_ctl, "-D", str(cls.data), "-l", str(cls.root / "server.log"),
             "-o", f"-F -k {cls.root} -p 55447 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True, text=True, env=cls.pg_env,
        )
        cls.addClassCleanup(cls.stop_server)
        cls.admin = psycopg.connect(
            host=str(cls.root), port=55447, dbname="postgres", user="policy_test", autocommit=True,
        )
        cls.addClassCleanup(cls.admin.close)

    @classmethod
    def stop_server(cls) -> None:
        subprocess.run(
            [cls.pg_ctl, "-D", str(cls.data), "-m", "fast", "-w", "stop"],
            check=True, capture_output=True, text=True, env=cls.pg_env,
        )

    def setUp(self) -> None:
        self.database = "document_rules_" + uuid.uuid4().hex
        self.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.database)))
        self.connection = psycopg.connect(
            host=str(self.root), port=55447, dbname=self.database,
            user="policy_test", autocommit=True,
        )
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            self.connection.execute((MIGRATIONS / name).read_text(), prepare=False)
        self.repo = PolicyRepository(self.connection)

    def tearDown(self) -> None:
        self.connection.close()
        self.admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def test_document_rule_migrations_match_seed_data_and_are_repeatable(self) -> None:
        paths = sorted(
            path for path in MIGRATIONS.glob("*.sql")
            if path.name.endswith("_document_verification_rules.sql")
        )
        self.assertEqual([path.name[:3] for path in paths], ["010", "011"])
        for _ in range(2):
            for path in paths:
                self.connection.execute(path.read_text(), prepare=False)
        seed = SeedSqlMemoryRepository()
        self.assertEqual(
            self.connection.execute(
                "SELECT count(*) FROM document_verification_rules"
            ).fetchone()[0],
            len(seed.document_verification_rules),
        )
        for expected, _, _ in seed.document_verification_rules:
            for on in (
                expected.effective_from - timedelta(days=1),
                expected.effective_from,
                *((expected.effective_to,) if expected.effective_to else ()),
            ):
                args = {
                    "program": expected.program,
                    "jurisdiction": expected.jurisdiction_code,
                    "as_of": on,
                    "verification_purpose": expected.verification_purpose,
                    "case_stage": expected.case_stage,
                }
                actual = self.repo.list_document_verification_rules(**args)
                wanted = seed.list_document_verification_rules(**args)
                self.assertEqual(
                    [rule.model_dump() for rule in actual],
                    [rule.model_dump() for rule in wanted],
                )

    def test_app_reference_data_in_postgres_matches_the_seed_and_is_repeatable(self) -> None:
        # Navigation rows come from 014 and the partner list from 005. db-sync runs every
        # numbered migration on each sync, so running them twice must change nothing.
        names = ("005_partner_certifications.sql", "014_brand_settings_and_site_navigation.sql")
        for _ in range(2):
            for name in names:
                self.connection.execute((MIGRATIONS / name).read_text(), prepare=False)
            seed = SeedSqlMemoryRepository().read_app_reference_data()
            stored = self.repo.read_app_reference_data()
            self.assertEqual(stored, seed)
            self.assertEqual(len(stored.goal_sections), 6)
            self.assertIn("me", stored.partner_jurisdictions)

    def test_state_income_tax_schedule_migration_is_repeatable(self) -> None:
        migration = (MIGRATIONS / "037_state_income_tax_schedules_by_tax_year.sql").read_text()
        query = """
            SELECT count(*), count(DISTINCT effective_period), min(value_int), max(value_int)
            FROM parameters
            WHERE jurisdiction_code = 'al'
              AND param_key = 'state_pit_bracket_rate_ppm'
              AND dimension = 'b1'
              AND upper_inf(recorded_period);
        """
        self.connection.execute(migration, prepare=False)
        first = self.connection.execute(query).fetchone()
        self.assertEqual(first, (4, 4, 20000, 20000))

        self.connection.execute(migration, prepare=False)
        second = self.connection.execute(query).fetchone()
        self.assertEqual(second, first)

    def test_reference_data_file_tables_match_the_seed(self) -> None:
        for name in (
            "010_document_verification_rules.sql",
            "011_recovered_document_verification_rules.sql",
            "013_reference_data_files.sql",
        ):
            self.connection.execute((MIGRATIONS / name).read_text(), prepare=False)
        seed = SeedSqlMemoryRepository()
        self.assertEqual(self.repo.list_approved_source_hosts(), seed.list_approved_source_hosts())
        self.assertEqual(
            self.repo.list_verification_rule_approved_additions(),
            seed.list_verification_rule_approved_additions(),
        )
        stored = self.repo.read_glossary_bundle()
        self.assertEqual(stored, seed.read_glossary_bundle())
        self.assertEqual(len(stored["entries"]), 115)
        # The reference data migration can run again without duplicating rows.
        self.connection.execute((MIGRATIONS / "013_reference_data_files.sql").read_text(),
                                prepare=False)
        self.assertEqual(self.repo.read_glossary_bundle(), stored)

    def test_recovered_rule_migration_preserves_existing_records_and_scope_warnings(self) -> None:
        self._exercise_recovered_rule_migration(with_conflicting_id=False)

    def test_recovered_rule_migration_rejects_conflicting_id_without_overwriting(self) -> None:
        self._exercise_recovered_rule_migration(with_conflicting_id=True)

    def _exercise_recovered_rule_migration(self, *, with_conflicting_id: bool) -> None:
        self.connection.execute(
            (MIGRATIONS / "010_document_verification_rules.sql").read_text(), prepare=False,
        )

        def snapshot() -> dict[str, dict]:
            # Whole rows include recorded/effective periods, JSON additions, and checksum.
            return dict(self.connection.execute(
                "SELECT rule_id::text, to_jsonb(r) FROM document_verification_rules AS r"
            ).fetchall())

        packaged = {
            rule.rule_id: rule
            for rule, _, _ in SeedSqlMemoryRepository().document_verification_rules
        }
        installed = snapshot()
        self.assertEqual(len(installed), 42)
        recovered = {
            rule_id: rule for rule_id, rule in packaged.items() if rule_id not in installed
        }
        self.assertEqual(len(recovered), 13)
        self.assertTrue(set(installed).isdisjoint(recovered))

        scope_warning = (
            "Federal SNAP baseline only; state and local document procedures are not encoded."
        )
        warned = self.connection.execute(
            """
            UPDATE document_verification_rules
            SET rule_definition = rule_definition || %s::jsonb
            WHERE program = 'SNAP' AND case_stage = 'initial_application'
              AND rule_definition ? 'source_boundary'
              AND NOT rule_definition ? 'source_scope'
            RETURNING rule_id::text
            """,
            (Jsonb({"source_scope": scope_warning}),),
        ).fetchall()
        self.assertEqual(len(warned), 6)
        with_scope = snapshot()
        for rule_id, in warned:
            self.assertEqual(
                with_scope[rule_id]["rule_definition"],
                packaged[rule_id].rule_definition | {"source_scope": scope_warning},
            )

        conflicting_id = None
        if with_conflicting_id:
            conflicting_id, expected = next(iter(recovered.items()))
            # A deliberately different definition under a real migration-011 target ID.
            definition = expected.rule_definition | {
                "additional_definition_field": {"preserve": True}
            }
            self.connection.execute(
                """
                INSERT INTO document_verification_rules (
                    rule_id, rule_key, program, jurisdiction_code, verification_purpose,
                    case_stage, effective_period, recorded_period, rule_definition,
                    citation, source_quote, source_url, checked_date
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, daterange(%s, %s, '[)'),
                    tstzrange(%s, NULL, '[)'), %s, %s, %s, %s, %s
                )
                """,
                (
                    expected.rule_id, expected.rule_key, expected.program,
                    expected.jurisdiction_code, expected.verification_purpose,
                    expected.case_stage, expected.effective_from, expected.effective_to,
                    datetime(2026, 1, 1, tzinfo=UTC), Jsonb(definition),
                    expected.citation, expected.source_quote, expected.source_url,
                    expected.checked_date,
                ),
            )

        before = snapshot()
        self.assertEqual(len(before), 42 + int(with_conflicting_id))
        self.assertEqual(
            set(before) & set(recovered),
            {conflicting_id} if with_conflicting_id else set(),
        )
        migration = (MIGRATIONS / "011_recovered_document_verification_rules.sql").read_text()
        first_run = None
        for run in (1, 2):
            with self.subTest(with_conflicting_id=with_conflicting_id, run=run):
                if with_conflicting_id:
                    try:
                        with self.assertRaises(psycopg.errors.UniqueViolation) as raised:
                            self.connection.execute(migration, prepare=False)
                        self.assertEqual(raised.exception.sqlstate, "23505")
                        self.assertIn(
                            "existing verification rules differ",
                            raised.exception.diag.message_primary,
                        )
                        self.assertIn(conflicting_id, raised.exception.diag.message_detail)
                    finally:
                        self.connection.rollback()
                    self.assertEqual(snapshot(), before)
                    continue
                self.connection.execute(migration, prepare=False)
                after = snapshot()
                self.assertEqual(set(after), set(before) | set(recovered))
                self.assertEqual(len(after), 55)
                self.assertEqual({rule_id: after[rule_id] for rule_id in before}, before)
                for rule_id, expected in recovered.items():
                    actual = {
                        rule.rule_id: rule for rule in self.repo.list_document_verification_rules(
                            program=expected.program,
                            jurisdiction=expected.jurisdiction_code,
                            as_of=expected.effective_from,
                            verification_purpose=expected.verification_purpose,
                            case_stage=expected.case_stage,
                        )
                    }[rule_id]
                    self.assertEqual(actual.model_dump(), expected.model_dump())
                if first_run is None:
                    first_run = after
                else:
                    self.assertEqual(after, first_run)
