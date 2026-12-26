"""The Navigator reads the figures it shares with rules jawn from one pinned rules jawn commit."""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from isolated_postgres import isolated_postgres

from policy_system.persistence.repository_models import ParameterRecord
from policy_system.persistence.rules_jawn_figures import (
    NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN,
    RECORDS_DIR,
    RELEASE_LOCK_PATH,
    RENAMED_RULES_JAWN_IDS,
    RulesJawnLockError,
    apply_to_postgres,
    checked_more_recently,
    load_pinned_figures,
    pinned_commit_time,
    read_lock,
    register_id,
    replacements_for,
)
from policy_system.persistence.seed_figure_corrections import (
    _QUOTE_REPLACEMENTS,
    QUOTE_REPLACEMENT_RECORDED_AT,
    unquote_sql_literal,
)
from policy_system.persistence.seed_repository import (
    SeedSqlMemoryRepository,
    _parse_daterange,
    _split_sql_statements,
    _split_sql_tuples,
)

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
SEED = SeedSqlMemoryRepository()


def _current_rows(repo: SeedSqlMemoryRepository) -> list[ParameterRecord]:
    return [row for row, _, _, _, end in repo.parameters if end is None]


def test_the_lock_names_one_commit_and_every_record_matches_its_hash() -> None:
    lock = read_lock()
    assert lock["repository"] == "Nash0984/rules-jawn"
    assert len(lock["commit"]) == 40
    figures = load_pinned_figures()
    assert {figure.rule_id for figure in figures} == {entry["id"] for entry in lock["records"]}
    assert len(lock["records"]) > 150


def test_a_changed_record_stops_loading(tmp_path: Path) -> None:
    records = tmp_path / "records"
    shutil.copytree(RECORDS_DIR, records)
    first = read_lock()["records"][0]["path"]
    target = records / first
    target.write_text(target.read_text(encoding="utf-8").replace('"active"', '"draft"', 1))
    with pytest.raises(RulesJawnLockError, match="differs from"):
        load_pinned_figures(RELEASE_LOCK_PATH, records)


def test_every_pinned_figure_is_the_navigators_current_figure() -> None:
    current = {
        ((r.jurisdiction_code, r.param_key, r.dimension), r.effective_from, r.effective_to): r
        for r in _current_rows(SEED)
    }
    figures = load_pinned_figures()
    newer_navigator_checks = set()
    for figure in figures:
        row = current[(figure.series(), figure.effective_from, figure.effective_to)]
        if checked_more_recently(row, figure):
            newer_navigator_checks.add((figure.rule_id, figure.effective_from.isoformat()))
            continue
        assert row.value_int == figure.navigator_value(row.unit), figure.rule_id
        assert row.citation == figure.citation, figure.rule_id
        assert row.source_quote == figure.source_quote, figure.rule_id
        assert row.source_url == (figure.source_url or row.source_url), figure.rule_id
    assert replacements_for(_current_rows(SEED), figures) == []
    # Rules jawn d95dabc holds the PA ($857) and DC ($384) FY2026 heating allowances the Navigator
    # checked at each agency. The only newer Navigator checks are the listed entries: Philadelphia
    # LOOP's tax year 2025 limits for households of 1 to 8 (migration 044) and California's CHIP
    # limit for FY2026 and FY2027 (migration 045).
    assert newer_navigator_checks == {
        (entry.rule_id, entry.effective_from.isoformat()) for entry in NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN
    }
    assert len(newer_navigator_checks) == 10


def test_the_navigators_own_rows_stay_as_recorded_history() -> None:
    switched_at = pinned_commit_time()
    own = SeedSqlMemoryRepository(apply_rules_jawn=False)
    replaced = replacements_for(_current_rows(own), load_pinned_figures())
    assert replaced, "the pinned commit changes some citations or source addresses"
    item = replaced[0].current
    earlier = SEED.resolve_parameters(
        item.jurisdiction_code,
        item.effective_from,
        [(item.param_key, item.dimension)],
        switched_at - timedelta(seconds=1),
    )[(item.param_key, item.dimension)]
    assert earlier.citation == item.citation
    assert earlier.source_url == item.source_url


def test_records_that_disagree_with_the_navigator_are_not_pinned() -> None:
    ids = {entry["id"] for entry in read_lock()["records"]}
    # Rules jawn removed its $143 record; FNS sets $198.99 (FY2026) and $205.66 (FY2027).
    assert "register.snap-homeless-shelter-cap-cents.default.us" not in ids


def test_the_records_rules_jawn_corrected_are_pinned_with_the_navigators_matching_quotes() -> None:
    ids = {entry["id"] for entry in read_lock()["records"]}
    for name in (
        "liheap-income-limit-bps.default.us",
        "actc-refundable-cap-cents.default.us",
        "ctc-max-per-child-cents.default.us",
        "eitc-investment-cap-cents.default.us",
        "snap-medical-deduction-floor-cents.default.us",
        "snap-gross-limit-bps.default.nm",
        "chip-child-magi-limit-bps.default.nm",
        "doc-vita-photo-id-required.default.us",
    ):
        assert f"register.{name}" in ids, name


def test_postgres_loads_the_same_figures_once() -> None:
    with isolated_postgres(
        "rules-jawn-figures-pg-",
        "PostgreSQL server tools are required for the rules jawn figure check.",
        port=55463,
    ) as connection:
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        figures = load_pinned_figures()
        assert apply_to_postgres(connection, figures) > 0
        assert apply_to_postgres(connection, figures) == 0
        rows = connection.execute(
            "SELECT jurisdiction_code, param_key, dimension, lower(effective_period), value_int,"
            " citation, source_quote, source_url FROM parameters"
            " WHERE upper_inf(recorded_period) AND status = 'ACTIVE'"
        ).fetchall()
        stored = {(r[0], r[1], r[2], r[3]): r[4:] for r in rows}
        seed = {
            (r.jurisdiction_code, r.param_key, r.dimension, r.effective_from): r
            for r in _current_rows(SEED)
        }
        checked = 0
        for figure in figures:
            key = (*figure.series(), figure.effective_from)
            if key not in stored:
                continue  # a row a later migration deprecated in PostgreSQL stays as it was
            checked += 1
            expected = seed[key]
            assert stored[key] == (
                expected.value_int, expected.citation, expected.source_quote, expected.source_url
            ), figure.rule_id
        assert checked > len(figures) * 0.9


def test_the_renamed_vita_photo_id_series_maps_to_its_new_rules_jawn_id() -> None:
    assert (
        register_id("US", "doc_vita_unexpired_photo_id_required", "default")
        == "register.doc-vita-photo-id-required.default.us"
    )
    # A series that was not renamed keeps the id derived from its name.
    assert register_id("US", "snap_medical_deduction_floor_cents", "default") == (
        "register.snap-medical-deduction-floor-cents.default.us"
    )
    assert all(new.startswith("register.") for new in RENAMED_RULES_JAWN_IDS.values())


QUOTE_MIGRATION = MIGRATIONS / "021_navigator_quotes_match_rules_jawn.sql"
VITA_MIGRATION = MIGRATIONS / "022_vita_photo_id_quote_matches_rules_jawn.sql"
FLOOR_AND_CHIP_MIGRATION = MIGRATIONS / "023_actc_floor_and_chip_quotes_match_rules_jawn.sql"


def _corrected_quotes(path: Path = QUOTE_MIGRATION) -> list[tuple[str, ...]]:
    """The (jurisdiction, key, dimension, period, citation, quote, url, checked, sha) rows of 021."""
    rows: list[tuple[str, ...]] = []
    for statement in _split_sql_statements(path.read_text(encoding="utf-8")):
        match = _QUOTE_REPLACEMENTS.match(statement)
        if match:
            rows.extend(tuple(unquote_sql_literal(token) for token in row) for row in _split_sql_tuples(match.group(1)))
    return rows


def test_the_seed_repository_holds_the_corrected_quotes_and_keeps_the_old_rows() -> None:
    corrected = _corrected_quotes()
    assert len(corrected) == 16
    own = SeedSqlMemoryRepository(apply_rules_jawn=False)
    for jurisdiction, key, dimension, period, citation, quote, url, _checked, sha in corrected:
        eff_from, eff_to = _parse_daterange(period)
        rows = [
            (row, end)
            for row, f, t, _, end in own.parameters
            if (row.jurisdiction_code, row.param_key, row.dimension) == (jurisdiction, key, dimension)
            and (f, t) == (eff_from, eff_to)
        ]
        current = [row for row, end in rows if end is None]
        assert len(current) == 1, (key, period)
        assert (current[0].source_quote, current[0].citation, current[0].source_url, current[0].quote_sha256) == (
            quote, citation, url, sha
        )
        # The row it replaced stays as history, closed when the correction was recorded.
        assert any(end == QUOTE_REPLACEMENT_RECORDED_AT for _row, end in rows), (key, period)
    assert QUOTE_REPLACEMENT_RECORDED_AT == datetime(2026, 12, 19, tzinfo=UTC)


def test_the_corrected_quotes_keep_the_sources_characters_in_an_ascii_only_file() -> None:
    raw = QUOTE_MIGRATION.read_text(encoding="utf-8")
    assert raw.isascii()
    quotes = [row[5] for row in _corrected_quotes()]
    assert any("\u00a7" in quote for quote in quotes)  # the section sign
    assert any("\u2019" in quote for quote in quotes) or any("\u2014" in quote for quote in quotes)


def test_postgres_021_to_023_match_the_seed_repository_and_run_twice_without_change() -> None:
    corrected = (
        _corrected_quotes() + _corrected_quotes(VITA_MIGRATION) + _corrected_quotes(FLOOR_AND_CHIP_MIGRATION)
    )
    with isolated_postgres(
        "rules-jawn-021-pg-",
        "PostgreSQL server tools are required for the quote replacement check.",
        port=55471,
    ) as connection:
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        seed = {
            (r.jurisdiction_code, r.param_key, r.dimension, r.effective_from): r
            for r in _current_rows(SeedSqlMemoryRepository(apply_rules_jawn=False))
        }
        count_sql = "SELECT count(*) FROM parameters"
        before = connection.execute(count_sql).fetchone()
        for migration in (QUOTE_MIGRATION, VITA_MIGRATION, FLOOR_AND_CHIP_MIGRATION):
            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
        assert connection.execute(count_sql).fetchone() == before
        for jurisdiction, key, dimension, period, citation, quote, url, _checked, sha in corrected:
            eff_from, _ = _parse_daterange(period)
            rows = connection.execute(
                "SELECT value_int, citation, source_quote, source_url, quote_sha256 FROM parameters"
                " WHERE jurisdiction_code = %s AND param_key = %s AND dimension = %s"
                " AND lower(effective_period) = %s AND upper_inf(recorded_period)",
                (jurisdiction, key, dimension, eff_from),
            ).fetchall()
            assert len(rows) == 1, (key, period)
            expected = seed[(jurisdiction, key, dimension, eff_from)]
            assert rows[0] == (
                expected.value_int, citation, quote, url, sha
            ), (key, period)
            assert (expected.citation, expected.source_quote, expected.source_url) == (citation, quote, url)
            closed = connection.execute(
                "SELECT count(*) FROM parameters WHERE jurisdiction_code = %s AND param_key = %s"
                " AND dimension = %s AND lower(effective_period) = %s AND NOT upper_inf(recorded_period)",
                (jurisdiction, key, dimension, eff_from),
            ).fetchone()
            assert closed is not None and closed[0] >= 1, (key, period)


def test_migration_022_replaces_only_the_vita_photo_id_row() -> None:
    rows = _corrected_quotes(VITA_MIGRATION)
    assert [row[1] for row in rows] == ["doc_vita_unexpired_photo_id_required"]
    assert VITA_MIGRATION.read_text(encoding="utf-8").isascii()


def test_migration_023_replaces_the_actc_floor_and_the_chip_quotes_for_two_periods_each() -> None:
    rows = _corrected_quotes(FLOOR_AND_CHIP_MIGRATION)
    assert sorted((row[1], row[3]) for row in rows) == [
        ("actc_earned_income_floor_cents", "[2025-01-01, 2026-01-01)"),
        ("actc_earned_income_floor_cents", "[2026-01-01, 2027-01-01)"),
        ("chip_child_magi_limit_bps", "[2025-10-01, 2026-10-01)"),
        ("chip_child_magi_limit_bps", "[2026-10-01, 2027-10-01)"),
    ]
    assert FLOOR_AND_CHIP_MIGRATION.read_text(encoding="utf-8").isascii()
    own = SeedSqlMemoryRepository(apply_rules_jawn=False)
    current = {
        (r.param_key, r.effective_from): r for r in _current_rows(own)
        if r.param_key in {"actc_earned_income_floor_cents", "chip_child_magi_limit_bps"}
        and r.jurisdiction_code in {"us", "nm"}
    }
    floor = current[("actc_earned_income_floor_cents", date(2026, 1, 1))]
    assert floor.source_quote.startswith("Subsection (d)(1)(B)(i) shall be applied by substituting")
    assert "$2,500" in floor.source_quote
    chip = current[("chip_child_magi_limit_bps", date(2025, 10, 1))]
    assert "children age 6 to 18 between 190% and 240% FPL" in chip.source_quote


def test_a_record_with_no_active_version_is_not_pinned() -> None:
    ids = {entry["id"] for entry in read_lock()["records"]}
    # Rules jawn retired both versions of these; the Navigator keeps its own figures.
    assert "register.snap-gross-limit-bps.default.ny" not in ids
    assert "register.hcsua-cents.default.us" not in ids


def test_a_record_rules_jawn_extends_past_the_navigators_periods_is_left_out_whole() -> None:
    # Rules jawn d95dabc adds 2027 versions the Navigator has no row for, so the whole record is
    # held for review and the Navigator's own figures stay.
    ids = {entry["id"] for entry in read_lock()["records"]}
    assert "register.pa-pit-rate-bps.default.pa" not in ids
    assert "register.actc-phase-in-bps.default.us" not in ids
