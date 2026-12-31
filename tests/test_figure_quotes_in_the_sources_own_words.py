"""Figure quotes are the source's own words, never text the Navigator wrote (migrations 043, 044).

141 current figures carried a quote with internal names such as hh_size:3 in it, though the chapter
page labels the column as the source's verbatim words. Philadelphia LOOP's 2025 income limits for
households of 1 to 8 held the 2026 limits.
"""

from __future__ import annotations

import re
from datetime import date

from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
CURRENT = [row for row, _, _, _, end in REPO.parameters if end is None]
INTERNAL_NAME = re.compile(r"hh_size|_cents|_bps|param_key")
# 70 rows take their quote from rules jawn's pinned register copies, which hold the same written
# text until rules jawn's release corrects them, and 18 have no primary source that prints the
# figure yet. The count may only fall.
STILL_WITHOUT_A_SOURCE_QUOTE = 88


def test_no_more_quotes_carry_internal_names_than_the_known_open_rows() -> None:
    written = [row for row in CURRENT if INTERNAL_NAME.search(row.source_quote)]
    assert len(written) <= STILL_WITHOUT_A_SOURCE_QUOTE, [
        (row.jurisdiction_code, row.param_key, row.dimension) for row in written
    ]


def test_every_quote_from_this_change_shows_its_figure() -> None:
    rows = [
        row
        for row in CURRENT
        if row.checked_date == date(2026, 12, 26)
    ]
    assert rows
    assert [row.param_id for row in rows if not verify_parameter_against_quote(row)[0]] == []


def test_philadelphia_loop_2025_limits_are_the_2025_flyer_amounts() -> None:
    def limit(size: int, on: date) -> int:
        dim = f"hh_size:{size}"
        found = REPO.resolve_parameters("phl", on, [("phl_loop_income_limit_cents", dim)])
        return found[("phl_loop_income_limit_cents", dim)].value_int

    assert limit(1, date(2025, 6, 1)) == 10_030_000
    assert limit(8, date(2025, 6, 1)) == 18_910_000
    assert limit(1, date(2026, 6, 1)) == 10_305_000
