"""SSI state supplements hold one amount for each year, from each agency or SSA (migration 036).

The supplement for a person living in their own household was held at one amount from January
2025 to September 2028, with a quote no source contained.
"""

from __future__ import annotations

from datetime import date

import pytest

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _supplement(jurisdiction: str, dimension: str, on: date) -> int:
    rows = REPO.resolve_parameters(jurisdiction, on, [("ssi_ssp_monthly_cents", dimension)])
    return rows[("ssi_ssp_monthly_cents", dimension)].value_int


@pytest.mark.parametrize(
    ("jurisdiction", "dimension", "on", "cents"),
    [
        # Vermont: $55.68 and $105.80 in every year (SSA POMS SI 01415.057 to .059).
        ("vt", "individual", date(2025, 6, 1), 5_568),
        ("vt", "couple", date(2027, 6, 1), 10_580),
        # Washington: $35.50 until June 30, 2026, then $33.00 (WSR 26-11-010).
        ("wa", "individual", date(2026, 3, 1), 3_550),
        ("wa", "individual", date(2026, 8, 1), 3_300),
        # Wisconsin: $83.78 and $132.05 until April 30, 2026, then $92.16 and $145.26.
        ("wi", "individual", date(2026, 3, 1), 8_378),
        ("wi", "couple", date(2026, 6, 1), 14_526),
        # Idaho: at most $53 and $20 (IDAPA 16.03.05.514).
        ("id", "individual", date(2026, 6, 1), 5_300),
        ("id", "couple", date(2026, 6, 1), 2_000),
        # Utah pays couples in their own household $5.60 in 2025 and $5.75 in 2026.
        ("ut", "couple", date(2025, 6, 1), 560),
        ("ut", "couple", date(2026, 6, 1), 575),
        ("nj", "couple", date(2026, 6, 1), 2_535),
        ("ok", "individual", date(2026, 9, 1), 4_000),
        ("sd", "individual", date(2026, 6, 1), 1_500),
        ("ny", "individual", date(2027, 6, 1), 8_700),
        ("pa", "couple", date(2025, 6, 1), 3_330),
    ],
)
def test_supplement_follows_its_source_for_each_year(
    jurisdiction: str, dimension: str, on: date, cents: int
) -> None:
    assert _supplement(jurisdiction, dimension, on) == cents


def test_a_year_with_no_source_says_whose_amount_it_uses() -> None:
    rows = REPO.resolve_parameters("mi", date(2025, 6, 1), [("ssi_ssp_monthly_cents", "individual")])
    row = rows[("ssi_ssp_monthly_cents", "individual")]
    assert row.value_int == 1_400
    assert "next year's amount is used" in row.citation


def test_every_new_supplement_row_quotes_its_amount() -> None:
    from policy_system.stored_records.repository_models import verify_parameter_against_quote

    new = [
        row
        for row, _, _, _, end in REPO.parameters
        if end is None and row.param_key == "ssi_ssp_monthly_cents" and row.checked_date == date(2026, 12, 26)
    ]
    assert len(new) == 159
    assert [row.jurisdiction_code for row in new if not verify_parameter_against_quote(row)[0]] == []
