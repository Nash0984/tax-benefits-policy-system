"""Tests that check figures or results read the figures the site uses.

SeedSqlMemoryRepository with a path loads only that SQL file. Four test files loaded the raw
002 seed that way, so their hand-worked vectors and expectations checked the figures before every
later correction (migrations 016 onward and rules jawn's pinned figures), not the figures the live
site computes with. A wrong figure fixed in a migration could not show up in those tests, and a
correction could break the site without failing them. They now load the repository the site's
seed mode uses, and this test keeps it that way.
"""

from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent
RAW_SEED_REPOSITORY = re.compile(r"SeedSqlMemoryRepository\(\s*[A-Za-z_][A-Za-z0-9_.]*\s*[,)]")


def test_no_test_builds_the_repository_from_the_raw_seed_file() -> None:
    offenders = [
        path.name
        for path in sorted(TESTS.glob("test_*.py"))
        if path.name != Path(__file__).name and RAW_SEED_REPOSITORY.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
