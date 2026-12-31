"""Where a rule stands in law comes from rules jawn's legal_status, read from a pinned commit."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from policy_system.read_and_change_rules.rules_jawn_figures import RulesJawnLockError
from policy_system.read_and_change_rules.rules_jawn_legal_status import (
    LEGAL_STATUS_LOCK_PATH,
    LEGAL_STATUS_RECORDS_DIR,
    legal_statuses_for,
    load_legal_statuses,
)

STATUSES = load_legal_statuses()
REFUND = "federal.refundable-credits.refunded-portion"


def test_every_pinned_record_loads_and_each_step_has_a_citation_and_address() -> None:
    assert STATUSES
    for status in STATUSES:
        assert status.steps
        for step in status.steps:
            assert step.citation and step.url.startswith("https://")


def test_the_last_step_on_or_before_the_day_is_the_status() -> None:
    (status,) = legal_statuses_for(REFUND, STATUSES)
    assert status.step_on(date(2026, 8, 19)) is None
    proposed = status.step_on(date(2026, 9, 1))
    assert proposed is not None and proposed.state == "proposed"
    # Two steps share December 23: the final rule (T.D. 10064), then a second lawsuit.
    latest = status.step_on(date(2026, 12, 23))
    assert latest is not None and latest.state == "challenged"
    assert [s.state for s in status.steps_by(date(2026, 12, 23))] == [
        "proposed", "challenged", "final", "challenged",
    ]
    assert any("T.D. 10064" in s.citation for s in status.steps)


def test_no_recorded_step_never_reads_as_unchallenged() -> None:
    (status,) = legal_statuses_for(REFUND, STATUSES)
    words = status.describe(date(2026, 1, 1)).lower()
    assert "no legal status is recorded" in words
    assert "unchallenged" not in words and "no challenge" not in words
    assert legal_statuses_for("federal.no-such-rule", STATUSES) == []


def test_a_record_that_differs_from_the_lock_stops_loading(tmp_path: Path) -> None:
    records = tmp_path / "records"
    shutil.copytree(LEGAL_STATUS_RECORDS_DIR, records)
    lock = json.loads(LEGAL_STATUS_LOCK_PATH.read_text(encoding="utf-8"))
    changed = records / lock["records"][0]["path"]
    changed.write_bytes(changed.read_bytes() + b"\n")
    lock_path = tmp_path / "lock.json"
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    with pytest.raises(RulesJawnLockError):
        load_legal_statuses(lock_path, records)
