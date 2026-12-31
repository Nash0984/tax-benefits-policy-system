"""SNAP amounts for Alaska, Hawaii, Guam and the U.S. Virgin Islands differ in FY2026 and FY2027 (migration 028).

The seed held one row for October 1, 2025 to September 30, 2027 with the FY2027 amount, so a date in
FY2026 used the FY2027 amount. Migration 028 splits each of the 152 rows: FY2026 takes the amount in
the FNS FY 2026 cost-of-living memo and FY2027 keeps the row as it was.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from isolated_postgres import isolated_postgres

from policy_system.stored_records.repository import ParameterRecord, verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
SPLIT_MIGRATION = MIGRATIONS / "028_snap_fy2026_amounts_alaska_hawaii_guam_virgin_islands.sql"
REPO = SeedSqlMemoryRepository()
FY2026 = (date(2025, 10, 1), date(2026, 10, 1))
FY2027 = (date(2026, 10, 1), date(2027, 10, 1))
FY2026_MEMO = "FNS memorandum, SNAP Fiscal Year 2026 Cost-of-Living Adjustments (August 14, 2025)"
# (jurisdiction, key, dimension): (FY2026 amount, FY2027 amount), from the two signed FNS memos.
EXPECTED = {
    ("hi", "excess_shelter_cap_cents", "default"): (100300, 103600),
    ("ak", "excess_shelter_cap_cents", "default"): (118900, 122900),
    ("gu", "excess_shelter_cap_cents", "default"): (87300, 90300),
    ("vi", "excess_shelter_cap_cents", "default"): (58600, 60600),
    ("hi", "max_allotment_cents", "hh_size:1"): (50600, 49600),
    ("hi", "max_allotment_cents", "each_additional"): (37100, 36400),
}


def _current_rows(jurisdiction: str, key: str, dimension: str) -> list[tuple[ParameterRecord, date, date | None]]:
    return sorted(
        (
            (param, eff_from, eff_to)
            for param, eff_from, eff_to, _start, end in REPO.parameters
            if end is None and (param.jurisdiction_code, param.param_key, param.dimension) == (jurisdiction, key, dimension)
        ),
        key=lambda row: row[1],
    )


@pytest.mark.parametrize("series", sorted(EXPECTED))
def test_each_figure_has_a_fy2026_and_a_fy2027_row(series: tuple[str, str, str]) -> None:
    fy2026, fy2027 = EXPECTED[series]
    rows = _current_rows(*series)
    assert [(eff_from, eff_to) for _, eff_from, eff_to in rows] == [FY2026, FY2027]
    assert [param.value_int for param, _, _ in rows] == [fy2026, fy2027]
    assert rows[0][0].citation == FY2026_MEMO
    assert all(verify_parameter_against_quote(param)[0] for param, _, _ in rows), series


def test_no_alaska_hawaii_guam_or_virgin_islands_snap_amount_keeps_the_two_year_period() -> None:
    split_keys = {key for (_j, key, _d) in EXPECTED}
    left = [
        (param.jurisdiction_code, param.param_key, param.dimension)
        for param, eff_from, eff_to, _start, end in REPO.parameters
        if end is None
        and param.jurisdiction_code in {"ak", "hi", "gu", "vi"}
        and param.param_key in split_keys
        and (eff_from, eff_to) == (date(2025, 10, 1), date(2027, 10, 1))
    ]
    assert left == []


def test_every_fy2026_row_passes_the_figure_in_quote_check() -> None:
    rows = [
        param
        for param, eff_from, eff_to, _start, end in REPO.parameters
        if end is None and (eff_from, eff_to) == FY2026 and param.citation == FY2026_MEMO
    ]
    assert len(rows) == 152
    assert all(verify_parameter_against_quote(param)[0] for param in rows)


def test_migration_028_is_ascii_only() -> None:
    assert SPLIT_MIGRATION.read_text(encoding="utf-8").isascii()


def test_postgres_028_matches_the_seed_repository_and_runs_twice_without_change() -> None:
    with isolated_postgres(
        "snap-fy2026-028-pg-",
        "PostgreSQL server tools are required for the SNAP FY2026 split check.",
        port=55474,
    ) as connection:
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        count_sql = "SELECT count(*) FROM parameters"
        before = connection.execute(count_sql).fetchone()
        connection.execute(SPLIT_MIGRATION.read_text(encoding="utf-8"), prepare=False)
        assert connection.execute(count_sql).fetchone() == before
        for (jurisdiction, key, dimension), (fy2026, fy2027) in EXPECTED.items():
            rows = connection.execute(
                "SELECT lower(effective_period), upper(effective_period), value_int FROM parameters"
                " WHERE jurisdiction_code = %s AND param_key = %s AND dimension = %s"
                " AND upper_inf(recorded_period) ORDER BY lower(effective_period)",
                (jurisdiction, key, dimension),
            ).fetchall()
            assert rows == [(*FY2026, fy2026), (*FY2027, fy2027)], (jurisdiction, key, dimension)
