"""Exercise publication against an isolated PostgreSQL instance, never an app database."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
from psycopg import sql

from policy_system.repository import ChapterRevisionDraft, ParameterRevisionDraft, PolicyRepository


class PostgresPolicyPublishingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.initdb = shutil.which("initdb")
        cls.pg_ctl = shutil.which("pg_ctl")
        if not cls.initdb or not cls.pg_ctl:
            raise unittest.SkipTest("PostgreSQL server tools are required for publication integration tests.")
        cls.directory = tempfile.TemporaryDirectory(prefix="policy-publishing-postgres-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        cls.data = cls.root / "data"
        subprocess.run(
            [cls.initdb, "-D", str(cls.data), "-U", "policy_test", "--auth-local=trust", "--auth-host=reject",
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
            host=str(self.root), port=55439, dbname=self.database, user="policy_test", autocommit=True,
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
        old_parameters = self.repo.list_chapter_parameters(self.original.chapter_id, self.as_of, before)
        self.assertEqual(
            next(p.value_int for p in old_parameters if p.param_key == self.parameter.param_key),
            self.parameter.value_int,
        )
        self.assertEqual(self.repo.list_chapter_parameters(self.original.chapter_id, self.as_of), [])
        self.assertTrue(self.connection.autocommit)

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
            chapter = self.repo.get_chapter_by_slug(self.original.slug, self.as_of, "pa", recorded_at)
            self.assertIsNotNone(chapter)
            self.assertEqual(chapter.chapter_id, self.original.chapter_id)
            parameters = self.repo.list_chapter_parameters(chapter.chapter_id, self.as_of, recorded_at)
            self.assertEqual(
                next(p.value_int for p in parameters if p.param_key == self.parameter.param_key),
                self.parameter.value_int,
            )
