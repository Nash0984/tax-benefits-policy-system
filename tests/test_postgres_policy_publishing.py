"""Exercise publication against an isolated PostgreSQL instance, never an app database."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from policy_system.repository import ChapterRevisionDraft, ParameterRevisionDraft, PolicyRepository
from policy_system.seed_repository import SeedSqlMemoryRepository


class PostgresPolicyPublishingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.initdb = shutil.which("initdb")
        cls.pg_ctl = shutil.which("pg_ctl")
        if not cls.initdb or not cls.pg_ctl:
            raise unittest.SkipTest(
                "PostgreSQL server tools are required for publication integration tests."
            )
        cls.directory = tempfile.TemporaryDirectory(prefix="policy-publishing-postgres-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        cls.data = cls.root / "data"
        subprocess.run(
            [cls.initdb, "-D", str(cls.data), "-U", "policy_test",
             "--auth-local=trust", "--auth-host=reject",
             "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True, text=True,
        )
        subprocess.run(
            [cls.pg_ctl, "-D", str(cls.data), "-l", str(cls.root / "server.log"),
             "-o", f"-F -k {cls.root} -p 55439 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True, text=True,
        )
        cls.addClassCleanup(cls.stop_server)
        cls.admin = psycopg.connect(
            host=str(cls.root), port=55439, dbname="postgres", user="policy_test", autocommit=True,
        )
        cls.addClassCleanup(cls.admin.close)

    @classmethod
    def stop_server(cls) -> None:
        subprocess.run(
            [cls.pg_ctl, "-D", str(cls.data), "-m", "fast", "-w", "stop"],
            check=True, capture_output=True, text=True,
        )

    def setUp(self) -> None:
        self.database = "publication_" + uuid.uuid4().hex
        self.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.database)))
        self.connection = psycopg.connect(
            host=str(self.root), port=55439, dbname=self.database,
            user="policy_test", autocommit=True,
        )
        migrations = Path(__file__).resolve().parents[1] / "src/policy_system/migrations"
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            self.connection.execute((migrations / name).read_text(), prepare=False)
        self.repo = PolicyRepository(self.connection)
        self.as_of = date(2026, 11, 29)
        chapter = self.repo.get_chapter_by_slug("pa-snap-bbce-200", self.as_of, "pa")
        assert chapter is not None
        self.original = chapter
        self.parameter = next(
            item for item in self.repo.list_chapter_parameters(chapter.chapter_id, self.as_of)
            if item.param_key == "snap_gross_limit_bps" and item.dimension == "default"
        )
        source = chapter.verbatim_authority.replace("200%", "210%", 1)
        self.draft = ChapterRevisionDraft(**chapter.model_copy(update={
            "citation": chapter.citation + " (test revision)",
            "verbatim_authority": source,
        }).model_dump())
        self.candidate = ParameterRevisionDraft(
            jurisdiction_code="pa", param_key=self.parameter.param_key,
            dimension=self.parameter.dimension, value_int=21000, unit=self.parameter.unit,
            effective_from=self.draft.effective_from, effective_to=self.draft.effective_to,
            citation=self.draft.citation, source_quote=source, source_url=self.draft.source_url,
        )

    def tearDown(self) -> None:
        self.connection.close()
        self.admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def test_typed_replacement_closes_original_and_preserves_history(self) -> None:
        before = datetime.now(UTC)
        published = self.repo.publish_chapter_revision(self.draft, [self.candidate])
        self.assertNotEqual(published.chapter_id, self.original.chapter_id)
        current = self.repo.list_chapter_parameters(published.chapter_id, self.as_of)
        replacement = next(p for p in current if p.param_key == self.parameter.param_key)
        self.assertEqual(replacement.value_int, 21000)
        historical = self.repo.get_chapter_by_slug(self.original.slug, self.as_of, "pa", before)
        self.assertIsNotNone(historical)
        self.assertEqual(historical.chapter_id, self.original.chapter_id)
        old_parameters = self.repo.list_chapter_parameters(
            self.original.chapter_id, self.as_of, before
        )
        self.assertEqual(
            next(p.value_int for p in old_parameters if p.param_key == self.parameter.param_key),
            self.parameter.value_int,
        )
        self.assertEqual(
            self.repo.list_chapter_parameters(self.original.chapter_id, self.as_of), []
        )
        self.assertTrue(self.connection.autocommit)

    def test_document_rule_migrations_match_seed_data_and_are_repeatable(self) -> None:
        migrations = Path(__file__).resolve().parents[1] / "src/policy_system/migrations"
        paths = sorted(
            path for path in migrations.glob("*.sql")
            if path.name.endswith(
                ("_document_verification_rules.sql", "_document_review_rules.sql")
            )
        )
        self.assertEqual(len(paths), 5)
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
        migration_path = (
            Path(__file__).resolve().parents[1]
            / "src/policy_system/migrations/014_app_reference_data.sql"
        )
        migration = migration_path.read_text()
        self.connection.execute(migration, prepare=False)
        rename = migration_path.with_name("016_partner_certification_jurisdictions.sql")
        self.connection.execute(rename.read_text(), prepare=False)
        # The rename runs once; a second run leaves the renamed table as it is.
        self.connection.execute(rename.read_text(), prepare=False)
        seed = SeedSqlMemoryRepository().read_app_reference_data()
        stored = self.repo.read_app_reference_data()
        self.assertEqual(stored, seed)
        self.assertEqual(len(stored.goal_sections), 6)
        self.assertIn("me", stored.partner_jurisdictions)
        # Re-running a repeated migration must not silently duplicate or rewrite rows.
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.connection.execute(migration, prepare=False)
        self.connection.rollback()

    def test_reference_data_file_tables_match_the_seed(self) -> None:
        migrations = Path(__file__).resolve().parents[1] / "src/policy_system/migrations"
        for name in (
            "006_document_verification_rules.sql",
            "007_expanded_document_verification_rules.sql",
            "008_all_program_document_review_rules.sql",
            "015_reference_data_files.sql",
        ):
            self.connection.execute((migrations / name).read_text(), prepare=False)
        seed = SeedSqlMemoryRepository()
        self.assertEqual(self.repo.list_approved_source_hosts(), seed.list_approved_source_hosts())
        self.assertEqual(
            self.repo.list_verification_rule_approved_additions(),
            seed.list_verification_rule_approved_additions(),
        )
        stored = self.repo.read_glossary_bundle()
        self.assertEqual(stored, seed.read_glossary_bundle())
        from policy_system.glossary import load_glossary_bundle

        self.assertEqual(len(load_glossary_bundle(self.repo)["entries"]), 115)

    def test_recovered_rule_migration_preserves_existing_records_and_scope_warnings(self) -> None:
        self._exercise_recovered_rule_migration(with_conflicting_id=False)

    def test_recovered_rule_migration_rejects_conflicting_id_without_overwriting(self) -> None:
        self._exercise_recovered_rule_migration(with_conflicting_id=True)

    def _exercise_recovered_rule_migration(self, *, with_conflicting_id: bool) -> None:
        migrations = Path(__file__).resolve().parents[1] / "src/policy_system/migrations"
        for name in (
            "006_document_verification_rules.sql",
            "007_expanded_document_verification_rules.sql",
            "008_all_program_document_review_rules.sql",
            "013_maine_state_eitc_document_review_rules.sql",
        ):
            self.connection.execute((migrations / name).read_text(), prepare=False)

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
            # A deliberately different definition under a real migration-009 target ID.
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
        migration = (migrations / "009_recovered_document_verification_rules.sql").read_text()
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

    def test_missing_publication_timestamp_leaves_existing_records_unchanged(self) -> None:
        class MissingTimestampCursor(psycopg.Cursor):
            def fetchone(self) -> None:
                return None

        before = self.connection.execute(
            "SELECT (SELECT jsonb_agg(c) FROM policy_chapters c), "
            "(SELECT jsonb_agg(p) FROM parameters p)"
        ).fetchone()
        cursor_factory = self.connection.cursor_factory
        self.connection.cursor_factory = MissingTimestampCursor
        try:
            with self.assertRaisesRegex(
                RuntimeError, "The database returned no publication timestamp."
            ):
                self.repo.publish_chapter_revision(self.draft, [self.candidate])
        finally:
            self.connection.cursor_factory = cursor_factory

        self.assertEqual(self.connection.info.transaction_status, psycopg.pq.TransactionStatus.IDLE)
        self.assertEqual(
            self.connection.execute(
                "SELECT (SELECT jsonb_agg(c) FROM policy_chapters c), "
                "(SELECT jsonb_agg(p) FROM parameters p)"
            ).fetchone(),
            before,
        )

    def test_failed_replacement_rolls_back_chapter_and_all_parameters(self) -> None:
        counts = self.connection.execute(
            "SELECT (SELECT count(*) FROM policy_chapters), (SELECT count(*) FROM parameters)"
        ).fetchone()
        before = datetime.now(UTC)
        invalid = self.candidate.model_copy(update={"value_int": 2**70})
        with self.assertRaises(psycopg.errors.NumericValueOutOfRange):
            self.repo.publish_chapter_revision(self.draft, [invalid])
        self.assertEqual(self.connection.execute(
            "SELECT (SELECT count(*) FROM policy_chapters), (SELECT count(*) FROM parameters)"
        ).fetchone(), counts)
        for recorded_at in (None, before):
            chapter = self.repo.get_chapter_by_slug(
                self.original.slug, self.as_of, "pa", recorded_at
            )
            self.assertIsNotNone(chapter)
            self.assertEqual(chapter.chapter_id, self.original.chapter_id)
            parameters = self.repo.list_chapter_parameters(
                chapter.chapter_id, self.as_of, recorded_at
            )
            self.assertEqual(
                next(p.value_int for p in parameters if p.param_key == self.parameter.param_key),
                self.parameter.value_int,
            )

    def test_partial_revision_preserves_current_rules_and_parameters_outside_window(self) -> None:
        before = datetime.now(UTC)
        draft = self.draft.model_copy(update={
            "effective_from": date(2026, 12, 1),
            "effective_to": date(2027, 1, 1),
        })
        candidate = self.candidate.model_copy(update={
            "effective_from": draft.effective_from,
            "effective_to": draft.effective_to,
        })

        self.repo.publish_chapter_revision(draft, [candidate])

        cases = (
            (date(2026, 11, 30), self.parameter.value_int),
            (date(2026, 12, 1), 21000),
            (date(2026, 12, 31), 21000),
            (date(2027, 1, 1), self.parameter.value_int),
            (date(2027, 9, 30), self.parameter.value_int),
        )
        for effective_date, expected in cases:
            with self.subTest(effective_date=effective_date):
                chapter = self.repo.get_chapter_by_slug(
                    self.original.slug, effective_date, "pa",
                )
                self.assertIsNotNone(chapter)
                parameters = self.repo.list_chapter_parameters(chapter.chapter_id, effective_date)
                self.assertEqual(
                    next(
                        p.value_int for p in parameters
                        if (p.param_key, p.dimension)
                        == (self.parameter.param_key, self.parameter.dimension)
                    ),
                    expected,
                )
        historical = self.repo.get_chapter_by_slug(
            self.original.slug, date(2026, 12, 15), "pa", before,
        )
        self.assertIsNotNone(historical)
        self.assertEqual(historical.chapter_id, self.original.chapter_id)
        historical_parameter = self.repo.list_chapter_parameters(
            self.original.chapter_id, date(2026, 12, 15), before,
        )
        self.assertEqual(
            next(p.value_int for p in historical_parameter
                 if p.param_key == self.parameter.param_key),
            self.parameter.value_int,
        )

    def test_revision_spanning_two_chapters_preserves_both_outer_periods(self) -> None:
        draft = self.draft.model_copy(update={
            "effective_from": date(2026, 9, 30),
            "effective_to": date(2026, 10, 2),
        })
        candidate = self.candidate.model_copy(update={
            "effective_from": draft.effective_from,
            "effective_to": draft.effective_to,
        })

        self.repo.publish_chapter_revision(draft, [candidate])

        for effective_date, expected in (
            (date(2026, 9, 29), self.parameter.value_int),
            (date(2026, 9, 30), 21000),
            (date(2026, 10, 1), 21000),
            (date(2026, 10, 2), self.parameter.value_int),
        ):
            with self.subTest(effective_date=effective_date):
                chapter = self.repo.get_chapter_by_slug(
                    self.original.slug, effective_date, "pa",
                )
                self.assertIsNotNone(chapter)
                params = self.repo.list_chapter_parameters(chapter.chapter_id, effective_date)
                self.assertEqual(
                    next(p.value_int for p in params
                         if p.param_key == self.parameter.param_key),
                    expected,
                )

    def test_open_ended_revision_replaces_future_without_losing_prior_dates(self) -> None:
        draft = self.draft.model_copy(update={
            "effective_from": date(2027, 1, 1),
            "effective_to": None,
        })
        candidate = self.candidate.model_copy(update={
            "effective_from": draft.effective_from,
            "effective_to": None,
        })

        self.repo.publish_chapter_revision(draft, [candidate])

        for effective_date, expected in (
            (date(2026, 12, 31), self.parameter.value_int),
            (date(2027, 1, 1), 21000),
            (date(2035, 1, 1), 21000),
        ):
            with self.subTest(effective_date=effective_date):
                chapter = self.repo.get_chapter_by_slug(
                    self.original.slug, effective_date, "pa",
                )
                self.assertIsNotNone(chapter)
                params = self.repo.list_chapter_parameters(chapter.chapter_id, effective_date)
                self.assertEqual(
                    next(p.value_int for p in params
                         if p.param_key == self.parameter.param_key),
                    expected,
                )

    def test_concurrent_revisions_of_same_chapter_are_serialized(self) -> None:
        barrier = threading.Barrier(2)

        def publish(_: int) -> None:
            connection = psycopg.connect(
                host=str(self.root), port=55439, dbname=self.database,
                user="policy_test", autocommit=True,
            )
            try:
                barrier.wait(timeout=10)
                PolicyRepository(connection).publish_chapter_revision(
                    self.draft, [self.candidate],
                )
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(publish, (1, 2)))

        current = self.repo.get_chapter_by_slug(self.original.slug, self.as_of, "pa")
        self.assertIsNotNone(current)
        self.assertNotEqual(current.chapter_id, self.original.chapter_id)
        params = self.repo.list_chapter_parameters(current.chapter_id, self.as_of)
        self.assertEqual(
            next(p.value_int for p in params if p.param_key == self.parameter.param_key),
            21000,
        )
