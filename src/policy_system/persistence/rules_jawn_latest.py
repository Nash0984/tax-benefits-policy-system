"""Follow the latest rules jawn release instead of the pinned commit.

`policy-system db-sync` fetches the newest release of the register records the Navigator shares
with rules jawn, checks the pack against the release manifest, and applies each figure that
passes the same audit the Navigator runs on its own rows: the figure appears in its quote, the
source is https on an approved host, and the unit converts. A record that fails any check is
held whole and listed, so a bad figure never reaches the database. A period the Navigator has no
row for is held for review, because adding periods needs a person to choose the chapter.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from collections.abc import Callable, Collection, Iterable
from typing import TYPE_CHECKING, Any

from policy_system.persistence.chapter_text_from_figures import apply_to_postgres_chapters
from policy_system.persistence.repository_models import (
    ParameterRecord,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.persistence.rules_jawn_figures import (
    _REGISTER_ID,
    RulesJawnFigure,
    RulesJawnLockError,
    _figures_from_record,
    apply_to_postgres,
    is_approved_source,
    load_pinned_figures,
    register_id,
)

if TYPE_CHECKING:
    import psycopg

RULES_BASE_URL = "https://rules.appliedpolicysystems.com"
REGISTER_PREFIX = "register."
Getter = Callable[[str], bytes]

_ALL_CURRENT_ROWS_SQL = """
SELECT param_id::text, chapter_id::text, jurisdiction_code, param_key, dimension, value_int, unit,
       lower(effective_period), upper(effective_period), citation, source_quote, source_url,
       checked_date, quote_sha256
FROM parameters
WHERE upper_inf(recorded_period) AND status = 'ACTIVE'
"""


def _http_get(url: str) -> bytes:
    if not url.startswith("https://"):
        raise RulesJawnLockError(f"{url}: rules are fetched over https only")
    request = urllib.request.Request(url, headers={"User-Agent": "policy-system-db-sync"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - https checked above
        body: bytes = response.read()
    return body


def fetch_latest_release(base_url: str = RULES_BASE_URL, get: Getter = _http_get) -> dict[str, Any]:
    """The register pack of the latest release, checked against that release's manifest.

    The release is fetched by commit, so the manifest and the pack describe one release even if
    a newer one is published meanwhile.
    """
    index = json.loads(get(f"{base_url}/v1/releases/latest"))
    commit = str(index["commit"])
    manifest = get(f"{base_url}/v1/releases/{commit}/manifest")
    if hashlib.sha256(manifest).hexdigest() != index["manifestSha256"]:
        raise RulesJawnLockError(f"release {commit}: the manifest does not match its published hash")
    pack = json.loads(get(f"{base_url}/v1/releases/{commit}/pack?roots=&prefixes={REGISTER_PREFIX}&view=full"))
    if pack["release"]["commit"] != commit:
        raise RulesJawnLockError(f"release {commit}: the pack is for {pack['release']['commit']}")
    if pack.get("view") != "full":
        raise RulesJawnLockError(f"release {commit}: the pack view is {pack.get('view')}, not full")
    # The manifest line is: hash of the whole record, hash of its running view, id. The running
    # view leaves out the legal quotes the audit needs, so the pack is read in full.
    record_hashes = {
        parts[2]: parts[0]
        for parts in (line.split(" ") for line in manifest.decode("utf-8").splitlines())
        if len(parts) == 3
    }
    for rule in pack["rules"]:
        if record_hashes.get(rule["id"]) != rule["sha256"]:
            raise RulesJawnLockError(f"{rule['id']}: the pack record does not match the manifest")
    return pack  # type: ignore[no-any-return]


def _audit(
    figure: RulesJawnFigure,
    row: ParameterRecord | None,
    approved_hosts: Collection[str],
) -> str | None:
    """Why a figure must be held, or None when it passes."""
    if row is None:
        return f"{figure.effective_from}: the Navigator has no row for this period; review it"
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


def figures_from_pack(
    pack: dict[str, Any], rows: Iterable[ParameterRecord], approved_hosts: Collection[str]
) -> tuple[list[RulesJawnFigure], list[str]]:
    """The figures that pass the audit, and the reasons for each record held back.

    A record is applied whole or not at all, so one series never mixes two releases.
    """
    series_rows: dict[tuple[str, str, str], list[ParameterRecord]] = {}
    for row in rows:
        series_rows.setdefault((row.jurisdiction_code, row.param_key, row.dimension), []).append(row)
    by_id = {register_id(*series): series for series in series_rows}
    applied: list[RulesJawnFigure] = []
    held: list[str] = []
    for rule in pack["rules"]:
        record = rule["record"]
        rule_id = str(record["id"])
        if not _REGISTER_ID.match(rule_id) or rule_id not in by_id:
            continue
        series = by_id[rule_id]
        try:
            figures = _figures_from_record(record, {rule_id: series})
        except RulesJawnLockError as exc:
            held.append(f"{rule_id}: {exc}")
            continue
        by_period = {(r.effective_from, r.effective_to): r for r in series_rows[series]}
        reasons = [
            reason
            for figure in figures
            if (
                reason := _audit(
                    figure, by_period.get((figure.effective_from, figure.effective_to)), approved_hosts
                )
            )
        ]
        if reasons:
            held.append(f"{rule_id}: {'; '.join(reasons)}")
        else:
            applied.extend(figures)
    return applied, held


def current_rows(connection: psycopg.Connection[Any]) -> list[ParameterRecord]:
    """Every row of the parameters table that is current and active."""
    with connection.cursor() as cur:
        cur.execute(_ALL_CURRENT_ROWS_SQL)
        return [
            ParameterRecord(
                param_id=row[0], chapter_id=row[1], jurisdiction_code=row[2], param_key=row[3],
                dimension=row[4], value_int=row[5], unit=row[6], effective_from=row[7],
                effective_to=row[8], citation=row[9], source_quote=row[10], source_url=row[11],
                checked_date=row[12], quote_sha256=row[13],
            )
            for row in cur.fetchall()
        ]


def apply_latest_to_postgres(
    connection: psycopg.Connection[Any], pack: dict[str, Any], approved_hosts: Collection[str]
) -> tuple[int, list[str]]:
    """Apply the audited figures of `pack`; returns the rows replaced and the records held."""
    figures, held = figures_from_pack(pack, current_rows(connection), approved_hosts)
    return apply_to_postgres(connection, figures), held


def sync_rules_jawn_figures(
    connection: psycopg.Connection[Any],
    approved_hosts: Collection[str],
    *,
    pinned: bool = False,
    base_url: str = RULES_BASE_URL,
    get: Getter = _http_get,
) -> list[str]:
    """Load the rules jawn figures, then the chapter text that quotes them, into one database.

    Returns the lines to print. The text follows whichever figures were loaded.
    """
    lines = _sync_figures(connection, approved_hosts, pinned=pinned, base_url=base_url, get=get)
    changed = apply_to_postgres_chapters(connection, current_rows(connection))
    lines.append(f"Chapter text taken from its figure: {changed} chapters changed.")
    return lines


def _sync_figures(
    connection: psycopg.Connection[Any],
    approved_hosts: Collection[str],
    *,
    pinned: bool,
    base_url: str,
    get: Getter,
) -> list[str]:
    """Load the rules jawn figures and return the lines to print.

    Follows the latest release unless `pinned` is set. When the latest release cannot be read or
    does not match its manifest, the pinned commit applies instead, so a rules outage never stops
    a deploy.
    """
    lines: list[str] = []
    if not pinned:
        try:
            pack = fetch_latest_release(base_url, get)
        except (OSError, ValueError, KeyError, RulesJawnLockError) as exc:
            lines.append(f"WARNING: the latest rules release could not be used ({exc}); using the pinned commit.")
        else:
            replaced, held = apply_latest_to_postgres(connection, pack, approved_hosts)
            lines.append(f"Rules jawn release {str(pack['release']['commit'])[:8]}: {replaced} rows replaced.")
            lines.extend(f"Held: {reason}" for reason in held)
            return lines
    lines.append(f"Rules jawn pinned figures: {apply_to_postgres(connection, load_pinned_figures())} rows replaced.")
    return lines


__all__ = (
    "RULES_BASE_URL",
    "apply_latest_to_postgres",
    "current_rows",
    "fetch_latest_release",
    "figures_from_pack",
    "sync_rules_jawn_figures",
)
