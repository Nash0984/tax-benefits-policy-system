"""SNAP utility allowances change each October 1; FY2027 takes each agency's own amounts.

Most utility figures held one amount for October 1, 2025 to September 30, 2027: the FY2026 amount
from the USDA FNS FY2026 table, used for FY2027 too. USDA has posted no FY2027 table, so migration
033 takes each FY2027 amount from the jurisdiction's own SNAP agency, with its words, and fixes
the FY2026 amounts that were wrong. A figure whose agency has published no FY2027 amount keeps
its FY2026 amount; UNPUBLISHED lists those, so a new one cannot slip in unseen.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from policy_system.read_and_change_rules.rules_jawn_figures import (
    NavigatorCheckAhead,
    RulesJawnFigure,
    checked_more_recently,
)
from policy_system.stored_records.repository_models import (
    ParameterRecord,
    verify_parameter_against_quote,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
RECORDED = datetime(2026, 12, 27, tzinfo=UTC)
FY2026 = date(2025, 11, 1)
FY2027 = date(2026, 12, 5)
UTILITY_KEYS = {"hcsua_cents", "lua_cents", "tua_cents"}

# Series whose agency had published no FY2027 amount when checked on December 26, 2026.
UNPUBLISHED = {
    ("al", "hcsua_cents", "default"),
    ("al", "lua_cents", "default"),
    ("al", "tua_cents", "default"),
    ("de", "hcsua_cents", "default"),
    ("de", "lua_cents", "default"),
    ("de", "sua_electricity_cents", "default"),
    ("de", "tua_cents", "default"),
    ("ga", "hcsua_cents", "default"),
    ("ga", "lua_cents", "default"),
    ("ga", "tua_cents", "default"),
    ("gu", "sua_electricity_cents", "default"),
    ("gu", "sua_electricity_cents", "hh_size:1"),
    ("gu", "sua_electricity_cents", "hh_size:10"),
    ("gu", "sua_electricity_cents", "hh_size:11"),
    ("gu", "sua_electricity_cents", "hh_size:12"),
    ("gu", "sua_electricity_cents", "hh_size:13"),
    ("gu", "sua_electricity_cents", "hh_size:2"),
    ("gu", "sua_electricity_cents", "hh_size:3"),
    ("gu", "sua_electricity_cents", "hh_size:4"),
    ("gu", "sua_electricity_cents", "hh_size:5"),
    ("gu", "sua_electricity_cents", "hh_size:6"),
    ("gu", "sua_electricity_cents", "hh_size:7"),
    ("gu", "sua_electricity_cents", "hh_size:8"),
    ("gu", "sua_electricity_cents", "hh_size:9"),
    ("gu", "sua_gas_fuel_cents", "default"),
    ("gu", "sua_gas_fuel_cents", "hh_size:1"),
    ("gu", "sua_gas_fuel_cents", "hh_size:10"),
    ("gu", "sua_gas_fuel_cents", "hh_size:11"),
    ("gu", "sua_gas_fuel_cents", "hh_size:12"),
    ("gu", "sua_gas_fuel_cents", "hh_size:13"),
    ("gu", "sua_gas_fuel_cents", "hh_size:2"),
    ("gu", "sua_gas_fuel_cents", "hh_size:3"),
    ("gu", "sua_gas_fuel_cents", "hh_size:4"),
    ("gu", "sua_gas_fuel_cents", "hh_size:5"),
    ("gu", "sua_gas_fuel_cents", "hh_size:6"),
    ("gu", "sua_gas_fuel_cents", "hh_size:7"),
    ("gu", "sua_gas_fuel_cents", "hh_size:8"),
    ("gu", "sua_gas_fuel_cents", "hh_size:9"),
    ("gu", "sua_sewage_cents", "default"),
    ("gu", "sua_trash_cents", "default"),
    ("gu", "sua_water_cents", "default"),
    ("gu", "sua_water_cents", "hh_size:1"),
    ("gu", "sua_water_cents", "hh_size:10"),
    ("gu", "sua_water_cents", "hh_size:11"),
    ("gu", "sua_water_cents", "hh_size:12"),
    ("gu", "sua_water_cents", "hh_size:13"),
    ("gu", "sua_water_cents", "hh_size:2"),
    ("gu", "sua_water_cents", "hh_size:3"),
    ("gu", "sua_water_cents", "hh_size:4"),
    ("gu", "sua_water_cents", "hh_size:5"),
    ("gu", "sua_water_cents", "hh_size:6"),
    ("gu", "sua_water_cents", "hh_size:7"),
    ("gu", "sua_water_cents", "hh_size:8"),
    ("gu", "sua_water_cents", "hh_size:9"),
    ("gu", "tua_cents", "default"),
    ("hi", "sua_electricity_cents", "default"),
    ("hi", "sua_electricity_cents", "hh_size:1"),
    ("hi", "sua_electricity_cents", "hh_size:10"),
    ("hi", "sua_electricity_cents", "hh_size:2"),
    ("hi", "sua_electricity_cents", "hh_size:3"),
    ("hi", "sua_electricity_cents", "hh_size:4"),
    ("hi", "sua_electricity_cents", "hh_size:5"),
    ("hi", "sua_electricity_cents", "hh_size:6"),
    ("hi", "sua_electricity_cents", "hh_size:7"),
    ("hi", "sua_electricity_cents", "hh_size:8"),
    ("hi", "sua_electricity_cents", "hh_size:9"),
    ("hi", "sua_sewage_cents", "default"),
    ("hi", "sua_water_cents", "default"),
    ("hi", "sua_water_cents", "hh_size:1"),
    ("hi", "sua_water_cents", "hh_size:10"),
    ("hi", "sua_water_cents", "hh_size:2"),
    ("hi", "sua_water_cents", "hh_size:3"),
    ("hi", "sua_water_cents", "hh_size:4"),
    ("hi", "sua_water_cents", "hh_size:5"),
    ("hi", "sua_water_cents", "hh_size:6"),
    ("hi", "sua_water_cents", "hh_size:7"),
    ("hi", "sua_water_cents", "hh_size:8"),
    ("hi", "sua_water_cents", "hh_size:9"),
    ("hi", "tua_cents", "default"),
    ("ia", "hcsua_cents", "default"),
    ("ia", "lua_cents", "default"),
    ("ia", "tua_cents", "default"),
    ("id", "hcsua_cents", "default"),
    ("id", "lua_cents", "default"),
    ("id", "sua_electricity_cents", "default"),
    ("id", "tua_cents", "default"),
    ("ms", "hcsua_cents", "default"),
    ("ms", "lua_cents", "default"),
    ("ms", "tua_cents", "default"),
    ("nv", "hcsua_cents", "default"),
    ("nv", "lua_cents", "default"),
    ("nv", "sua_electricity_cents", "default"),
    ("nv", "tua_cents", "default"),
    ("tn", "hcsua_cents", "default"),
    ("tn", "hcsua_cents", "hh_size:1"),
    ("tn", "hcsua_cents", "hh_size:10"),
    ("tn", "hcsua_cents", "hh_size:2"),
    ("tn", "hcsua_cents", "hh_size:3"),
    ("tn", "hcsua_cents", "hh_size:4"),
    ("tn", "hcsua_cents", "hh_size:5"),
    ("tn", "hcsua_cents", "hh_size:6"),
    ("tn", "hcsua_cents", "hh_size:7"),
    ("tn", "hcsua_cents", "hh_size:8"),
    ("tn", "hcsua_cents", "hh_size:9"),
    ("tn", "lua_cents", "default"),
    ("tn", "tua_cents", "default"),
    ("va", "hcsua_cents", "default"),
    ("va", "hcsua_cents", "hh_size:1"),
    ("va", "hcsua_cents", "hh_size:2"),
    ("va", "hcsua_cents", "hh_size:3"),
    ("va", "hcsua_cents", "hh_size:4"),
    ("va", "hcsua_cents", "hh_size:5"),
    ("va", "hcsua_cents", "hh_size:6"),
    ("va", "tua_cents", "default"),
    ("vi", "tua_cents", "default"),
}


def _amount(jurisdiction: str, key: str, dimension: str, on: date) -> int:
    row = REPO.resolve_parameters(jurisdiction, on, [(key, dimension)], RECORDED)[(key, dimension)]
    return row.value_int


@pytest.mark.parametrize(
    ("jurisdiction", "key", "dimension", "fy2026", "fy2027"),
    [
        # PA DHS SNAP Handbook 560 Appendix A: heating, non-heating, limited, phone.
        ("pa", "hcsua_cents", "default", 85_700, 88_700),
        ("pa", "lua_cents", "default", 48_800, 50_500),
        ("pa", "sua_electricity_cents", "default", 12_800, 13_200),
        ("pa", "tua_cents", "default", 10_700, 11_100),
        # Texas Works Bulletin 26-16: SUA $464, BUA $417, telephone $64 from October 1, 2026.
        ("tx", "lua_cents", "default", 40_000, 41_700),
        ("tx", "tua_cents", "default", 6_200, 6_400),
        # NY OTDA GIS 26DC045 and its notice: Rest of State and Nassau/Suffolk utility allowances.
        ("ny", "lua_cents", "default", 35_500, 36_800),
        ("ny", "lua_cents", "region:nassau_suffolk", 38_800, 40_200),
        # District of Columbia heating allowance: FNS FY2026 table, then DC's own manual.
        ("dc", "hcsua_cents", "default", 38_400, 39_700),
        # Maryland FIA Action Transmittal 26-05: telephone $40 from October 1, 2025.
        ("md", "tua_cents", "default", 4_000, 4_200),
    ],
)
def test_each_fiscal_year_has_the_agencys_amount(
    jurisdiction: str, key: str, dimension: str, fy2026: int, fy2027: int
) -> None:
    assert _amount(jurisdiction, key, dimension, FY2026) == fy2026
    assert _amount(jurisdiction, key, dimension, FY2027) == fy2027


def test_wisconsin_changed_its_amounts_on_may_1_2026() -> None:
    # Operations Memo 25-13 from October 1, 2025; Operations Memo 26-30 from May 1, 2026;
    # Operations Memo 26-32 from October 1, 2026.
    amounts = [_amount("wi", "hcsua_cents", "default", day) for day in (FY2026, date(2026, 6, 1), FY2027)]
    assert amounts == [55_300, 87_000, 93_000]


def _current_utility_rows() -> list[ParameterRecord]:
    return [
        row
        for row in REPO.list_all_parameter_records()
        if row.param_key in UTILITY_KEYS
        or (row.param_key.startswith("sua_") and row.param_key.endswith("_cents"))
    ]


def test_no_fy2026_amount_is_used_for_fy2027_unless_the_agency_has_published_none() -> None:
    carried = sorted(
        (row.jurisdiction_code, row.param_key, row.dimension)
        for row in _current_utility_rows()
        if row.jurisdiction_code != "us"
        and row.effective_from < date(2026, 10, 1)
        and (row.effective_to is None or row.effective_to > date(2026, 10, 1))
    )
    assert set(carried) <= UNPUBLISHED, sorted(set(carried) - UNPUBLISHED)


def test_every_utility_quote_shows_its_amount() -> None:
    failing = [
        (row.jurisdiction_code, row.param_key, row.dimension, row.effective_from)
        for row in _current_utility_rows()
        if not verify_parameter_against_quote(row)[0]
    ]
    assert failing == []


def _row(value: int, checked: date) -> ParameterRecord:
    return next(
        row for row in REPO.list_all_parameter_records()
        if (row.jurisdiction_code, row.param_key, row.effective_from) == ("pa", "hcsua_cents", date(2025, 10, 1))
    ).model_copy(update={"value_int": value, "checked_date": checked})


def _figure(value: int, checked: date) -> RulesJawnFigure:
    return RulesJawnFigure(
        rule_id="register.hcsua-cents.default.pa", jurisdiction_code="pa", param_key="hcsua_cents",
        dimension="default", effective_from=date(2025, 10, 1), effective_to=date(2026, 10, 1),
        value=value, rules_jawn_unit="cents", citation="c", source_quote=f"${value // 100}",
        source_url="https://example.gov", checked_date=checked,
    )


def test_a_listed_newer_check_wins_until_rules_jawn_records_a_later_one() -> None:
    # Pennsylvania's $857 FY2026 heating allowance was listed until release d95dabc agreed with it.
    day = date(2026, 12, 26)
    listed = (NavigatorCheckAhead("register.hcsua-cents.default.pa", date(2025, 10, 1), 85_700, "PA DHS", day),)
    assert checked_more_recently(_row(85_700, day), _figure(88_700, day - timedelta(days=19)), listed)
    assert not checked_more_recently(_row(85_700, day), _figure(88_700, day + timedelta(days=1)), listed)
    assert not checked_more_recently(_row(85_700, day), _figure(85_700, day - timedelta(days=19)), listed)
    assert not checked_more_recently(_row(85_700, day), _figure(88_700, day - timedelta(days=19)))


def test_maine_keeps_its_adopted_amounts_until_its_next_rule_is_adopted() -> None:
    # SNAP Rule #248P (FY2027 amounts $1,183 and $646) is only proposed; Rule #244 is adopted.
    assert _amount("me", "hcsua_cents", "default", FY2027) == 109_600
    assert _amount("me", "lua_cents", "default", FY2027) == 59_800
    assert _amount("me", "hcsua_cents", "default", FY2026) == 109_600


def test_no_jurisdiction_falls_back_to_a_federal_heating_allowance() -> None:
    # Each agency sets its own (7 CFR 273.9(d)(6)(iii)); the $464 "us" rows came from Texas.
    assert [
        row for row in REPO.list_all_parameter_records()
        if row.jurisdiction_code == "us" and row.param_key in UTILITY_KEYS
    ] == []
    from policy_system.decide_eligibility.rules.evaluator_params import resolve_snap_hcsua_param

    for jurisdiction in ("gu", "hi"):
        record, error = resolve_snap_hcsua_param(REPO, jurisdiction, FY2027, 3)
        assert error is None and record is not None
        assert record.jurisdiction_code == jurisdiction
