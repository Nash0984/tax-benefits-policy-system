"""Medicare Savings Program resource limits and the Part B premium hold one amount for each year.

They change every January by law (42 U.S.C. sec. 1396d(p)(1)(C); Social Security Act sec. 1839),
and were held at one amount from January 2025 to September 2028 (migration 035).
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.figure_years import figure_year_note
from policy_system.decide_eligibility.rules.healthcare_ir import (
    build_medicare_savings_program_rule_ir,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _figure(jurisdiction: str, key: str, dimension: str, on: date) -> int:
    rows = REPO.resolve_parameters(jurisdiction, on, [(key, dimension)])
    return rows[(key, dimension)].value_int


@pytest.mark.parametrize(
    ("on", "individual", "couple"),
    [
        (date(2025, 6, 1), 966_000, 1_447_000),
        (date(2026, 6, 1), 995_000, 1_491_000),
        (date(2027, 6, 1), 1_032_000, 1_547_000),
        (date(2028, 6, 1), 1_032_000, 1_547_000),
    ],
)
def test_resource_limits_follow_the_cms_bulletin_for_each_year(
    on: date, individual: int, couple: int
) -> None:
    for jurisdiction in ("pa", "tx", "pr"):
        assert _figure(jurisdiction, "msp_resource_limit_cents", "individual", on) == individual
        assert _figure(jurisdiction, "msp_resource_limit_cents", "couple", on) == couple


@pytest.mark.parametrize(
    ("on", "premium"),
    [(date(2025, 3, 1), 18_500), (date(2026, 3, 1), 20_290), (date(2027, 3, 1), 20_940)],
)
def test_part_b_premium_follows_the_cms_fact_sheet_for_each_year(on: date, premium: int) -> None:
    assert _figure("us", "msp_part_b_monthly_premium_cents", "default", on) == premium


def test_california_had_no_asset_limit_in_2025_and_130000_from_2026() -> None:
    assert _figure("ca", "msp_asset_limit_waived", "default", date(2025, 6, 1)) == 1
    assert _figure("ca", "msp_asset_limit_waived", "default", date(2026, 6, 1)) == 0
    assert _figure("ca", "msp_resource_limit_cents", "individual", date(2026, 6, 1)) == 13_000_000
    assert _figure("ca", "msp_resource_limit_cents", "couple", date(2026, 6, 1)) == 19_500_000


def test_the_rule_reads_each_years_resource_limit_and_premium() -> None:
    _, values_2025 = build_medicare_savings_program_rule_ir(REPO, "pa", date(2025, 11, 1))
    _, values_2027 = build_medicare_savings_program_rule_ir(REPO, "pa", date(2027, 6, 1))
    assert values_2025[("msp_resource_limit_cents", "resolved")] == 966_000
    assert values_2025[("msp_part_b_cents", "resolved")] == 18_500
    assert values_2027[("msp_resource_limit_cents", "resolved")] == 1_032_000
    assert values_2027[("msp_part_b_cents", "resolved")] == 20_940


def test_no_medicare_savings_dollar_figure_holds_one_amount_for_more_than_a_year() -> None:
    long = [
        (row.jurisdiction_code, row.param_key, row.dimension)
        for row, start, end, _, recorded_end in REPO.parameters
        if recorded_end is None
        and row.param_key in {"msp_resource_limit_cents", "msp_part_b_monthly_premium_cents"}
        and end is not None
        and (end - start).days > 366
    ]
    assert long == []


def test_january_to_september_2028_says_it_uses_the_2027_amount() -> None:
    on = date(2028, 3, 1)
    rows = REPO.resolve_parameters("pa", on, [("msp_resource_limit_cents", "individual")])
    assert figure_year_note(rows[("msp_resource_limit_cents", "individual")], on) == (
        "This uses the 2027 amount of the Medicare Savings Program resource limit. "
        "The amount for 2028 is not confirmed."
    )
    own_year = REPO.resolve_parameters("pa", date(2027, 3, 1), [("msp_resource_limit_cents", "individual")])
    assert figure_year_note(own_year[("msp_resource_limit_cents", "individual")], date(2027, 3, 1)) is None
