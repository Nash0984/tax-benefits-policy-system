"""Corrections in migrations 016 (figures) and 017 (quotes and links), checked in the seed
repository and in PostgreSQL.

Sources, checked 2026-12-12:
- DC: otr.cfo.dc.gov/page/dc-eitc ("For Tax Year 2025, the DC EITC equals 100% of your federal
  EITC"); D.C. Code 47-1806.04(f)(1)(B-2)(ii) sets 85% for 2026 through 2028.
- New Mexico: HCA form ISD 017 for October 1, 2025 to September 30, 2026 ("Heating and Cooling
  Standard Utility Allowance: $419 (HCSUA)").
- Texas: Texas Works Handbook C-131.2, Two Parents column for TP 08 (3 $251 ... 8 $447).
- LIHEAP: 42 U.S.C. 8624(b)(2)(B) (uscode.house.gov/us/usc/t42/s8624/).
- ACTC: 26 U.S.C. 24(d)(1)(B)(i) says $3,000; 24(h)(6) substitutes $2,500.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

from policy_system.stored_records.repository import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"
TX_TWO_PARENT_CENTS = {2: 16100, 3: 25100, 4: 28500, 5: 33200, 6: 36700, 7: 41200, 8: 44700}
BEFORE_CORRECTION = datetime(2026, 6, 1, tzinfo=UTC)


class SeedFigureCorrectionTests(unittest.TestCase):
    repo: SeedSqlMemoryRepository

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()

    def _value(self, jurisdiction: str, as_of: date, key: str, dimension: str) -> int:
        resolved = self.repo.resolve_parameters(jurisdiction, as_of, [(key, dimension)])
        record = resolved[(key, dimension)]
        self.assertTrue(verify_parameter_against_quote(record)[0], record)
        return record.value_int

    def test_dc_eitc_is_100_percent_for_2025_and_85_percent_for_2026(self) -> None:
        self.assertEqual(self._value("dc", date(2025, 6, 30), "state_eitc_match_bps", "default"), 10000)
        self.assertEqual(self._value("dc", date(2026, 6, 30), "state_eitc_match_bps", "default"), 8500)

    def test_new_mexico_fy2026_heating_allowance_is_419(self) -> None:
        self.assertEqual(self._value("nm", date(2026, 3, 1), "hcsua_cents", "default"), 41900)
        self.assertEqual(self._value("nm", date(2026, 11, 1), "hcsua_cents", "default"), 43400)

    def test_texas_two_parent_limits_come_from_the_two_parents_column(self) -> None:
        for as_of in (date(2026, 3, 1), date(2026, 11, 1)):
            for size, cents in TX_TWO_PARENT_CENTS.items():
                self.assertEqual(
                    self._value(
                        "tx", as_of, "medicaid_parent_caretaker_limit_cents", f"two_parent_hh:{size}"
                    ),
                    cents,
                )
            self.assertEqual(
                self._value("tx", as_of, "medicaid_parent_caretaker_limit_cents", "one_parent_hh:3"),
                23000,
            )

    def test_quotes_are_the_statutes_words_and_no_dead_code_links_remain(self) -> None:
        liheap = self.repo.resolve_parameters(
            "us", date(2026, 11, 1), [("liheap_income_limit_bps", "default")]
        )[("liheap_income_limit_bps", "default")]
        self.assertIn("150 percent of the poverty level for such State", liheap.source_quote)
        self.assertNotIn("No household may be excluded", liheap.source_quote)
        floor = self.repo.resolve_parameters(
            "us", date(2026, 6, 1), [("actc_earned_income_floor_cents", "default")]
        )[("actc_earned_income_floor_cents", "default")]
        # Migration 023: the floor's quote is the 24(h)(6) sentence that holds the $2,500 figure.
        self.assertIn("$2,500", floor.source_quote)
        self.assertIn("24(h)(6)", floor.citation)
        self.assertFalse(any("view.xhtml" in p.source_url for p, *_ in self.repo.parameters))
        self.assertFalse(any("view.xhtml" in c.source_url for c, _, _ in self.repo.chapters))

    def test_the_replaced_figures_stay_readable_as_recorded_history(self) -> None:
        resolved = self.repo.resolve_parameters(
            "dc", date(2025, 6, 30), [("state_eitc_match_bps", "default")], BEFORE_CORRECTION
        )
        self.assertEqual(resolved[("state_eitc_match_bps", "default")].value_int, 8500)
        chapter = self.repo.get_chapter_by_slug("dc-refundable-eitc", date(2025, 6, 30), "dc")
        assert chapter is not None
        self.assertEqual(chapter.chapter_id, "16000000-0000-4000-8000-000000000001")
        self.assertIn("100%", chapter.verbatim_authority)


class PostgresFigureCorrectionTests(unittest.TestCase):
    """Runs 001, 002 and 016 against a throwaway PostgreSQL server."""

    @classmethod
    def setUpClass(cls) -> None:
        initdb = shutil.which("initdb")
        pg_ctl = shutil.which("pg_ctl")
        if not initdb or not pg_ctl:
            raise unittest.SkipTest("PostgreSQL server tools are not installed.")
        import psycopg
        from isolated_postgres import postgres_subprocess_env

        pg_env = postgres_subprocess_env()
        cls.directory = tempfile.TemporaryDirectory(prefix="engine-corrections-postgres-")
        cls.addClassCleanup(cls.directory.cleanup)
        root = Path(cls.directory.name)
        data = root / "data"
        subprocess.run(
            [initdb, "-D", str(data), "-U", "policy_test", "--auth-local=trust",
             "--auth-host=reject", "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True, text=True, env=pg_env,
        )
        port = "55447"
        subprocess.run(
            [pg_ctl, "-D", str(data), "-l", str(root / "server.log"),
             "-o", f"-F -k {root} -p {port} -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True, text=True, env=pg_env,
        )
        cls.addClassCleanup(
            subprocess.run,
            [pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"],
            check=True, capture_output=True, text=True, env=pg_env,
        )
        cls.conninfo = {"host": str(root), "port": port, "user": "policy_test"}
        admin = psycopg.connect(dbname="postgres", autocommit=True, **cls.conninfo)
        cls.addClassCleanup(admin.close)
        cls.database = "corrections_" + uuid.uuid4().hex
        admin.execute(f'CREATE DATABASE "{cls.database}"')
        cls.connection = psycopg.connect(dbname=cls.database, autocommit=True, **cls.conninfo)
        cls.addClassCleanup(cls.connection.close)
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            cls.connection.execute((MIGRATIONS / name).read_text(encoding="utf-8"), prepare=False)
        for _ in range(2):
            for name in (
                "016_engine_figure_corrections.sql",
                "017_engine_source_quote_and_link_corrections.sql",
            ):
                text = (MIGRATIONS / name).read_text(encoding="utf-8")
                cls.connection.execute(text, prepare=False)

    def _current_value(self, jurisdiction: str, key: str, dimension: str, as_of: str) -> list[int]:
        rows = self.connection.execute(
            "SELECT value_int FROM parameters WHERE jurisdiction_code = %s AND param_key = %s "
            "AND dimension = %s AND effective_period @> %s::date AND upper_inf(recorded_period)",
            (jurisdiction, key, dimension, as_of),
        ).fetchall()
        return [int(row[0]) for row in rows]

    def test_corrected_values_are_current_once_even_after_a_second_run(self) -> None:
        self.assertEqual(self._current_value("dc", "state_eitc_match_bps", "default", "2025-06-30"), [10000])
        self.assertEqual(self._current_value("dc", "state_eitc_match_bps", "default", "2026-06-30"), [8500])
        self.assertEqual(self._current_value("nm", "hcsua_cents", "default", "2026-03-01"), [41900])
        for as_of in ("2026-03-01", "2026-11-01"):
            for size, cents in TX_TWO_PARENT_CENTS.items():
                self.assertEqual(
                    self._current_value(
                        "tx", "medicaid_parent_caretaker_limit_cents", f"two_parent_hh:{size}", as_of
                    ),
                    [cents],
                )

    def test_017_quotes_and_links_are_current(self) -> None:
        rows = self.connection.execute(
            "SELECT source_quote, source_url FROM parameters WHERE jurisdiction_code = 'us' "
            "AND param_key = 'liheap_income_limit_bps' AND upper_inf(recorded_period)"
        ).fetchall()
        self.assertEqual(len(rows), 2)
        for quote, url in rows:
            self.assertIn("60 percent of the State median income", quote)
            self.assertEqual(url, "https://uscode.house.gov/us/usc/t42/s8624/")
        dead = self.connection.execute(
            "SELECT count(*) FROM parameters WHERE source_url LIKE '%view.xhtml%'"
        ).fetchone()
        assert dead is not None
        self.assertEqual(int(dead[0]), 0)

    def test_replaced_rows_are_kept_as_closed_history(self) -> None:
        closed = self.connection.execute(
            "SELECT value_int FROM parameters WHERE jurisdiction_code = 'dc' "
            "AND param_key = 'state_eitc_match_bps' AND dimension = 'default' "
            "AND effective_period @> '2025-06-30'::date AND NOT upper_inf(recorded_period)"
        ).fetchall()
        self.assertEqual([int(row[0]) for row in closed], [8500])
        chapters = self.connection.execute(
            "SELECT count(*) FROM policy_chapters WHERE slug = 'tx-medicaid-parents-and-adults' "
            "AND upper_inf(recorded_period)"
        ).fetchone()
        assert chapters is not None
        self.assertEqual(int(chapters[0]), 2)


if __name__ == "__main__":
    unittest.main()
