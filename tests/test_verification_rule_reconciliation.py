"""Operator checks use isolated PostgreSQL, never the configured application database."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg import sql

from policy_system.check_documents.verification_rule_reconciliation import (
    _packaged_rules,
    _paths,
    _visibility_issues,
    reconcile_verification_rules,
    run_verification_rule_check,
)
from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.cli import main

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
RULE_MIGRATIONS = {"010", "011", "013"}


def _approved_additions() -> dict[str, dict[str, object]]:
    return SeedSqlMemoryRepository().list_verification_rule_approved_additions()


class VerificationRuleCheckUnitTests(unittest.TestCase):
    def test_no_connection_never_uses_seed_fallback(self) -> None:
        output = io.StringIO()
        with patch.dict(os.environ, {"POLICY_SYSTEM_ALLOW_SEED_SQL_DEV": "1"}, clear=True):
            with redirect_stderr(output), patch("psycopg.connect") as connect:
                self.assertEqual(main(["check-verification-rules"]), 2)
        connect.assert_not_called()
        self.assertIn("not supported", output.getvalue())

    def test_connection_failure_does_not_disclose_credentials(self) -> None:
        output = io.StringIO()
        with patch.dict(os.environ, {"DATABASE_URL": "private-connection-marker"}, clear=True):
            with patch("psycopg.connect", side_effect=psycopg.OperationalError(
                "private-connection-marker"
            )), redirect_stderr(output):
                self.assertEqual(run_verification_rule_check(date(2026, 12, 3)), 2)
        self.assertNotIn("private-connection-marker", output.getvalue())
        self.assertIn("connection or policy query failed", output.getvalue())

    def test_recursive_comparison_distinguishes_boolean_and_number(self) -> None:
        self.assertEqual(_paths({"x": [1]}, {"x": [True]}, "record"), [
            'CHANGED record["x"][0]',
        ])
        self.assertEqual(_paths({"x": {"a": 1}}, {"x": {"a": 2, "b": 3}}, "record"), [
            'CHANGED record["x"]["a"]', 'ADDED record["x"]["b"]',
        ])
        self.assertEqual(_paths({"x": 1, "y": 2}, {"y": 2}, "record"), [
            'MISSING record["x"]',
        ])

    def test_only_migrations_ten_and_eleven_supply_expected_records(self) -> None:
        rules = _packaged_rules()
        self.assertEqual(len(rules), 55)
        self.assertEqual({name[:3] for name, _ in rules.values()}, {"010", "011"})
        additions = SeedSqlMemoryRepository().list_verification_rule_approved_additions()
        self.assertTrue(set(additions) <= rules.keys())


class VerificationRulePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        initdb, cls.pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
        if not initdb or not cls.pg_ctl:
            raise unittest.SkipTest("Isolated PostgreSQL requires initdb and pg_ctl.")
        from isolated_postgres import postgres_subprocess_env

        cls.pg_env = postgres_subprocess_env()
        cls.directory = tempfile.TemporaryDirectory(prefix="verification-rule-postgres-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        cls.data = cls.root / "data"
        subprocess.run(
            [initdb, "-D", str(cls.data), "-U", "policy_test",
             "--auth-local=trust", "--auth-host=reject", "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True, text=True, env=cls.pg_env,
        )
        subprocess.run(
            [cls.pg_ctl, "-D", str(cls.data), "-l", str(cls.root / "server.log"),
             "-o", f"-F -k {cls.root} -p 55448 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True, text=True, env=cls.pg_env,
        )
        cls.addClassCleanup(cls.stop_server)
        cls.admin = psycopg.connect(
            host=str(cls.root), port=55448, dbname="postgres",
            user="policy_test", autocommit=True,
        )
        cls.addClassCleanup(cls.admin.close)

    @classmethod
    def stop_server(cls) -> None:
        subprocess.run(
            [cls.pg_ctl, "-D", str(cls.data), "-m", "fast", "-w", "stop"],
            check=True, capture_output=True, text=True, env=cls.pg_env,
        )

    def setUp(self) -> None:
        self.database = "verification_" + uuid.uuid4().hex
        self.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.database)))
        self.connection = psycopg.connect(
            host=str(self.root), port=55448, dbname=self.database,
            user="policy_test", autocommit=True,
        )
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            self.connection.execute((MIGRATIONS / name).read_text(), prepare=False)
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name[:3] in RULE_MIGRATIONS:
                self.connection.execute(path.read_text(), prepare=False)
        # As the check itself does: it compares what is stored now, with no snapshot kept.
        self.repo = PolicyRepository(self.connection, snapshot_check_seconds=0)
        self.first_id = next(iter(_packaged_rules()))

    def tearDown(self) -> None:
        self.connection.close()
        self.admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def snapshot(self):
        return self.connection.execute(
            "SELECT row_to_json(r)::text FROM document_verification_rules r ORDER BY rule_id"
        ).fetchall()

    def check(self, on=date(2026, 12, 3), jurisdiction=None):
        with self.connection.transaction():
            self.connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            return reconcile_verification_rules(self.repo, on, jurisdiction)

    def cli(self, *args, role="policy_test", standard=False):
        env = os.environ.copy()
        for key in ("DATABASE_URL", "POLICY_SYSTEM_DATABASE_URL",
                    "POLICY_SYSTEM_ALLOW_SEED_SQL_DEV"):
            env.pop(key, None)
        # Private Unix socket; the isolated test server has no TCP listener or password.
        env["DATABASE_URL" if standard else "POLICY_SYSTEM_DATABASE_URL"] = (
            f"host={self.root} port=55448 dbname={self.database} user={role}"
        )
        env["POLICY_SYSTEM_ALLOW_SEED_SQL_DEV"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "policy_system", "check-verification-rules", *args],
            env=env, capture_output=True, text=True, timeout=60,
        )

    def reader_role(self, *, bypass=False):
        role = "verification_reader_" + uuid.uuid4().hex
        self.connection.execute(sql.SQL("CREATE ROLE {} LOGIN {}").format(
            sql.Identifier(role), sql.SQL("BYPASSRLS" if bypass else "NOBYPASSRLS"),
        ))
        self.addCleanup(
            lambda: self.admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        )
        self.connection.execute(sql.SQL(
            "GRANT SELECT ON document_verification_rules, jurisdictions,"
            " verification_rule_approved_additions TO {}"
        ).format(sql.Identifier(role)))
        return role

    def security_snapshot(self):
        return self.connection.execute("""
            SELECT c.oid, c.relowner, c.relacl::text, c.relrowsecurity,
                   c.relforcerowsecurity, p.polname, p.polcmd, p.polpermissive,
                   p.polroles::text, p.polqual::text, p.polwithcheck::text
            FROM pg_catalog.pg_class c
            LEFT JOIN pg_catalog.pg_policy p ON p.polrelid = c.oid
            WHERE c.oid IN ('document_verification_rules'::regclass, 'jurisdictions'::regclass)
            ORDER BY c.oid, p.polname
        """).fetchall()

    def assert_incomplete_visibility(self, role, table):
        before, security = self.snapshot(), self.security_snapshot()
        result = self.cli("--jurisdiction", "phl", role=role)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("Result: INCOMPLETE_COVERAGE", result.stdout)
        self.assertIn(table, result.stdout)
        self.assertIn("No record comparisons were performed", result.stdout)
        for claim in ("COVERAGE_MATCH", "MISSING_RECORD", "EXACT_MATCH", "QUERY_DIFFERENCE"):
            self.assertNotIn(claim, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.security_snapshot(), security)

    def copy_policy_schema(self, schema, role):
        self.connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
            sql.Identifier(schema), sql.Identifier(role),
        ))
        for table in ("document_verification_rules", "jurisdictions"):
            self.connection.execute(sql.SQL("CREATE TABLE {} AS TABLE {}").format(
                sql.Identifier(schema, table), sql.Identifier("public", table),
            ))
            self.connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
                sql.Identifier(schema, table), sql.Identifier(role),
            ))
        # Distinguish real repository reads from metadata-only resolution checks.
        self.connection.execute(sql.SQL("DELETE FROM {} WHERE rule_id = %s").format(
            sql.Identifier(schema, "document_verification_rules"),
        ), (self.first_id,))
        self.connection.execute(sql.SQL("DELETE FROM {} WHERE code = 'phl'").format(
            sql.Identifier(schema, "jurisdictions"),
        ))

    def set_reader_search_path(self, role, *schemas):
        # A fresh CLI process and direct reader connection inherit the same setting.
        self.connection.execute(sql.SQL(
            "ALTER ROLE {} IN DATABASE {} SET search_path TO {}"
        ).format(
            sql.Identifier(role), sql.Identifier(self.database),
            sql.SQL(", ").join(map(sql.Identifier, schemas)),
        ))

    @contextmanager
    def policy_schema_case(self, role):
        self.copy_policy_schema("alternate", role)
        try:
            yield
        finally:
            for table in ("document_verification_rules", "jurisdictions"):
                self.connection.execute(sql.SQL(
                    "ALTER TABLE {} DISABLE ROW LEVEL SECURITY"
                ).format(sql.Identifier("public", table)))
                self.connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
                    sql.Identifier("public", table), sql.Identifier(role),
                ))
            self.connection.execute("DROP SCHEMA alternate CASCADE")
            self.connection.execute(sql.SQL(
                "ALTER ROLE {} IN DATABASE {} RESET search_path"
            ).format(sql.Identifier(role), sql.Identifier(self.database)))

    def schema_snapshot(self):
        records = []
        for schema in ("public", "alternate"):
            for table in ("document_verification_rules", "jurisdictions"):
                records.append(self.connection.execute(sql.SQL(
                    "SELECT row_to_json(r)::text FROM {} r ORDER BY 1"
                ).format(sql.Identifier(schema, table))).fetchall())
        security = self.connection.execute("""
            SELECT n.nspname, n.nspacl::text, c.oid, c.relowner, c.relacl::text,
                   c.relrowsecurity, c.relforcerowsecurity, p.polname, p.polcmd,
                   p.polpermissive, p.polroles::text, p.polqual::text, p.polwithcheck::text
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            LEFT JOIN pg_catalog.pg_policy p ON p.polrelid = c.oid
            WHERE n.nspname IN ('public', 'alternate')
              AND c.relname IN ('document_verification_rules', 'jurisdictions')
            ORDER BY n.nspname, c.relname, p.polname
        """).fetchall()
        return records, security

    def assert_reader_resolution(self, reader, table, schema):
        expected_oid = self.connection.execute(
            "SELECT pg_catalog.to_regclass(%s)::oid", (f"{schema}.{table}",),
        ).fetchone()[0]
        self.assertEqual(reader.execute(
            "SELECT pg_catalog.to_regclass(%s)::oid", (table,),
        ).fetchone()[0], expected_oid)
        # tableoid comes from an actual unqualified table read, not a second
        # metadata lookup, so the assertion independently checks name resolution.
        self.assertEqual(reader.execute(sql.SQL(
            "SELECT DISTINCT tableoid::oid FROM {}"
        ).format(sql.Identifier(table))).fetchall(), [(expected_oid,)])

    def assert_no_comparison_claims(self, result):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        for claim in (
            "COVERAGE_MATCH", "MISSING_RECORD", "EXACT_MATCH", "QUERY_DIFFERENCE",
            "JURISDICTION_DIFFERENCE", "REVIEW_REQUIRED", "Packaged records:",
        ):
            self.assertNotIn(claim, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_search_path_checks_selected_restrictions_not_same_named_other_tables(self) -> None:
        role = self.reader_role()
        for table in ("document_verification_rules", "jurisdictions"):
            for restriction in ("rls", "select"):
                for first, second in (("alternate", "public"), ("public", "alternate")):
                    with self.subTest(table=table, restriction=restriction, first=first):
                        with self.policy_schema_case(role):
                            target = sql.Identifier(first, table)
                            if restriction == "rls":
                                self.connection.execute(sql.SQL(
                                    "ALTER TABLE {} ENABLE ROW LEVEL SECURITY"
                                ).format(target))
                            else:
                                self.connection.execute(sql.SQL(
                                    "REVOKE SELECT ON {} FROM {}"
                                ).format(target, sql.Identifier(role)))
                            self.set_reader_search_path(role, first, second)
                            before = self.schema_snapshot()
                            with psycopg.connect(
                                host=str(self.root), port=55448, dbname=self.database,
                                user=role, autocommit=True,
                            ) as reader:
                                repo = PolicyRepository(reader)
                                issues = _visibility_issues(repo)
                                self.assertEqual(len(issues), 1, issues)
                                self.assertIn(table, issues[0])
                                self.assertIn(
                                    "row-level security" if restriction == "rls"
                                    else "read permission (SELECT)", issues[0],
                                )
                                read = partial(
                                    repo.document_verification_inventory, datetime.now(UTC),
                                ) if table == "document_verification_rules" else (
                                    repo.list_jurisdictions
                                )
                                if restriction == "rls":
                                    self.assertEqual(read(), [])
                                    self.assertEqual(reader.execute(
                                        "SELECT pg_catalog.to_regclass(%s)::oid", (table,),
                                    ).fetchone(), self.connection.execute(
                                        "SELECT pg_catalog.to_regclass(%s)::oid",
                                        (f"{first}.{table}",),
                                    ).fetchone())
                                else:
                                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                                        read()
                            result = self.cli(role=role)
                            self.assert_no_comparison_claims(result)
                            self.assertIn("INCOMPLETE_COVERAGE", result.stdout)
                            self.assertIn(table, result.stdout)
                            self.assertEqual(self.schema_snapshot(), before)

    def test_search_path_ignores_restrictions_on_unselected_same_named_tables(self) -> None:
        role = self.reader_role()
        for first, second in (("alternate", "public"), ("public", "alternate")):
            with self.subTest(first=first), self.policy_schema_case(role):
                self.connection.execute(sql.SQL(
                    "ALTER TABLE {} ENABLE ROW LEVEL SECURITY"
                ).format(sql.Identifier(second, "document_verification_rules")))
                self.connection.execute(sql.SQL("REVOKE SELECT ON {} FROM {}").format(
                    sql.Identifier(second, "jurisdictions"), sql.Identifier(role),
                ))
                self.set_reader_search_path(role, first, second)
                before = self.schema_snapshot()
                with psycopg.connect(
                    host=str(self.root), port=55448, dbname=self.database, user=role,
                ) as reader:
                    repo = PolicyRepository(reader)
                    self.assertEqual(_visibility_issues(repo), [])
                    for table in ("document_verification_rules", "jurisdictions"):
                        self.assert_reader_resolution(reader, table, first)
                    ids = {
                        row["rule_id"]
                        for row in repo.document_verification_inventory(datetime.now(UTC))
                    }
                    self.assertEqual(
                        ids, _packaged_rules().keys() - {self.first_id}
                        if first == "alternate" else _packaged_rules().keys(),
                    )
                    self.assertEqual(
                        "phl" in {j.code for j in repo.list_jurisdictions()}, first == "public",
                    )
                    self.assertEqual(
                        repo.jurisdiction_chain("phl"),
                        ["phl", "pa", "us"] if first == "public" else [],
                    )
                    self.assertEqual(
                        {r.rule_id for r in repo.list_document_verification_rules(
                            "SNAP", "pa", date(2026, 12, 3),
                        )},
                        {r.rule_id for r in self.repo.list_document_verification_rules(
                            "SNAP", "pa", date(2026, 12, 3),
                        )} - ({self.first_id} if first == "alternate" else set()),
                    )
                result = self.cli(role=role)
                self.assertEqual(result.returncode, 0 if first == "public" else 1,
                                 result.stdout + result.stderr)
                self.assertIn(
                    "Result: COVERAGE_MATCH" if first == "public" else "MISSING_RECORD: 1",
                    result.stdout,
                )
                self.assertEqual(self.schema_snapshot(), before)

    def test_schema_without_usage_is_skipped_for_metadata_and_repository_reads(self) -> None:
        role = self.reader_role()
        for fallback in ("readable", "rls", "select", "absent"):
            with self.subTest(fallback=fallback), self.policy_schema_case(role):
                self.connection.execute(sql.SQL(
                    "REVOKE USAGE ON SCHEMA alternate FROM {}"
                ).format(sql.Identifier(role)))
                schemas = ("alternate",) if fallback == "absent" else ("alternate", "public")
                self.set_reader_search_path(role, *schemas)
                if fallback == "rls":
                    self.connection.execute(
                        "ALTER TABLE public.document_verification_rules ENABLE ROW LEVEL SECURITY"
                    )
                elif fallback == "select":
                    self.connection.execute(sql.SQL(
                        "REVOKE SELECT ON public.document_verification_rules FROM {}"
                    ).format(sql.Identifier(role)))
                before = self.schema_snapshot()
                with psycopg.connect(
                    host=str(self.root), port=55448, dbname=self.database,
                    user=role, autocommit=True,
                ) as reader:
                    self.assertFalse(reader.execute(
                        "SELECT pg_catalog.has_schema_privilege('alternate', 'USAGE')"
                    ).fetchone()[0])
                    self.assertNotIn("alternate", reader.execute(
                        "SELECT pg_catalog.current_schemas(false)"
                    ).fetchone()[0])
                    repo = PolicyRepository(reader)
                    issues = _visibility_issues(repo)
                    if fallback == "readable":
                        self.assertEqual(issues, [])
                        for table in ("document_verification_rules", "jurisdictions"):
                            self.assert_reader_resolution(reader, table, "public")
                        self.assertEqual(
                            {r["rule_id"] for r in repo.document_verification_inventory(
                                datetime.now(UTC),
                            )}, _packaged_rules().keys(),
                        )
                    else:
                        self.assertEqual(len(issues), 2 if fallback == "absent" else 1, issues)
                        if fallback == "rls":
                            self.assertIn("row-level security", issues[0])
                            self.assertEqual(repo.document_verification_inventory(
                                datetime.now(UTC),
                            ), [])
                        else:
                            error = (
                                psycopg.errors.UndefinedTable if fallback == "absent"
                                else psycopg.errors.InsufficientPrivilege
                            )
                            with self.assertRaises(error):
                                repo.document_verification_inventory(datetime.now(UTC))
                result = self.cli(role=role)
                if fallback == "readable":
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("Result: COVERAGE_MATCH", result.stdout)
                else:
                    self.assert_no_comparison_claims(result)
                    self.assertIn("INCOMPLETE_COVERAGE", result.stdout)
                self.assertEqual(self.schema_snapshot(), before)

    def test_rls_hidden_packaged_rule_is_not_reported_as_absent(self) -> None:
        role = self.reader_role()
        self.connection.execute("ALTER TABLE document_verification_rules ENABLE ROW LEVEL SECURITY")
        self.connection.execute(sql.SQL(
            "CREATE POLICY visible_rules ON document_verification_rules "
            "FOR SELECT USING (rule_id <> {})"
        ).format(sql.Literal(self.first_id)))
        with psycopg.connect(
            host=str(self.root), port=55448, dbname=self.database, user=role,
        ) as reader:
            self.assertEqual(reader.execute(
                "SELECT count(*) FROM document_verification_rules"
            ).fetchone()[0], 54)
        self.assert_incomplete_visibility(role, "document_verification_rules")

    def test_rls_hidden_additional_record_cannot_produce_complete_coverage(self) -> None:
        role = self.reader_role()
        self.connection.execute(
            "INSERT INTO document_verification_rules "
            "(rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage, "
            "effective_period, rule_definition, citation, source_quote, source_url, checked_date) "
            "SELECT %s, 'hidden-extra-rule', program, jurisdiction_code, verification_purpose, "
            "case_stage, effective_period, rule_definition, citation, source_quote, source_url, "
            "checked_date FROM document_verification_rules WHERE rule_id=%s",
            (str(uuid.uuid4()), self.first_id),
        )
        self.connection.execute("ALTER TABLE document_verification_rules ENABLE ROW LEVEL SECURITY")
        self.connection.execute(
            "CREATE POLICY packaged_only ON document_verification_rules "
            "USING (rule_key <> 'hidden-extra-rule')"
        )
        with psycopg.connect(
            host=str(self.root), port=55448, dbname=self.database, user=role,
        ) as reader:
            self.assertEqual(
                {row["rule_id"] for row in PolicyRepository(reader).document_verification_inventory(
                    datetime.now(UTC)
                )},
                _packaged_rules().keys(),
            )
        self.assert_incomplete_visibility(role, "document_verification_rules")

    def test_rls_default_deny_and_unrestricted_policy_both_require_visibility_review(self) -> None:
        role = self.reader_role()
        self.connection.execute("ALTER TABLE document_verification_rules ENABLE ROW LEVEL SECURITY")
        self.assert_incomplete_visibility(role, "document_verification_rules")
        self.connection.execute(
            "CREATE POLICY all_rules ON document_verification_rules USING (true)"
        )
        self.assert_incomplete_visibility(role, "document_verification_rules")

    def test_hidden_jurisdiction_stops_before_unknown_or_missing_classification(self) -> None:
        role = self.reader_role()
        self.connection.execute("ALTER TABLE jurisdictions ENABLE ROW LEVEL SECURITY")
        self.connection.execute(
            "CREATE POLICY visible_jurisdictions ON jurisdictions USING (code <> 'phl')"
        )
        self.assert_incomplete_visibility(role, "jurisdictions")

    def test_owner_bypass_and_forced_owner_security_use_effective_postgres_behavior(self) -> None:
        role = self.reader_role()
        self.connection.execute(sql.SQL(
            "ALTER TABLE document_verification_rules OWNER TO {}"
        ).format(sql.Identifier(role)))
        self.connection.execute("ALTER TABLE document_verification_rules ENABLE ROW LEVEL SECURITY")
        result = self.cli(role=role)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.connection.execute("ALTER TABLE document_verification_rules FORCE ROW LEVEL SECURITY")
        self.assert_incomplete_visibility(role, "document_verification_rules")

    def test_bypassrls_and_superuser_can_check_forced_rls_tables(self) -> None:
        role = self.reader_role(bypass=True)
        self.connection.execute("ALTER TABLE document_verification_rules ENABLE ROW LEVEL SECURITY")
        self.connection.execute("ALTER TABLE document_verification_rules FORCE ROW LEVEL SECURITY")
        for user in (role, "policy_test"):
            with self.subTest(user=user):
                result = self.cli(role=user)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Result: COVERAGE_MATCH", result.stdout)

    def test_view_cannot_claim_unrestricted_base_table_coverage(self) -> None:
        self.connection.execute(
            "ALTER TABLE document_verification_rules RENAME TO stored_verification_rules"
        )
        self.connection.execute(
            "CREATE VIEW document_verification_rules AS "
            "SELECT * FROM stored_verification_rules WHERE rule_id::text NOT LIKE '90000000-%'"
        )
        self.assert_incomplete_visibility("policy_test", "document_verification_rules")

    def test_restricted_role_without_select_stops_before_comparison(self) -> None:
        role = self.reader_role()
        self.connection.execute(sql.SQL(
            "REVOKE SELECT ON document_verification_rules FROM {}"
        ).format(sql.Identifier(role)))
        self.assert_incomplete_visibility(role, "document_verification_rules")

    def test_rls_enabled_after_preflight_cannot_print_a_partial_comparison(self) -> None:
        role = self.reader_role()
        before = self.snapshot()

        def enable_rls_after_preflight(repo):
            issues = _visibility_issues(repo)
            self.assertEqual(issues, [])
            self.connection.execute(
                "ALTER TABLE document_verification_rules ENABLE ROW LEVEL SECURITY"
            )
            return issues

        dsn = psycopg.conninfo.make_conninfo(
            host=str(self.root), port=55448, dbname=self.database, user=role,
        )
        output, errors = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"POLICY_SYSTEM_DATABASE_URL": dsn}):
            with patch(
                "policy_system.check_documents.verification_rule_reconciliation._visibility_issues",
                side_effect=enable_rls_after_preflight,
            ), redirect_stdout(output), redirect_stderr(errors):
                self.assertEqual(run_verification_rule_check(date(2026, 12, 3)), 2)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("Check incomplete", errors.getvalue())
        self.assertEqual(self.snapshot(), before)

    def test_complete_inventory_and_real_cli_leave_every_record_unchanged(self) -> None:
        before = self.snapshot()
        report, code = self.check()
        self.assertEqual(code, 0, report)
        self.assertIn("EXACT_MATCH: 55", report)
        self.assertIn("NOT migration execution history", report)
        self.assertIn("2024-10-01, 2025-10-01)", report)
        for standard in (False, True):
            result = self.cli("--as-of", "2026-12-03", "--jurisdiction", "phl", standard=standard)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn('Requested chain: ["phl", "pa", "us"]', result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_missing_migration_eleven_is_reported_not_applied(self) -> None:
        self.connection.execute(
            "DELETE FROM document_verification_rules WHERE rule_id::text LIKE '90000000-%'"
        )
        before = self.snapshot()
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn("MISSING_RECORD: 13", report)
        self.assertIn("QUERY_DIFFERENCE", report)
        self.assertIn("snap-recertification-income-change", report)
        self.assertEqual(self.snapshot(), before)

    def test_six_approved_additions_pass_but_do_not_hide_other_changes(self) -> None:
        for rule_id, additions in _approved_additions().items():
            self.connection.execute(
                "UPDATE document_verification_rules "
                "SET rule_definition = rule_definition || %s::jsonb WHERE rule_id=%s",
                (json.dumps(additions), rule_id),
            )
        report, code = self.check()
        self.assertEqual(code, 0, report)
        self.assertIn("APPROVED_ADDITIONS: 6", report)
        self.assertIn("display precedence", report)
        self.connection.execute(
            "UPDATE document_verification_rules "
            "SET rule_definition = rule_definition || '{\"policy_parameters\":{\"days\":999}}' "
            "WHERE rule_id=%s", (self.first_id,),
        )
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn('ADDED record["rule_definition"]["policy_parameters"]', report)
        self.assertIn("CHANGED_DEFINITION: 1", report)

    def test_changed_scope_note_or_same_addition_on_another_id_requires_review(self) -> None:
        for rule_id, value in (
            (self.first_id, "Not the approved text"),
            ("90000000-0000-4000-8000-000000000005", "Not the packaged text"),
        ):
            self.connection.execute(
                "UPDATE document_verification_rules SET rule_definition = "
                "jsonb_set(rule_definition, '{source_scope}', to_jsonb(%s::text)) WHERE rule_id=%s",
                (value, rule_id),
            )
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn("CHANGED_DEFINITION: 2", report)
        self.assertIn('["source_scope"]', report)

    def test_approved_text_is_not_approved_for_other_rule_ids(self) -> None:
        approved = _approved_additions()
        other_id = next(
            rule_id for rule_id in _packaged_rules() if rule_id not in approved
        )
        self.connection.execute(
            "UPDATE document_verification_rules "
            "SET rule_definition=rule_definition || %s::jsonb WHERE rule_id=%s",
            (json.dumps(next(iter(approved.values()))), other_id),
        )
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn('CHANGED record["rule_definition"]["source_scope"]', report)
        self.assertNotIn("APPROVED_ADDITIONS", report)

    def test_complete_fields_and_nested_definition_changes_are_detected(self) -> None:
        self.connection.execute(
            "UPDATE document_verification_rules SET citation='changed citation', "
            "source_quote='changed quote', source_url='https://example.org/changed', "
            "checked_date='2026-01-01', effective_period='[2030-01-01,2031-01-01)', "
            "rule_definition=rule_definition - 'candidate_fields' "
            "WHERE rule_id=%s", (self.first_id,),
        )
        report, code = self.check()
        self.assertEqual(code, 1)
        for field in ("citation", "source_quote", "quote_sha256", "source_url", "checked_date",
                      "effective_from", "effective_to", "candidate_fields"):
            self.assertIn(f'["{field}"]', report)

    def test_expired_recorded_period_is_not_misclassified_as_missing(self) -> None:
        self.connection.execute(
            "UPDATE document_verification_rules SET recorded_period="
            "'[2000-01-01,2001-01-01)' WHERE rule_id=%s", (self.first_id,),
        )
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn("NOT_CURRENTLY_RECORDED: 1", report)
        self.assertNotIn("MISSING_RECORD", report)

    def test_policy_date_boundaries_and_jurisdiction_inheritance_match_real_queries(self) -> None:
        for on, jurisdiction in (
            (date(2016, 12, 21), "pa"), (date(2016, 12, 22), "phl"),
            (date(2024, 9, 30), "ca"), (date(2024, 10, 1), "ca"),
            (date(2025, 9, 30), "ca"), (date(2025, 10, 1), "ca"),
            (date(2029, 10, 1), "ca"), (date(2026, 12, 3), "ny"),
        ):
            with self.subTest(on=on, jurisdiction=jurisdiction):
                report, code = self.check(on, jurisdiction)
                self.assertEqual(code, 0, report)
                self.assertNotIn("QUERY_DIFFERENCE", report)
        self.connection.execute("UPDATE jurisdictions SET parent_code=NULL WHERE code='pa'")
        report, code = self.check(jurisdiction="phl")
        self.assertEqual(code, 1)
        self.assertIn('JURISDICTION_DIFFERENCE "pa"', report)
        self.assertIn("QUERY_DIFFERENCE", report)

    def test_additional_record_requires_review_without_replacing_it(self) -> None:
        self.connection.execute(
            "INSERT INTO document_verification_rules "
            "(rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage, "
            "effective_period, rule_definition, citation, source_quote, source_url, checked_date) "
            "SELECT %s, 'additional-rule', program, jurisdiction_code, verification_purpose, "
            "case_stage, effective_period, rule_definition, citation, source_quote, source_url, "
            "checked_date FROM document_verification_rules WHERE rule_id=%s",
            (str(uuid.uuid4()), self.first_id),
        )
        before = self.snapshot()
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn("ADDITIONAL_RECORD: 1", report)
        self.assertEqual(self.snapshot(), before)

    def test_missing_table_and_unknown_jurisdiction_are_incomplete_checks(self) -> None:
        unknown = self.cli("--jurisdiction", "not-a-jurisdiction")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("jurisdiction is unknown", unknown.stderr)
        self.connection.execute("DROP TABLE document_verification_rules CASCADE")
        missing = self.cli()
        self.assertEqual(missing.returncode, 2)
        self.assertIn("required policy table is missing", missing.stdout)
        self.assertIn("INCOMPLETE_COVERAGE", missing.stdout)
        self.assertNotIn(str(self.root), missing.stderr)
        self.assertNotIn("Traceback", missing.stderr)

    def test_read_only_transaction_rejects_an_attempted_write(self) -> None:
        before = self.snapshot()

        def attempt_write(repo, *args):
            repo._conn.execute("DELETE FROM document_verification_rules")
            raise AssertionError("PostgreSQL failed to enforce READ ONLY")

        errors = io.StringIO()
        with patch.dict(os.environ, {"POLICY_SYSTEM_DATABASE_URL": self.connection.info.dsn}):
            with patch(
                "policy_system.check_documents.verification_rule_reconciliation.reconcile_verification_rules",
                side_effect=attempt_write,
            ), redirect_stderr(errors), redirect_stdout(io.StringIO()):
                self.assertEqual(run_verification_rule_check(date(2026, 12, 3)), 2)
        self.assertIn("attempted a write", errors.getvalue())
        self.assertEqual(self.snapshot(), before)

    def test_operator_check_uses_one_snapshot_despite_a_concurrent_policy_change(self) -> None:
        original_inventory = PolicyRepository.document_verification_inventory

        def change_after_inventory(repo, recorded_at):
            self.assertEqual(
                repo._conn.execute("SHOW transaction_isolation").fetchone()[0], "repeatable read"
            )
            self.assertEqual(repo._conn.execute("SHOW transaction_read_only").fetchone()[0], "on")
            self.assertEqual(repo._conn.execute("SHOW row_security").fetchone()[0], "off")
            rows = original_inventory(repo, recorded_at)
            self.connection.execute(
                "UPDATE document_verification_rules SET effective_period='[2030-01-01,)' "
                "WHERE rule_id=%s", (self.first_id,),
            )
            return rows

        output = io.StringIO()
        with patch.dict(os.environ, {"POLICY_SYSTEM_DATABASE_URL": self.connection.info.dsn}):
            with patch.object(
                PolicyRepository, "document_verification_inventory", change_after_inventory
            ), redirect_stdout(output):
                self.assertEqual(run_verification_rule_check(date(2026, 12, 3), "phl"), 0)
        self.assertIn("EXACT_MATCH: 55", output.getvalue())
        report, code = self.check()
        self.assertEqual(code, 1)
        self.assertIn("CHANGED_DEFINITION", report)

    def test_select_only_role_can_check_without_access_to_household_or_other_tables(self) -> None:
        role = "verification_reader_" + uuid.uuid4().hex
        self.connection.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))
        self.addCleanup(
            lambda: self.admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        )
        self.connection.execute(sql.SQL(
            "GRANT SELECT ON document_verification_rules, jurisdictions,"
            " verification_rule_approved_additions TO {}"
        ).format(sql.Identifier(role)))
        try:
            result = self.cli("--jurisdiction", "phl", role=role)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.connection.execute(sql.SQL(
                "REVOKE SELECT ON document_verification_rules FROM {}"
            ).format(sql.Identifier(role)))
            denied = self.cli(role=role)
            self.assertEqual(denied.returncode, 2)
            self.assertIn("lacks required read permission", denied.stdout)
        finally:
            self.connection.execute(sql.SQL(
                "REVOKE SELECT ON document_verification_rules, jurisdictions FROM {}"
            ).format(sql.Identifier(role)))
