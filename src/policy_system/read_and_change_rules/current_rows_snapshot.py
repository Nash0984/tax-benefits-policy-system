"""Keeps the current chapters, figures and jurisdictions in memory between requests.

Public pages read the same few thousand rows again and again: the chat page asked the database
for its jurisdiction's chapters 91 times per view (about 7 MB), and the studio page read every
figure (about 3.4 MB). These rows change only when ``policy-system db-sync`` runs before a deploy
or an Owner publishes a revision. So the rows that are current now are read once, kept here, and
read again only when a small fingerprint query (a few hundred bytes, at most once a minute) says
they changed, or when this process publishes a revision.

Only reads "as of now" use the snapshot. A read as of an earlier recorded time goes to the
database, since only the database keeps the history.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from policy_system.stored_records.repository_models import (
    JurisdictionRecord,
    ParameterRecord,
    PolicyChapterRecord,
)

# The provenance fingerprint, plus the jurisdictions: counts, newest and latest-closed recorded
# times and a checksum of every figure. A new version, a closed version, a delete or an edit
# changes it.
CURRENT_ROWS_FINGERPRINT_SQL = """
SELECT
    (p.parameter_rows) AS parameter_rows,
    p.parameter_newest,
    p.parameter_last_closed,
    p.parameter_checksum,
    c.chapter_rows,
    c.chapter_newest,
    c.chapter_last_closed,
    j.jurisdiction_checksum
FROM (
    SELECT
        count(*) AS parameter_rows,
        max(lower(recorded_period)) AS parameter_newest,
        max(upper(recorded_period)) FILTER (WHERE NOT upper_inf(recorded_period))
            AS parameter_last_closed,
        coalesce(sum(hashtextextended(
            param_id::text || ':' || value_int::text || ':' || coalesce(quote_sha256, ''), 0
        )::numeric), 0) AS parameter_checksum
    FROM parameters
) AS p
CROSS JOIN (
    SELECT
        count(*) AS chapter_rows,
        max(lower(recorded_period)) AS chapter_newest,
        max(upper(recorded_period)) FILTER (WHERE NOT upper_inf(recorded_period))
            AS chapter_last_closed
    FROM policy_chapters
) AS c
CROSS JOIN (
    SELECT
        coalesce(sum(hashtextextended(
            code || ':' || coalesce(parent_code, '') || ':' || name || ':' || level, 0
        )::numeric), 0) AS jurisdiction_checksum
    FROM jurisdictions
) AS j;
"""

_JURISDICTIONS_SQL = "SELECT code, parent_code, name, level FROM jurisdictions;"
_CHAPTERS_SQL = """
SELECT
    c.chapter_id::text AS chapter_id, c.slug, c.program, c.jurisdiction_code, c.citation, c.title,
    lower(c.effective_period) AS effective_from, upper(c.effective_period) AS effective_to,
    c.public_summary, c.practitioner_guide, c.verbatim_authority, c.source_url
FROM policy_chapters c
WHERE upper_inf(c.recorded_period) AND lower(c.recorded_period) <= now();
"""
_PARAMETERS_SQL = """
SELECT
    p.param_id::text AS param_id, p.chapter_id::text AS chapter_id, p.jurisdiction_code,
    p.param_key, p.dimension, p.value_int, p.unit,
    lower(p.effective_period) AS effective_from, upper(p.effective_period) AS effective_to,
    p.citation, p.source_quote, p.source_url, p.checked_date, p.quote_sha256
FROM parameters p
WHERE upper_inf(p.recorded_period) AND lower(p.recorded_period) <= now();
"""

_LEVEL_RANK = {"municipal": 1, "state": 2, "territory": 3}


def _in_dates(as_of: date, start: date, end: date | None) -> bool:
    return start <= as_of and (end is None or as_of < end)


@dataclass(frozen=True)
class CurrentRows:
    """The rows current at ``loaded_at``, indexed the way the repository reads them."""

    loaded_at: datetime
    jurisdictions: tuple[JurisdictionRecord, ...]
    chapters: tuple[PolicyChapterRecord, ...]
    parameters: tuple[ParameterRecord, ...]
    _parents: dict[str, str | None] = field(init=False, repr=False)
    _chapters_by_jurisdiction: dict[str, list[PolicyChapterRecord]] = field(init=False, repr=False)
    _parameters_by_jurisdiction: dict[str, list[ParameterRecord]] = field(init=False, repr=False)
    _parameters_by_jur_and_pair: dict[tuple[str, str, str], list[ParameterRecord]] = field(
        init=False, repr=False
    )
    _parameters_by_chapter: dict[str, list[ParameterRecord]] = field(init=False, repr=False)
    _chapter_ids: frozenset[str] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        set_attr = object.__setattr__
        set_attr(self, "_parents", {j.code: j.parent_code for j in self.jurisdictions})
        by_jurisdiction: dict[str, list[PolicyChapterRecord]] = {}
        for chapter in self.chapters:
            by_jurisdiction.setdefault(chapter.jurisdiction_code, []).append(chapter)
        for rows in by_jurisdiction.values():
            rows.sort(key=lambda c: (c.program, c.slug))
        set_attr(self, "_chapters_by_jurisdiction", by_jurisdiction)
        chapter_ids = frozenset(c.chapter_id for c in self.chapters)
        set_attr(self, "_chapter_ids", chapter_ids)
        params_by_jurisdiction: dict[str, list[ParameterRecord]] = {}
        params_by_jur_and_pair: dict[tuple[str, str, str], list[ParameterRecord]] = {}
        params_by_chapter: dict[str, list[ParameterRecord]] = {}
        for param in self.parameters:
            params_by_jurisdiction.setdefault(param.jurisdiction_code, []).append(param)
            if param.chapter_id in chapter_ids:
                params_by_jur_and_pair.setdefault(
                    (param.jurisdiction_code, param.param_key, param.dimension), []
                ).append(param)
            params_by_chapter.setdefault(param.chapter_id, []).append(param)
        for rows_by_chapter in params_by_chapter.values():
            rows_by_chapter.sort(key=lambda p: (p.param_key, p.dimension))
        set_attr(self, "_parameters_by_jurisdiction", params_by_jurisdiction)
        set_attr(self, "_parameters_by_jur_and_pair", params_by_jur_and_pair)
        set_attr(self, "_parameters_by_chapter", params_by_chapter)

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        return sorted(self.jurisdictions, key=lambda j: (_LEVEL_RANK.get(j.level, 4), j.name))

    def jurisdiction_chain(self, code: str) -> list[str]:
        if code not in self._parents:
            return []
        chain: list[str] = []
        current: str | None = code
        while current is not None and current in self._parents and current not in chain:
            chain.append(current)
            current = self._parents[current]
        return chain

    def chapters_in_chain(
        self, chain: Sequence[str], as_of: date, program: str | None, slug: str | None
    ) -> list[PolicyChapterRecord]:
        hits: list[PolicyChapterRecord] = []
        for code in chain:
            for chapter in self._chapters_by_jurisdiction.get(code, []):
                if (
                    _in_dates(as_of, chapter.effective_from, chapter.effective_to)
                    and (program is None or chapter.program == program)
                    and (slug is None or chapter.slug == slug)
                ):
                    if slug is not None:
                        return [chapter]
                    hits.append(chapter)
        return hits

    def chapters_on(self, as_of: date) -> list[PolicyChapterRecord]:
        return [c for c in self.chapters if _in_dates(as_of, c.effective_from, c.effective_to)]

    def resolve(
        self, chain: Sequence[str], as_of: date, wanted: Iterable[tuple[str, str]] | None
    ) -> dict[tuple[str, str], ParameterRecord]:
        """The first figure along the chain for each key and dimension, as resolve_parameters
        reads it in SQL: its chapter is current and its dates hold ``as_of``."""
        found: dict[tuple[str, str], ParameterRecord] = {}
        if wanted is not None:
            for pair in wanted:
                if pair in found:
                    continue
                param_key, dimension = pair
                for code in chain:
                    for param in self._parameters_by_jur_and_pair.get(
                        (code, param_key, dimension), ()
                    ):
                        if _in_dates(as_of, param.effective_from, param.effective_to):
                            found[pair] = param
                            break
                    if pair in found:
                        break
            return found
        for code in chain:
            for param in self._parameters_by_jurisdiction.get(code, []):
                pair = (param.param_key, param.dimension)
                if (
                    pair not in found
                    and param.chapter_id in self._chapter_ids
                    and _in_dates(as_of, param.effective_from, param.effective_to)
                ):
                    found[pair] = param
        return found

    def chapter_parameters(self, chapter_id: str, as_of: date) -> list[ParameterRecord]:
        return [
            p
            for p in self._parameters_by_chapter.get(chapter_id, [])
            if _in_dates(as_of, p.effective_from, p.effective_to)
        ]

    def all_parameters(self) -> list[ParameterRecord]:
        return sorted(
            self.parameters,
            key=lambda p: (p.jurisdiction_code, p.param_key, p.dimension, p.effective_from),
        )

    def provenance(self, as_of: date) -> tuple[int, list[str], list[ParameterRecord]]:
        active = self.chapters_on(as_of)
        active_ids = {c.chapter_id for c in active}
        params = sorted(
            (
                p
                for p in self.parameters
                if p.chapter_id in active_ids and _in_dates(as_of, p.effective_from, p.effective_to)
            ),
            key=lambda p: (p.chapter_id, p.param_key, p.dimension),
        )
        return len(active), sorted({c.program for c in active}), params


def load_current_rows(connection: Any) -> CurrentRows:
    """Reads the current jurisdictions, chapters and figures in one transaction, so the
    three read the same moment."""
    from psycopg.rows import dict_row

    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT now() AS loaded_at")
        row = cur.fetchone()
        loaded_at = row["loaded_at"] if row else datetime.now(UTC)
        cur.execute(_JURISDICTIONS_SQL)
        jurisdictions = tuple(JurisdictionRecord(**r) for r in cur.fetchall())
        cur.execute(_CHAPTERS_SQL)
        chapters = tuple(PolicyChapterRecord(**r) for r in cur.fetchall())
        cur.execute(_PARAMETERS_SQL)
        parameters = tuple(ParameterRecord(**r) for r in cur.fetchall())
    return CurrentRows(loaded_at, jurisdictions, chapters, parameters)


class CurrentRowsCache:
    """One snapshot, checked against the fingerprint at most every ``check_seconds``."""

    def __init__(
        self, check_seconds: float = 60.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._check_seconds = check_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._rows: CurrentRows | None = None
        self._fingerprint: tuple[Any, ...] | None = None
        self._checked_at = 0.0

    def invalidate(self) -> None:
        with self._lock:
            self._rows = None
            self._fingerprint = None

    def get(self, checkout: Callable[[], Any]) -> CurrentRows:
        """The snapshot; ``checkout`` gives a context manager that yields a connection."""
        with self._lock:
            now = self._clock()
            if self._rows is not None and now - self._checked_at < self._check_seconds:
                return self._rows
            with checkout() as conn:
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(CURRENT_ROWS_FINGERPRINT_SQL)
                    fingerprint = tuple(cur.fetchone() or ())
                if self._rows is None or fingerprint != self._fingerprint:
                    self._rows = load_current_rows(conn)
                    self._fingerprint = fingerprint
            self._checked_at = now
            return self._rows


__all__ = (
    "CURRENT_ROWS_FINGERPRINT_SQL",
    "CurrentRows",
    "CurrentRowsCache",
    "load_current_rows",
)
