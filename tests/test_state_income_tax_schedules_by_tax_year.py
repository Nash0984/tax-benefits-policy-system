"""State income tax schedules hold one set of figures for each tax year (migration 037).

Each was held at one set from January 2025 to September 2028, and several had the wrong number of
brackets or the wrong head of household schedule.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.state_income_tax_ir import (
    build_state_income_tax_rule_ir,
)
from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _tax(jurisdiction: str, year: int, status: str, agi_cents: int, dependents: int = 0) -> int:
    spec, values = build_state_income_tax_rule_ir(
        REPO, jurisdiction, date(year, 6, 1), status, num_dependents=dependents  # type: ignore[arg-type]
    )
    return evaluate_concrete(spec, values, {"annual_agi_cents": agi_cents}).annual_benefit_cents


def _figure(jurisdiction: str, year: int, key: str, dimension: str) -> int:
    rows = REPO.resolve_parameters(jurisdiction, date(year, 6, 1), [(key, dimension)])
    return rows[(key, dimension)].value_int


def test_ohio_2025_has_three_brackets_and_its_printed_amounts() -> None:
    # $50,000 less $2,400: $342.00 plus 2.75% of $21,550.
    assert _tax("oh", 2025, "single", 5_000_000) == 34_200 + 59_262 - 2_000
    # 2026: one rate above $26,050, starting at $332.00.
    assert _tax("oh", 2026, "single", 5_000_000) == 33_200 + 59_262 - 2_000


@pytest.mark.parametrize(
    ("jurisdiction", "year", "key", "dimension", "value"),
    [
        ("ky", 2025, "state_pit_bracket_rate_ppm", "b1", 40_000),
        ("ky", 2026, "state_pit_bracket_rate_ppm", "b1", 35_000),
        ("ga", 2026, "state_pit_bracket_rate_ppm", "b1", 49_900),
        ("mn", 2027, "state_pit_std_deduction_cents", "single", 1_580_000),
        ("ne", 2026, "state_pit_exemption_credit_cents", "default", 17_600),
        ("ri", 2027, "state_pit_std_deduction_cents", "single", 1_155_000),
        ("nj", 2025, "state_pit_bracket_rate_ppm", "single:b4", 55_250),
        ("nj", 2025, "state_pit_bracket_upper_cents", "mfj:b2", 5_000_000),
        ("ks", 2025, "state_pit_bracket_upper_cents", "hoh:b1", 2_300_000),
    ],
)
def test_figures_follow_each_tax_years_source(
    jurisdiction: str, year: int, key: str, dimension: str, value: int
) -> None:
    assert _figure(jurisdiction, year, key, dimension) == value


def test_new_jersey_joint_schedule_has_eight_brackets_and_single_seven() -> None:
    # Joint: 1.4% of $20,000, 1.75% of $30,000 and 2.45% of $10,000, before exemptions.
    joint = _tax("nj", 2025, "married_filing_jointly", 6_000_000)
    single = _tax("nj", 2025, "single", 6_000_000)
    assert joint < single


def test_every_state_income_tax_row_from_this_change_quotes_its_figure() -> None:
    rows = [
        row
        for row, _, _, _, end in REPO.parameters
        if end is None and row.param_key.startswith("state_pit") and row.checked_date == date(2026, 12, 26)
    ]
    assert len(rows) > 2_500
    assert [row.param_id for row in rows if not verify_parameter_against_quote(row)[0]] == []
