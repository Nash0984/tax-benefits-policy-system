"""The federal 7 percent cap on CCDF co-payments runs from 2025 until July 13, 2026 (migration 046).

HHS rescinded the cap at 45 CFR 98.45(l)(3) effective July 13, 2026 (91 FR 25796). The Navigator held
it for 2027 only and used 7 percent for every other date.
"""

from __future__ import annotations

from datetime import date

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
KEY = ("ccdf_max_copay_income_bps", "default")


def _cap(on: date) -> int | None:
    found = REPO.resolve_parameters("us", on, [KEY]).get(KEY)
    return found.value_int if found is not None else None


def test_the_cap_applies_until_it_was_rescinded() -> None:
    assert _cap(date(2025, 6, 1)) == 700
    assert _cap(date(2026, 7, 12)) == 700
    assert _cap(date(2026, 7, 13)) is None
    assert _cap(date(2027, 3, 1)) is None
