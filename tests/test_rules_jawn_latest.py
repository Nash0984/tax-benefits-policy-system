"""The Navigator follows the latest rules jawn release when the audit passes."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from isolated_postgres import isolated_postgres

from policy_system.read_and_change_rules.rules_jawn_figures import (
    RulesJawnLockError,
    register_id,
    replacements_for,
)
from policy_system.read_and_change_rules.rules_jawn_latest import (
    current_rows,
    fetch_latest_release,
    figures_from_pack,
    sync_rules_jawn_figures,
)
from policy_system.stored_records.repository_models import ParameterRecord
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"

APPROVED = frozenset({"irs.gov", "ecfr.gov"})
COMMIT = "a" * 40


def _rows() -> list[ParameterRecord]:
    seed = SeedSqlMemoryRepository(apply_rules_jawn=False)
    return [row for row, _, _, _, end in seed.parameters if end is None]


def _cents_row() -> ParameterRecord:
    return next(
        row
        for row in _rows()
        if row.unit == "cents" and row.effective_to is not None and row.value_int % 100 == 0
    )


def _record(
    row: ParameterRecord,
    value_cents: int,
    quote: str,
    url: str = "https://www.irs.gov/pub/irs-pdf/p501.pdf",
) -> dict[str, Any]:
    assert row.effective_to is not None
    return {
        "id": register_id(row.jurisdiction_code, row.param_key, row.dimension),
        "unit": "cents",
        "versions": [
            {
                "effective": {
                    "from": row.effective_from.isoformat(),
                    "to": (row.effective_to - timedelta(days=1)).isoformat(),
                },
                "status": "active",
                "value": value_cents,
                "legal_basis": [{"citation": "Test citation", "quote": quote, "url": url}],
                # A new release's change is checked after every Navigator and pinned row was.
                "change": {"at": "2027-06-30"},
            }
        ],
    }


def _pack(*records: dict[str, Any]) -> dict[str, Any]:
    return {
        "release": {"commit": COMMIT, "version": "1.2.0-pre"},
        "view": "full",
        "rules": [{"id": r["id"], "sha256": "0" * 64, "record": r} for r in records],
    }


def test_a_changed_figure_whose_quote_holds_the_new_number_is_applied() -> None:
    row = _cents_row()
    new_cents = row.value_int + 50_000
    record = _record(row, new_cents, f"The amount is ${new_cents // 100:,}.")
    figures, held = figures_from_pack(_pack(record), _rows(), APPROVED)
    assert held == []
    replaced = replacements_for([row], figures)
    assert [item.replacement.value_int for item in replaced] == [new_cents]
    assert replaced[0].replacement.source_quote == f"The amount is ${new_cents // 100:,}."


def test_a_changed_figure_whose_quote_lacks_the_number_is_held() -> None:
    row = _cents_row()
    record = _record(row, row.value_int + 50_000, "The amount is set by the agency each year.")
    figures, held = figures_from_pack(_pack(record), _rows(), APPROVED)
    assert figures == []
    assert len(held) == 1 and record["id"] in held[0] and "quote" in held[0]


def test_a_source_outside_the_approved_hosts_is_held() -> None:
    row = _cents_row()
    new_cents = row.value_int + 50_000
    record = _record(row, new_cents, f"The amount is ${new_cents // 100:,}.", "https://example.com/x")
    figures, held = figures_from_pack(_pack(record), _rows(), APPROVED)
    assert figures == []
    assert "approved" in held[0]


def test_a_period_the_navigator_does_not_hold_is_held_for_review() -> None:
    row = _cents_row()
    record = _record(row, row.value_int, f"The amount is ${row.value_int // 100:,}.")
    record["versions"][0]["effective"] = {"from": "2099-01-01", "to": "2099-12-31"}
    figures, held = figures_from_pack(_pack(record), _rows(), APPROVED)
    assert figures == []
    assert "2099-01-01" in held[0]


def test_a_figure_set_by_rules_with_no_single_number_is_held_whole() -> None:
    # Rules jawn 36787f1 sets New Mexico's and California's CHIP limits by age and county, with
    # "logic" and no "value"; db-sync stopped with a TypeError on such a version.
    row = _cents_row()
    record = _record(row, row.value_int, f"The amount is ${row.value_int // 100:,}.")
    del record["versions"][0]["value"]
    record["versions"][0]["logic"] = {"when": [{"age_under": 6, "then": 30_000}], "else": 24_000}
    figures, held = figures_from_pack(_pack(record), _rows(), APPROVED)
    assert figures == []
    assert len(held) == 1 and record["id"] in held[0] and "no single number" in held[0]


def test_records_that_name_no_navigator_series_are_ignored() -> None:
    record = {"id": "register.no-such-figure.default.us", "unit": "cents", "versions": []}
    assert figures_from_pack(_pack(record), _rows(), APPROVED) == ([], [])


def _fake_get(pack: dict[str, Any], manifest_line_sha: str | None = None) -> Any:
    manifest = "".join(f"{'0' * 64} {'1' * 64} {rule['id']}\n" for rule in pack["rules"])
    index = {
        "commit": COMMIT,
        "version": "1.2.0-pre",
        "manifestSha256": hashlib.sha256(manifest.encode()).hexdigest(),
    }
    served = {
        "https://rules.example/v1/releases/latest": json.dumps(index),
        f"https://rules.example/v1/releases/{COMMIT}/manifest": manifest,
        f"https://rules.example/v1/releases/{COMMIT}/pack?roots=&prefixes=register.&view=full": json.dumps(pack),
    }
    return lambda url: served[url].encode("utf-8")


def test_the_latest_release_is_fetched_by_commit_and_checked_against_its_manifest() -> None:
    row = _cents_row()
    pack = _pack(_record(row, row.value_int, f"${row.value_int // 100:,}"))
    fetched = fetch_latest_release("https://rules.example", _fake_get(pack))
    assert fetched["release"]["commit"] == COMMIT
    assert [rule["id"] for rule in fetched["rules"]] == [rule["id"] for rule in pack["rules"]]


def test_a_pack_that_does_not_match_the_manifest_stops_the_fetch() -> None:
    row = _cents_row()
    pack = _pack(_record(row, row.value_int, f"${row.value_int // 100:,}"))
    get = _fake_get(pack)
    tampered = {**pack, "rules": [{**pack["rules"][0], "sha256": "f" * 64}]}
    served_pack = json.dumps(tampered).encode("utf-8")

    def tampering_get(url: str) -> bytes:
        return served_pack if "/pack" in url else get(url)

    with pytest.raises(RulesJawnLockError, match="manifest"):
        fetch_latest_release("https://rules.example", tampering_get)


def _migrated(connection: Any) -> None:
    for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
        connection.execute(path.read_text(encoding="utf-8"), prepare=False)


def test_db_sync_applies_a_passing_change_once_and_keeps_the_old_row_as_history() -> None:
    with isolated_postgres(
        "rules-jawn-latest-pg-",
        "PostgreSQL server tools are required for the rules jawn latest-release check.",
        port=55464,
    ) as connection:
        _migrated(connection)
        row = next(
            r for r in current_rows(connection)
            if r.unit == "cents" and r.effective_to is not None and r.value_int % 100 == 0
        )
        new_cents = row.value_int + 50_000
        pack = _pack(_record(row, new_cents, f"The amount is ${new_cents // 100:,}."))
        lines = sync_rules_jawn_figures(connection, APPROVED, get=_fake_get(pack), base_url="https://rules.example")
        assert lines[0] == f"Rules jawn release {COMMIT[:8]}: 1 rows replaced."
        again = sync_rules_jawn_figures(connection, APPROVED, get=_fake_get(pack), base_url="https://rules.example")
        assert again[0] == f"Rules jawn release {COMMIT[:8]}: 0 rows replaced."
        stored = [
            r for r in current_rows(connection)
            if (r.jurisdiction_code, r.param_key, r.dimension, r.effective_from)
            == (row.jurisdiction_code, row.param_key, row.dimension, row.effective_from)
        ]
        assert [r.value_int for r in stored] == [new_cents]
        history = connection.execute(
            "SELECT count(*) FROM parameters WHERE jurisdiction_code = %s AND param_key = %s"
            " AND dimension = %s AND lower(effective_period) = %s",
            (row.jurisdiction_code, row.param_key, row.dimension, row.effective_from),
        ).fetchone()
        assert history is not None and history[0] >= 2


def test_db_sync_moves_the_pennsylvania_chip_title_with_its_figure() -> None:
    def chip_text(connection: Any) -> list[tuple[str, str, str]]:
        rows = connection.execute(
            "SELECT title, public_summary, practitioner_guide FROM policy_chapters"
            " WHERE slug = 'pa-chip-magi-ceiling' ORDER BY lower(effective_period)"
        ).fetchall()
        return [(str(a), str(b), str(c)) for a, b, c in rows]

    with isolated_postgres(
        "rules-jawn-latest-chip-pg-",
        "PostgreSQL server tools are required for the rules jawn latest-release check.",
        port=55468,
    ) as connection:
        _migrated(connection)
        chip = [
            r for r in current_rows(connection)
            if (r.jurisdiction_code, r.param_key) == ("pa", "chip_child_magi_limit_bps")
        ]
        assert len(chip) == 2
        # The pinned release already holds 314% (rules jawn's corrected figure); a later release
        # with another figure moves the title, summary and guide with it.
        records = [_record(r, 300, "The limit is 300% FPL.") for r in chip]
        record = {
            **records[0], "unit": "percent", "versions": [r["versions"][0] for r in records],
        }
        url = "https://rules.example"
        sync_rules_jawn_figures(connection, APPROVED, pinned=True)
        assert all("314% FPL" in part for text in chip_text(connection) for part in text[:1])
        lines = sync_rules_jawn_figures(connection, APPROVED, get=_fake_get(_pack(record)), base_url=url)
        assert lines == [
            f"Rules jawn release {COMMIT[:8]}: 2 rows replaced.",
            "Chapter text taken from its figure: 2 chapters changed.",
        ]
        assert len(chip_text(connection)) == 2
        for text in chip_text(connection):
            assert all("300%" in part and "314" not in part for part in text)
        again = sync_rules_jawn_figures(connection, APPROVED, get=_fake_get(_pack(record)), base_url=url)
        assert again[-1] == "Chapter text taken from its figure: 0 chapters changed."


def test_db_sync_holds_a_failing_change_and_changes_no_row() -> None:
    with isolated_postgres(
        "rules-jawn-latest-held-pg-",
        "PostgreSQL server tools are required for the rules jawn latest-release check.",
        port=55465,
    ) as connection:
        _migrated(connection)
        row = next(
            r for r in current_rows(connection)
            if r.unit == "cents" and r.effective_to is not None and r.value_int % 100 == 0
        )
        pack = _pack(_record(row, row.value_int + 50_000, "The agency sets the amount each year."))
        lines = sync_rules_jawn_figures(connection, APPROVED, get=_fake_get(pack), base_url="https://rules.example")
        assert lines[0] == f"Rules jawn release {COMMIT[:8]}: 0 rows replaced."
        assert lines[1].startswith("Held: ") and "quote" in lines[1]
        assert row in current_rows(connection)


def test_db_sync_uses_the_pinned_commit_when_the_latest_release_cannot_be_read() -> None:
    def unreachable(url: str) -> bytes:
        raise OSError("network is unreachable")

    with isolated_postgres(
        "rules-jawn-latest-fallback-pg-",
        "PostgreSQL server tools are required for the rules jawn latest-release check.",
        port=55466,
    ) as connection:
        _migrated(connection)
        lines = sync_rules_jawn_figures(connection, APPROVED, get=unreachable)
        assert lines[0].startswith("WARNING: the latest rules release could not be used")
        assert lines[1].startswith("Rules jawn pinned figures: ")


def test_db_sync_with_pinned_never_reads_the_network() -> None:
    def forbidden(url: str) -> bytes:
        raise AssertionError(url)

    with isolated_postgres(
        "rules-jawn-latest-pinned-pg-",
        "PostgreSQL server tools are required for the rules jawn latest-release check.",
        port=55467,
    ) as connection:
        _migrated(connection)
        lines = sync_rules_jawn_figures(connection, APPROVED, pinned=True, get=forbidden)
        assert lines[0].startswith("Rules jawn pinned figures: ")


def test_a_release_that_cannot_be_loaded_falls_back_to_the_pinned_commit(monkeypatch) -> None:
    import contextlib

    from policy_system.read_and_change_rules import rules_jawn_latest as latest

    class Connection:
        def transaction(self):  # noqa: ANN202
            return contextlib.nullcontext()

    def broken(*_args, **_kwargs):  # noqa: ANN002, ANN003, ANN202
        raise TypeError("unsupported operand type(s) for *: 'NoneType' and 'int'")

    monkeypatch.setattr(latest, "fetch_latest_release", lambda *_a: _pack())
    monkeypatch.setattr(latest, "apply_latest_to_postgres", broken)
    monkeypatch.setattr(latest, "load_pinned_figures", lambda: [])
    monkeypatch.setattr(latest, "apply_to_postgres", lambda _c, figures: len(figures))
    lines = latest._sync_figures(Connection(), APPROVED, pinned=False, base_url="x", get=lambda _u: b"")
    assert lines[0].startswith(f"WARNING: rules release {COMMIT[:8]} could not be loaded (TypeError")
    assert lines[-1] == "Rules jawn pinned figures: 0 rows replaced."
