"""The CSV tables in exports/ hold exactly the current chapters and figures the Navigator serves."""

from __future__ import annotations

import csv
from pathlib import Path

from policy_system.read_and_change_rules.cms_table_exports import (
    CHAPTERS_FILE,
    PARAMETERS_FILE,
    chapters_table,
    parameters_table,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

EXPORTS = Path(__file__).resolve().parents[1] / "exports"
REPO = SeedSqlMemoryRepository()


def test_the_exported_tables_match_the_current_chapters_and_figures() -> None:
    # Run `policy-system export-cms-tables` after a change to the chapters or figures.
    for name, expected in ((CHAPTERS_FILE, chapters_table(REPO)), (PARAMETERS_FILE, parameters_table(REPO))):
        with (EXPORTS / name).open(encoding="utf-8", newline="") as handle:
            assert handle.read() == expected, name


def test_the_snap_homeless_shelter_deduction_export_holds_the_checked_figures() -> None:
    with (EXPORTS / PARAMETERS_FILE).open(encoding="utf-8", newline="") as handle:
        rows = [
            (row["Effective From"], row["Integer Value"])
            for row in csv.DictReader(handle)
            if row["Jurisdiction"] == "US" and row["Parameter Key"] == "snap_homeless_shelter_cap_cents"
        ]
    assert rows == [("2025-10-01", "19899"), ("2026-10-01", "20566")]
