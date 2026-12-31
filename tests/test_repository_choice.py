from __future__ import annotations

import os
import unittest
from unittest import mock

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.cli import build_repository

UNREACHABLE_DATABASE = "postgresql://nobody:unused@127.0.0.1:1/none"


class RepositoryChoiceTests(unittest.TestCase):
    def test_explicit_seed_flag_wins_over_database_url(self) -> None:
        with mock.patch.dict(os.environ, {"DATABASE_URL": UNREACHABLE_DATABASE}):
            repo, mode = build_repository(allow_seed_sql_dev=True)
        self.assertIsInstance(repo, SeedSqlMemoryRepository)
        self.assertIn("Seed", mode)

    def test_no_database_and_no_seed_flag_is_refused(self) -> None:
        env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "POLICY_SYSTEM_ALLOW_SEED_SQL_DEV")}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError):
                build_repository()


if __name__ == "__main__":
    unittest.main()
