"""Figures the Navigator reads from rules jawn, the shared rules repository.

The Navigator reads one pinned rules jawn commit. `rules-jawn/release-lock.json` names the
repository, the commit and the SHA-256 of every record it uses, and `rules-jawn/records/` holds
those records byte for byte at the paths they have in rules jawn. Loading stops if a record's
hash differs from the lock.

A record supplies a Navigator figure series (jurisdiction, figure name and dimension) when its
id is `register.<figure-name>.<dimension>.<jurisdiction>`, with hyphens for underscores. Each
active version of the record supplies the figure for the Navigator row with the same effective
dates: its value (converted to the Navigator's unit), citation, verbatim quote and source
address. Rows for dates the record does not cover keep the Navigator's own figure.

`pin_rules_jawn_release` writes the lock and the records from a rules jawn checkout. It takes
each record that passes the audit `db-sync` runs on the latest release (`audit_figure`): the
Navigator has a row for the period, the source is on an approved host, the unit converts and the
quote holds the figure. A rules jawn figure that differs from the Navigator's replaces it, as it
does in the live database, so the pin and the database agree. The pin lists the records it leaves
out, with the reason.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from policy_system.persistence.repository_models import (
    ParameterRecord,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.settings import REPO_ROOT_DIR

if TYPE_CHECKING:
    import psycopg

RULES_JAWN_DIR = REPO_ROOT_DIR / "rules-jawn"
RELEASE_LOCK_PATH = RULES_JAWN_DIR / "release-lock.json"
RECORDS_DIR = RULES_JAWN_DIR / "records"

# How many Navigator units make one rules jawn unit, for each pair of units that differ.
_UNIT_FACTORS: dict[tuple[str, str], int] = {
    ("bps", "percent"): 100,
    ("ppm", "percent"): 10_000,
    ("boolean_int", "bool"): 1,
    ("years", "count"): 1,
}
_REGISTER_ID = re.compile(r"^register\.([a-z0-9-]+)\.([a-z0-9-]+)\.([a-z]+)$")


class RulesJawnLockError(ValueError):
    """The pinned rules jawn records do not match their lock file."""


@dataclass(frozen=True)
class RulesJawnFigure:
    """One dated figure from a pinned rules jawn record, in the Navigator's terms."""

    rule_id: str
    jurisdiction_code: str
    param_key: str
    dimension: str
    effective_from: date
    effective_to: date | None
    value: Any
    rules_jawn_unit: str
    citation: str
    source_quote: str
    source_url: str
    checked_date: date

    def navigator_value(self, navigator_unit: str) -> int:
        """The value in the Navigator's unit; raises when the two units cannot be converted."""
        factor = 1 if navigator_unit == self.rules_jawn_unit else _UNIT_FACTORS.get(
            (navigator_unit, self.rules_jawn_unit)
        )
        if factor is None:
            raise RulesJawnLockError(
                f"{self.rule_id}: no conversion from {self.rules_jawn_unit} to {navigator_unit}"
            )
        scaled = int(self.value) * factor if isinstance(self.value, bool) else self.value * factor
        converted = round(scaled)
        if abs(scaled - converted) > 1e-9:
            raise RulesJawnLockError(f"{self.rule_id}: {self.value} is not a whole {navigator_unit}")
        return int(converted)

    def series(self) -> tuple[str, str, str]:
        return (self.jurisdiction_code, self.param_key, self.dimension)


def _series_key(param_key: str, dimension: str) -> tuple[str, str]:
    return param_key.replace("_", "-"), re.sub(r"[^a-z0-9]+", "-", dimension.lower()).strip("-")


# Rules jawn ids that no longer follow the Navigator's series name. Key: the id derived from the
# series; value: the id rules jawn holds it under now.
RENAMED_RULES_JAWN_IDS = {
    # Rules jawn #83: no IRS source requires the photo ID to be unexpired.
    "register.doc-vita-unexpired-photo-id-required.default.us": "register.doc-vita-photo-id-required.default.us",
}


def register_id(jurisdiction_code: str, param_key: str, dimension: str) -> str:
    """The rules jawn id that holds a Navigator figure series."""
    key, dim = _series_key(param_key, dimension)
    derived = f"register.{key}.{dim}.{jurisdiction_code.lower()}"
    return RENAMED_RULES_JAWN_IDS.get(derived, derived)


def is_approved_source(url: str, approved_hosts: Collection[str]) -> bool:
    """Whether an address is https on an approved host or a subdomain of one; www. is ignored."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").removeprefix("www.")
    return parsed.scheme == "https" and any(
        host == approved.removeprefix("www.") or host.endswith("." + approved.removeprefix("www."))
        for approved in approved_hosts
    )


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _figures_from_record(
    record: dict[str, Any], names: dict[str, tuple[str, str, str]]
) -> list[RulesJawnFigure]:
    """The dated figures of one record. `names` maps a register id to its Navigator series."""
    rule_id = str(record["id"])
    jurisdiction_code, param_key, dimension = names[rule_id]
    figures: list[RulesJawnFigure] = []
    for version in record.get("versions", []):
        if version.get("status") != "active":
            continue
        value = version.get("value")
        if not isinstance(value, (bool, int, float)):
            # A version that sets its figure by rules (by age or county, say) has no one number to
            # store; the record is held whole and the Navigator keeps its own rows.
            raise RulesJawnLockError(
                f"{rule_id}: an active version holds no single number (it sets the figure by rules)"
            )
        quoted = [basis for basis in version.get("legal_basis", []) if basis.get("quote")]
        if not quoted:
            raise RulesJawnLockError(f"{rule_id}: an active version has no quoted source")
        basis = quoted[0]
        effective = version["effective"]
        last_day = effective.get("to")
        change = version.get("change") or {}
        checked = str(change.get("at") or effective["from"])[:10]
        figures.append(
            RulesJawnFigure(
                rule_id=rule_id,
                jurisdiction_code=jurisdiction_code,
                param_key=param_key,
                dimension=dimension,
                effective_from=date.fromisoformat(effective["from"]),
                # rules jawn names the last day a version applies; the Navigator stores the
                # first day it no longer applies.
                effective_to=date.fromisoformat(last_day) + timedelta(days=1) if last_day else None,
                value=version.get("value"),
                rules_jawn_unit=str(record.get("unit")),
                citation=str(basis["citation"]),
                source_quote=str(basis["quote"]),
                source_url=str(basis.get("url") or ""),
                checked_date=date.fromisoformat(checked),
            )
        )
    return figures


def read_lock(lock_path: Path = RELEASE_LOCK_PATH) -> dict[str, Any]:
    """The lock file: repository, commit, commit time and the records the Navigator reads."""
    lock: dict[str, Any] = json.loads(lock_path.read_text(encoding="utf-8"))
    return lock


def pinned_commit_time(lock_path: Path = RELEASE_LOCK_PATH) -> datetime:
    """When the pinned rules jawn commit was made; the seed repository records rows from then."""
    return datetime.fromisoformat(read_lock(lock_path)["commit_time"])


def load_pinned_figures(
    lock_path: Path = RELEASE_LOCK_PATH, records_dir: Path = RECORDS_DIR
) -> list[RulesJawnFigure]:
    """Every dated figure in the pinned records, after checking each record against the lock."""
    lock = read_lock(lock_path)
    figures: list[RulesJawnFigure] = []
    for entry in lock["records"]:
        path = records_dir / entry["path"]
        data = path.read_bytes()
        if _sha256_hex(data) != entry["sha256"]:
            raise RulesJawnLockError(f"{entry['path']} differs from rules-jawn/release-lock.json")
        record = json.loads(data)
        if record["id"] != entry["id"]:
            raise RulesJawnLockError(f"{entry['path']} holds {record['id']}, not {entry['id']}")
        series = (entry["jurisdiction_code"], entry["param_key"], entry["dimension"])
        figures.extend(_figures_from_record(record, {entry["id"]: series}))
    return figures


@dataclass(frozen=True)
class FigureReplacement:
    """A current Navigator row and the row that replaces it with the rules jawn figure."""

    current: ParameterRecord
    replacement: ParameterRecord


@dataclass(frozen=True)
class NavigatorCheckAhead:
    """A figure the Navigator checked at its source after rules jawn's copy, and keeps until rules
    jawn agrees. Each entry is temporary: tests/test_navigator_checks_ahead_of_rules_jawn.py fails
    once the pinned rules jawn figure equals `value`, and db-sync prints a line when the latest
    release does, so the entry is removed."""

    rule_id: str
    effective_from: date
    value: int
    source: str
    checked: date


# The one list of Navigator figures kept over rules jawn's copy. Release d95dabc holds the tax year
# 2026 Philadelphia LOOP limits for tax year 2025 (migration 044); the city's 2025 flyer prints these.
# It also holds California's 322 percent CHIP limit, which covers three counties only (migration 045).
NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN: tuple[NavigatorCheckAhead, ...] = (
    NavigatorCheckAhead(
        "register.chip-child-magi-limit-bps.default.ca", date(2025, 10, 1), 26_600,
        "DHCS Program Income Eligibility Comparison (2025), note 3: OTLICP up to 266% FPL",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.chip-child-magi-limit-bps.default.ca", date(2026, 10, 1), 26_600,
        "DHCS Program Descriptions by FPL, Enclosure 3 (April 27, 2026): 266% FPL, ACA OTLIC",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-1.phl", date(2025, 1, 1), 10_030_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (1 person)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-2.phl", date(2025, 1, 1), 11_460_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (2 people)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-3.phl", date(2025, 1, 1), 12_895_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (3 people)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-4.phl", date(2025, 1, 1), 14_325_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (4 people)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-5.phl", date(2025, 1, 1), 15_475_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (5 people)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-6.phl", date(2025, 1, 1), 16_620_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (6 people)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-7.phl", date(2025, 1, 1), 17_765_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (7 people)",
        date(2026, 12, 26),
    ),
    NavigatorCheckAhead(
        "register.phl-loop-income-limit-cents.hh-size-8.phl", date(2025, 1, 1), 18_910_000,
        "City of Philadelphia LOOP flyer 2025, Income Requirements table (8 people)",
        date(2026, 12, 26),
    ),
)


def listed_check_ahead(
    figure: RulesJawnFigure, entries: Sequence[NavigatorCheckAhead] | None = None
) -> NavigatorCheckAhead | None:
    return next(
        (
            entry
            for entry in (NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN if entries is None else entries)
            if (entry.rule_id, entry.effective_from) == (figure.rule_id, figure.effective_from)
        ),
        None,
    )


def checked_more_recently(
    row: ParameterRecord,
    figure: RulesJawnFigure,
    entries: Sequence[NavigatorCheckAhead] | None = None,
) -> bool:
    """True when this figure is listed in NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN, the Navigator's
    row was checked after rules jawn's figure, and the two differ. Only a listed figure is kept."""
    if listed_check_ahead(figure, entries) is None:
        return False
    try:
        value = figure.navigator_value(row.unit)
    except RulesJawnLockError:
        return False
    return row.checked_date > figure.checked_date and row.value_int != value


def entries_rules_jawn_now_agrees_with(
    figures: Iterable[RulesJawnFigure], entries: Sequence[NavigatorCheckAhead] | None = None
) -> list[str]:
    """The listed entries whose rules jawn figure now equals the Navigator's, to remove."""
    agreeing: list[str] = []
    for figure in figures:
        entry = listed_check_ahead(figure, entries)
        if entry is not None and figure.value == entry.value:
            agreeing.append(f"{entry.rule_id} from {entry.effective_from}")
    return agreeing


def replacements_for(
    current_rows: Iterable[ParameterRecord], figures: Sequence[RulesJawnFigure]
) -> list[FigureReplacement]:
    """The current rows whose figure, citation, quote or address differs from rules jawn's.

    A figure replaces the row of its series with the same effective dates. A row with no such
    figure keeps the Navigator's own figure. Rows that already match need no replacement.
    """
    by_period = {
        (figure.series(), figure.effective_from, figure.effective_to): figure for figure in figures
    }
    out: list[FigureReplacement] = []
    for row in current_rows:
        figure = by_period.get(
            (
                (row.jurisdiction_code, row.param_key, row.dimension),
                row.effective_from,
                row.effective_to,
            )
        )
        if figure is None or checked_more_recently(row, figure):
            continue
        new_fields = {
            "value_int": figure.navigator_value(row.unit),
            "citation": figure.citation,
            "source_quote": figure.source_quote,
            "source_url": figure.source_url or row.source_url,
        }
        if all(getattr(row, name) == value for name, value in new_fields.items()):
            continue
        out.append(
            FigureReplacement(
                current=row,
                replacement=row.model_copy(
                    update={
                        **new_fields,
                        "checked_date": figure.checked_date,
                        "quote_sha256": _sha256_hex(figure.source_quote.encode("utf-8")),
                    }
                ),
            )
        )
    return out


def audit_figure(
    figure: RulesJawnFigure,
    row: ParameterRecord | None,
    approved_hosts: Collection[str],
) -> str | None:
    """Why a figure must be held, or None when it passes.

    The pin step and `db-sync` both run this audit, so the pinned figures and the figures the live
    database loads from the latest release pass the same checks.
    """
    if row is None:
        return f"{figure.effective_from}: the Navigator has no row for this period; review it"
    if checked_more_recently(row, figure):
        return (
            f"{figure.effective_from}: the Navigator checked this period on {row.checked_date} "
            f"and holds {row.value_int}; rules jawn's check is from {figure.checked_date}"
        )
    if not is_approved_source(figure.source_url, approved_hosts):
        return f"{figure.effective_from}: source not on the approved hosts: {figure.source_url}"
    try:
        value = figure.navigator_value(row.unit)
    except RulesJawnLockError as exc:
        return f"{figure.effective_from}: {exc}"
    candidate = row.model_copy(
        update={
            "value_int": value,
            "source_quote": figure.source_quote,
            "quote_sha256": compute_sha256_hex(figure.source_quote),
        }
    )
    ok, message = verify_parameter_against_quote(candidate)
    return None if ok else f"{figure.effective_from}: the quote does not hold the figure ({message})"


def pin_rules_jawn_release(
    checkout: Path,
    navigator_rows: Sequence[ParameterRecord],
    repository: str,
    commit: str,
    commit_time: str,
    approved_hosts: Collection[str],
    out_dir: Path = RULES_JAWN_DIR,
) -> list[str]:
    """Write the lock and records for the rules jawn checkout at `commit`.

    Takes each `register.*` record that names a Navigator series and passes `audit_figure` for
    every period, the audit `db-sync` runs on the latest release, so the pin and the live database
    hold the same figures. Returns the ids left out, with the reason.
    """
    series_rows: dict[tuple[str, str, str], list[ParameterRecord]] = {}
    for row in navigator_rows:
        series_rows.setdefault((row.jurisdiction_code, row.param_key, row.dimension), []).append(row)
    by_id = {
        register_id(*series): series for series in series_rows
    }
    entries: list[dict[str, str]] = []
    left_out: list[str] = []
    records_dir = out_dir / "records"
    if records_dir.exists():
        shutil.rmtree(records_dir)
    for path in sorted((checkout / "rules").rglob("*.json")):
        data = path.read_bytes()
        record = json.loads(data)
        rule_id = str(record.get("id", ""))
        if not _REGISTER_ID.match(rule_id) or rule_id not in by_id:
            continue
        series = by_id[rule_id]
        try:
            figures = _figures_from_record(record, {rule_id: series})
        except RulesJawnLockError as exc:
            left_out.append(f"{rule_id}: {exc}")
            continue
        if not figures:
            # Rules jawn marked every version not to be used; the Navigator keeps its own figure.
            left_out.append(f"{rule_id}: no active version")
            continue
        by_period = {(r.effective_from, r.effective_to): r for r in series_rows[series]}
        reasons = [
            reason
            for figure in figures
            if (
                reason := audit_figure(
                    figure, by_period.get((figure.effective_from, figure.effective_to)), approved_hosts
                )
            )
        ]
        if reasons:
            left_out.append(f"{rule_id}: {'; '.join(reasons)}")
            continue
        relative = path.relative_to(checkout)
        target = records_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        entries.append(
            {
                "path": relative.as_posix(),
                "id": rule_id,
                "sha256": _sha256_hex(data),
                "jurisdiction_code": series[0],
                "param_key": series[1],
                "dimension": series[2],
            }
        )
    lock = {
        "repository": repository,
        "commit": commit,
        "commit_time": commit_time,
        "records": entries,
    }
    (out_dir / "release-lock.json").write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return left_out


SeedParameterRow = tuple[ParameterRecord, date, date | None, datetime, datetime | None]


def apply_to_seed_rows(
    rows: list[SeedParameterRow], figures: Sequence[RulesJawnFigure], recorded_at: datetime
) -> list[SeedParameterRow]:
    """The seed repository's rows with each replaced row closed at `recorded_at` and its
    rules jawn replacement added from then on."""
    current = [row for row, _, _, _, end in rows if end is None]
    replacements = {item.current.param_id: item.replacement for item in replacements_for(current, figures)}
    out: list[SeedParameterRow] = []
    added: list[SeedParameterRow] = []
    for row, eff_from, eff_to, start, end in rows:
        replacement = replacements.get(row.param_id) if end is None else None
        if replacement is None:
            out.append((row, eff_from, eff_to, start, end))
            continue
        out.append((row, eff_from, eff_to, start, recorded_at))
        new_row = replacement.model_copy(update={"param_id": f"{row.param_id}-rules-jawn"})
        added.append((new_row, eff_from, eff_to, recorded_at, None))
    return out + added


_CURRENT_ROWS_SQL = """
SELECT param_id::text, chapter_id::text, jurisdiction_code, param_key, dimension, value_int, unit,
       lower(effective_period), upper(effective_period), citation, source_quote, source_url,
       checked_date, quote_sha256
FROM parameters
WHERE upper_inf(recorded_period) AND status = 'ACTIVE'
  AND (jurisdiction_code, param_key, dimension) IN (SELECT * FROM unnest(%s::text[], %s::text[], %s::text[]))
"""
_CLOSE_SQL = """
UPDATE parameters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE param_id = %s::uuid AND upper_inf(recorded_period)
"""
_INSERT_SQL = """
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit,
    citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT chapter_id, jurisdiction_code, param_key, dimension, %s, unit, %s, %s, %s, %s, %s,
       effective_period, agency_id
FROM parameters WHERE param_id = %s::uuid
"""


def apply_to_postgres(connection: psycopg.Connection[Any], figures: Sequence[RulesJawnFigure]) -> int:
    """Replace the current PostgreSQL rows whose figure or source differs from rules jawn.

    Each replaced row is closed now and its replacement starts now, in one transaction, so the
    history keeps both. Running it again changes nothing. Returns the number of rows replaced.
    """
    series = sorted({figure.series() for figure in figures})
    if not series:
        return 0
    with connection.transaction(), connection.cursor() as cur:
        cur.execute(
            _CURRENT_ROWS_SQL,
            ([s[0] for s in series], [s[1] for s in series], [s[2] for s in series]),
        )
        current = [
            ParameterRecord(
                param_id=row[0], chapter_id=row[1], jurisdiction_code=row[2], param_key=row[3],
                dimension=row[4], value_int=row[5], unit=row[6], effective_from=row[7],
                effective_to=row[8], citation=row[9], source_quote=row[10], source_url=row[11],
                checked_date=row[12], quote_sha256=row[13],
            )
            for row in cur.fetchall()
        ]
        replacements = replacements_for(current, figures)
        for item in replacements:
            new = item.replacement
            cur.execute(_CLOSE_SQL, (item.current.param_id,))
            cur.execute(
                _INSERT_SQL,
                (new.value_int, new.citation, new.source_quote, new.source_url, new.checked_date,
                 new.quote_sha256, item.current.param_id),
            )
    return len(replacements)
