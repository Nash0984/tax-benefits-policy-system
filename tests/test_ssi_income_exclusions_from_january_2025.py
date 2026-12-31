"""SSI income exclusions cover January to September 2025, with the regulation's own words (migration 027).

The $20 general income exclusion and the $65 and one-half earned income exclusions held figures only
from October 1, 2025, while the SSI federal benefit rate and resource limit start January 1, 2025, so
SSI had no answer for January to September 2025. Migration 027 adds those months and replaces the
summarized quotes with the eCFR text of 20 CFR 416.1124(c)(12) and 416.1112(c)(5) and (c)(7).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from isolated_postgres import isolated_postgres

from policy_system.decide_eligibility.rules.ir_programs_core_benefits import build_ssi_rule_ir
from policy_system.stored_records.repository import ParameterRecord, verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
SSI_EXCLUSIONS_MIGRATION = MIGRATIONS / "027_ssi_income_exclusions_from_january_2025.sql"
REPO = SeedSqlMemoryRepository()

GENERAL_QUOTE = (
    "The first $20 of any unearned income in a month other than income in the form of in-kind support"
    " and maintenance received in the household of another (see \u00a7 416.1131) and income based on need."
)
EXPECTED = {
    "ssi_general_income_exclusion_cents": (2000, "20 CFR sec. 416.1124(c)(12)", GENERAL_QUOTE),
    "ssi_earned_income_exclusion_cents": (6500, "20 CFR sec. 416.1112(c)(5)", "$65 of earned income in a month;"),
    "ssi_earned_income_remainder_disregard_bps": (
        5000,
        "20 CFR sec. 416.1112(c)(7)",
        "One-half of remaining earned income in a month;",
    ),
}
PERIODS = ((date(2025, 1, 1), date(2025, 10, 1)), (date(2025, 10, 1), date(2028, 1, 1)))


def _current_rows(key: str) -> list[tuple[ParameterRecord, date, date | None]]:
    return sorted(
        (
            (param, eff_from, eff_to)
            for param, eff_from, eff_to, _start, end in REPO.parameters
            if end is None and param.jurisdiction_code == "us" and param.param_key == key
        ),
        key=lambda row: row[1],
    )


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_each_exclusion_has_both_periods_with_the_regulation_words(key: str) -> None:
    value, citation, quote = EXPECTED[key]
    rows = _current_rows(key)
    assert [(eff_from, eff_to) for _, eff_from, eff_to in rows] == list(PERIODS)
    for param, _, _ in rows:
        assert (param.value_int, param.citation, param.source_quote) == (value, citation, quote)
        assert param.source_url.startswith("https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/")
        assert verify_parameter_against_quote(param)[0], key


@pytest.mark.parametrize("as_of", [date(2025, 1, 1), date(2025, 6, 15), date(2025, 9, 30), date(2025, 10, 1)])
@pytest.mark.parametrize("jurisdiction", ["us", "phl", "ca", "ny"])
def test_ssi_builds_for_every_month_of_2025(jurisdiction: str, as_of: date) -> None:
    for is_couple in (False, True):
        _, values = build_ssi_rule_ir(REPO, jurisdiction, as_of, is_couple=is_couple)
        assert values[("ssi_general_income_exclusion_cents", "default")] == 2000
        assert values[("ssi_earned_income_exclusion_cents", "default")] == 6500


def test_one_half_written_out_passes_the_figure_in_quote_check() -> None:
    rows = _current_rows("ssi_earned_income_remainder_disregard_bps")
    assert rows and all(verify_parameter_against_quote(param)[0] for param, _, _ in rows)


def test_migration_027_is_ascii_only() -> None:
    assert SSI_EXCLUSIONS_MIGRATION.read_text(encoding="utf-8").isascii()


def test_postgres_027_matches_the_seed_repository_and_runs_twice_without_change() -> None:
    with isolated_postgres(
        "ssi-exclusions-027-pg-",
        "PostgreSQL server tools are required for the SSI exclusions check.",
        port=55473,
    ) as connection:
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        count_sql = "SELECT count(*) FROM parameters"
        before = connection.execute(count_sql).fetchone()
        connection.execute(SSI_EXCLUSIONS_MIGRATION.read_text(encoding="utf-8"), prepare=False)
        assert connection.execute(count_sql).fetchone() == before
        for key, (value, citation, quote) in EXPECTED.items():
            rows = connection.execute(
                "SELECT lower(effective_period), upper(effective_period), value_int, citation, source_quote"
                " FROM parameters WHERE jurisdiction_code = 'us' AND param_key = %s AND dimension = 'default'"
                " AND upper_inf(recorded_period) ORDER BY lower(effective_period)",
                (key,),
            ).fetchall()
            assert rows == [(start, end, value, citation, quote) for start, end in PERIODS], key
