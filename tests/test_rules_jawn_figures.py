"""The Navigator reads the figures it shares with rules jawn from one pinned rules jawn commit."""

from __future__ import annotations

import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from isolated_postgres import isolated_postgres

from policy_system.persistence.repository_models import ParameterRecord
from policy_system.persistence.rules_jawn_figures import (
    RECORDS_DIR,
    RELEASE_LOCK_PATH,
    RENAMED_RULES_JAWN_IDS,
    RulesJawnLockError,
    apply_to_postgres,
    load_pinned_figures,
    pinned_commit_time,
    read_lock,
    register_id,
    replacements_for,
)
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository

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
    for figure in figures:
        row = current[(figure.series(), figure.effective_from, figure.effective_to)]
        assert row.value_int == figure.navigator_value(row.unit), figure.rule_id
        assert row.citation == figure.citation, figure.rule_id
        assert row.source_quote == figure.source_quote, figure.rule_id
        assert row.source_url == (figure.source_url or row.source_url), figure.rule_id
    assert replacements_for(_current_rows(SEED), figures) == []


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
    # $143 in rules jawn; FNS sets $198.99 (FY2026) and $205.66 (FY2027).
    assert "register.snap-homeless-shelter-cap-cents.default.us" not in ids
    # Its quote is not the words of 42 U.S.C. 8624(b)(2)(B); migration 017 corrected it.
    assert "register.liheap-income-limit-bps.default.us" not in ids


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
