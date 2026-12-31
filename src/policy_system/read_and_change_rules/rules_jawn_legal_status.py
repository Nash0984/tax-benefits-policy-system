"""Where a rule stands in law, read from rules jawn so both tools say the same thing.

A rules jawn rule version can carry ``legal_status``: the day rules jawn last checked it and the
dated steps the rule has been through (proposed, final, challenged, stopped), each with its
citation and address. `rules-jawn/legal-status-lock.json` names the rules jawn commit and the
SHA-256 of every record read here, and `rules-jawn/legal-status-records/` holds those records byte
for byte. Loading stops if a record's hash differs from the lock.

The status on a day is the last step on or before that day, in the order rules jawn lists them.
A rule with no step by then has no recorded status: that means rules jawn has not recorded one,
never that the rule is unchallenged. The status is shown beside an answer and never changes it.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from policy_system.read_and_change_rules.rules_jawn_figures import (
    RULES_JAWN_DIR,
    RulesJawnLockError,
)

LEGAL_STATUS_LOCK_PATH = RULES_JAWN_DIR / "legal-status-lock.json"
LEGAL_STATUS_RECORDS_DIR = RULES_JAWN_DIR / "legal-status-records"

LegalState = Literal["proposed", "final", "challenged", "stopped"]
LEGAL_STATES: frozenset[str] = frozenset({"proposed", "final", "challenged", "stopped"})

# Plain words for each step, as a sentence opening.
STATE_WORDS: dict[str, str] = {
    "proposed": "Proposed",
    "final": "Made final",
    "challenged": "Challenged in court",
    "stopped": "Stopped by a court",
}


@dataclass(frozen=True)
class LegalStatusStep:
    state: LegalState
    on: date
    citation: str
    url: str
    note: str = ""


@dataclass(frozen=True)
class RuleLegalStatus:
    """The legal status rules jawn records for one version of one rule."""

    rule_id: str
    title: str
    version_index: int
    checked_on: date
    steps: tuple[LegalStatusStep, ...]

    def step_on(self, day: date) -> LegalStatusStep | None:
        """The last step on or before ``day``, or None when none is recorded by then."""
        current: LegalStatusStep | None = None
        for step in self.steps:
            if step.on <= day:
                current = step
        return current

    def steps_by(self, day: date) -> tuple[LegalStatusStep, ...]:
        """Every step on or before ``day``, oldest first, so a page can show the whole path."""
        return tuple(step for step in self.steps if step.on <= day)

    def describe(self, day: date) -> str:
        """One plain sentence for ``day``. It never says a rule is unchallenged."""
        step = self.step_on(day)
        if step is None:
            return f"No legal status is recorded for this rule by {day.isoformat()}."
        return f"{STATE_WORDS[step.state]} on {step.on.isoformat()} ({step.citation})."


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _steps(raw: Any, where: str) -> tuple[LegalStatusStep, ...]:
    steps: list[LegalStatusStep] = []
    for item in raw:
        state = item["state"]
        if state not in LEGAL_STATES:
            raise RulesJawnLockError(f"{where}: unknown legal status step {state!r}")
        url = item["url"]
        if not url.startswith("https://"):
            raise RulesJawnLockError(f"{where}: a step's address is not https")
        steps.append(
            LegalStatusStep(
                state=state,
                on=date.fromisoformat(item["on"]),
                citation=item["citation"],
                url=url,
                note=item.get("note", ""),
            )
        )
    return tuple(steps)


def statuses_from_record(record: dict[str, Any]) -> list[RuleLegalStatus]:
    """The legal status of each version of one rules jawn record that carries one."""
    found: list[RuleLegalStatus] = []
    for index, version in enumerate(record.get("versions", [])):
        raw = version.get("legal_status")
        if raw is None:
            continue
        where = f"{record['id']} version {index}"
        found.append(
            RuleLegalStatus(
                rule_id=record["id"],
                title=record.get("title", record["id"]),
                version_index=index,
                checked_on=date.fromisoformat(raw["checked_on"]),
                steps=_steps(raw.get("steps", []), where),
            )
        )
    return found


def load_legal_statuses(
    lock_path: Path = LEGAL_STATUS_LOCK_PATH, records_dir: Path = LEGAL_STATUS_RECORDS_DIR
) -> list[RuleLegalStatus]:
    """Every recorded legal status in the pinned records, after checking each against the lock."""
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    statuses: list[RuleLegalStatus] = []
    for entry in lock["records"]:
        data = (records_dir / entry["path"]).read_bytes()
        if _sha256_hex(data) != entry["sha256"]:
            raise RulesJawnLockError(f"{entry['path']} differs from rules-jawn/legal-status-lock.json")
        record = json.loads(data)
        if record["id"] != entry["id"]:
            raise RulesJawnLockError(f"{entry['path']} holds {record['id']}, not {entry['id']}")
        statuses.extend(statuses_from_record(record))
    return statuses


def legal_statuses_for(rule_id: str, statuses: list[RuleLegalStatus]) -> list[RuleLegalStatus]:
    """The recorded statuses of one rule, by version; empty means none is recorded yet."""
    return [status for status in statuses if status.rule_id == rule_id]


def pin_rules_jawn_legal_status(
    checkout: Path,
    repository: str,
    commit: str,
    commit_time: str,
    out_dir: Path = RULES_JAWN_DIR,
) -> int:
    """Write legal-status-lock.json and copy every rules jawn record carrying legal_status."""
    records_dir = out_dir / "legal-status-records"
    if records_dir.exists():
        shutil.rmtree(records_dir)
    entries: list[dict[str, str]] = []
    for path in sorted((checkout / "rules").rglob("*.json")):
        data = path.read_bytes()
        record = json.loads(data)
        if not statuses_from_record(record):
            continue
        relative = path.relative_to(checkout)
        target = records_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        entries.append(
            {
                "path": relative.as_posix(),
                "id": str(record["id"]),
                "sha256": _sha256_hex(data),
            }
        )
    lock = {
        "repository": repository,
        "commit": commit,
        "commit_time": commit_time,
        "records": entries,
    }
    (out_dir / "legal-status-lock.json").write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return len(entries)
