from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    import psycopg
    import psycopg_pool


from policy_system.persistence.current_rows_snapshot import CurrentRows, CurrentRowsCache
from policy_system.persistence.partner_records import PartnerRecordsRepositoryMixin
from policy_system.persistence.provenance_cache import (
    PROVENANCE_FINGERPRINT_SQL,
    FingerprintedCache,
)
from policy_system.persistence.published_rules_repository import PostgresPublishedRulesMixin
from policy_system.persistence.repository_document_rules import PostgresDocumentRuleQueries
from policy_system.persistence.repository_ingestion_jobs import RepositoryIngestionJobsMixin
from policy_system.persistence.repository_models import (
    _FTI_CASE_KEYS,
    _FTI_MEMBER_KEYS,
    GENESIS_AUDIT_HASH,
    AgencySubmissionRecord,
    AuditChainVerificationReport,
    AuditEventRecord,
    ChapterRevisionDraft,
    JurisdictionRecord,
    MissingParameterError,
    ParameterRecord,
    ParameterUnit,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    ResolvedParameters,
    WorkflowRole,
    candidate_quote_literals,
    compute_audit_event_digest,
    compute_sha256_hex,
    quote_contains_literal,
    segregate_fti_payload,
    verify_parameter_against_quote,
)
from policy_system.persistence.site_navigation_store import PostgresSiteNavigationMixin


@dataclass
class _RequestSnapshotCache:
    """Per-request cache for jurisdiction chains, parameters, and published rules."""

    default_recorded_ts: datetime
    explicit_recorded_ts: datetime | None = None
    pinned_rows: CurrentRows | None = None
    chains: dict[str, list[str]] = field(default_factory=dict)
    params: dict[tuple[tuple[str, ...], date, datetime], dict[tuple[str, str], ParameterRecord]] = (
        field(default_factory=dict)
    )
    published_rules: dict[tuple[tuple[str, ...], date, datetime], list[Any]] = field(
        default_factory=dict
    )


_PARAMETER_SNAPSHOT_CACHE: ContextVar[_RequestSnapshotCache | None] = ContextVar(
    "policy_system_param_snapshot_cache",
    default=None,
)


class PolicyRepository(
    PartnerRecordsRepositoryMixin,
    PostgresPublishedRulesMixin,
    RepositoryIngestionJobsMixin,
    PostgresDocumentRuleQueries,
    PostgresSiteNavigationMixin,
):
    """
    Bi-temporal PostgreSQL adapter using psycopg v3, GiST range containment,
    hash-chained audit events, and optional FTI_DATABASE_URL physical isolation (ARCH-04).
    """

    def __init__(
        self,
        conn: psycopg.Connection[Any] | psycopg_pool.ConnectionPool[Any],
        fti_conn: psycopg.Connection[Any] | psycopg_pool.ConnectionPool[Any] | None = None,
        allow_single_db_dev: bool = False,
        *,
        snapshot_check_seconds: float = 60.0,
    ) -> None:
        self._conn = conn
        self._fti_conn = fti_conn
        self._allow_single_db_dev = allow_single_db_dev
        self._lock = threading.RLock()
        self._provenance_cache: FingerprintedCache[
            tuple[int, list[str], list[ParameterRecord]]
        ] = FingerprintedCache()
        self._current_rows = CurrentRowsCache(check_seconds=snapshot_check_seconds)

    @classmethod
    def from_urls(
        cls,
        db_url: str,
        *,
        fti_url: str | None = None,
        min_size: int = 1,
        max_size: int | None = None,
        allow_single_db_dev: bool = False,
    ) -> PolicyRepository:
        import psycopg_pool

        resolved_max = max_size or max(1, int(os.environ.get("POLICY_DB_POOL_MAX_SIZE", "6")))
        eff_min = min(min_size, resolved_max)
        idle_tx_ms = max(1, int(os.environ.get("POLICY_DB_IDLE_TX_TIMEOUT_MS", "30000")))
        lock_ms = max(1, int(os.environ.get("POLICY_DB_LOCK_TIMEOUT_MS", "10000")))
        pool_opts = f"-c idle_in_transaction_session_timeout={idle_tx_ms} -c lock_timeout={lock_ms}"
        op_pool: psycopg_pool.ConnectionPool[Any] = psycopg_pool.ConnectionPool(
            conninfo=db_url,
            min_size=eff_min,
            max_size=resolved_max,
            timeout=10.0,
            max_lifetime=1800.0,
            max_idle=300.0,
            check=psycopg_pool.ConnectionPool.check_connection,
            kwargs={"autocommit": True, "application_name": "policy_system_operational", "options": pool_opts},
            open=True,
        )
        fti_pool: psycopg_pool.ConnectionPool[Any] | None = None
        if fti_url and fti_url.strip():
            fti_pool = psycopg_pool.ConnectionPool(
                conninfo=fti_url.strip(),
                min_size=eff_min,
                max_size=resolved_max,
                timeout=10.0,
                max_lifetime=1800.0,
                max_idle=300.0,
                check=psycopg_pool.ConnectionPool.check_connection,
                kwargs={"autocommit": True, "application_name": "policy_system_fti", "options": pool_opts},
                open=True,
            )
        return cls(op_pool, fti_conn=fti_pool, allow_single_db_dev=allow_single_db_dev)

    @staticmethod
    def _is_pool(source: Any) -> bool:
        return callable(getattr(source, "connection", None)) and not hasattr(source, "cursor")

    @contextmanager
    def _checkout(self, *, use_fti: bool = False) -> Iterator[psycopg.Connection[Any]]:
        target = self._fti_conn if (use_fti and self._fti_conn is not None) else self._conn
        if self._is_pool(target):
            pool_obj = cast(Any, target)
            with pool_obj.connection() as pooled_conn:
                yield cast("psycopg.Connection[Any]", pooled_conn)
        else:
            with self._lock:
                yield cast("psycopg.Connection[Any]", target)

    def is_healthy(self) -> bool:
        for src in (self._conn, self._fti_conn):
            if src is None:
                continue
            if getattr(src, "closed", False) or getattr(src, "broken", False):
                return False
        try:
            with self._checkout(use_fti=False) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
                    cur.fetchone()
            if self._fti_conn is not None:
                with self._checkout(use_fti=True) as fconn:
                    with fconn.cursor() as fcur:
                        fcur.execute("SELECT 1;")
                        fcur.fetchone()
        except Exception:
            return False
        return True

    def close(self) -> None:
        with self._lock:
            if not getattr(self._conn, "closed", False):
                self._conn.close()
            if self._fti_conn is not None and not getattr(self._fti_conn, "closed", False):
                self._fti_conn.close()

    def _current(self, as_of_recorded: datetime | None = None) -> CurrentRows | None:
        """The in-memory snapshot when it can answer a read as of ``as_of_recorded``.

        A read as of now, or of a time after the snapshot was taken, is answered from memory; a
        read of an earlier recorded time goes to the database, which keeps the history.
        """
        import psycopg.errors

        req_cache = _PARAMETER_SNAPSHOT_CACHE.get()
        pin_live = (
            as_of_recorded is None
            and req_cache is not None
            and req_cache.explicit_recorded_ts is None
        )
        if pin_live and req_cache is not None and req_cache.pinned_rows is not None:
            return req_cache.pinned_rows
        cache: CurrentRowsCache | None = getattr(self, "_current_rows", None)
        if cache is None:
            return None
        try:
            rows = cache.get(self._checkout)
        except psycopg.errors.InsufficientPrivilege:
            # A role that may read only some of the tables reads each one from the database.
            return None
        if as_of_recorded is None:
            if pin_live and req_cache is not None:
                req_cache.pinned_rows = rows
            return rows
        return rows if as_of_recorded >= rows.loaded_at else None

    def current_data_version(self) -> int:
        """Changes whenever the current chapters, figures or jurisdictions change."""
        current = self._current()
        return id(current) if current is not None else 0

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        from psycopg.rows import dict_row

        current = self._current()
        if current is not None:
            return current.list_jurisdictions()

        sql = """
        SELECT code, parent_code, name, level
        FROM jurisdictions
        ORDER BY
            CASE level
                WHEN 'municipal' THEN 1
                WHEN 'state' THEN 2
                WHEN 'territory' THEN 3
                ELSE 4
            END,
            name ASC;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql)
            return [JurisdictionRecord(**row) for row in cur.fetchall()]

    @contextmanager
    def parameter_snapshot_cache(
        self, *, recorded_ts: datetime | None = None
    ) -> Iterator[None]:
        """Reuses jurisdiction chains and active parameter snapshots for one request."""
        if _PARAMETER_SNAPSHOT_CACHE.get() is not None:
            yield
            return
        cache = _RequestSnapshotCache(
            default_recorded_ts=recorded_ts or datetime.now(UTC),
            explicit_recorded_ts=recorded_ts,
        )
        token: Token[_RequestSnapshotCache | None] = _PARAMETER_SNAPSHOT_CACHE.set(cache)
        try:
            yield
        finally:
            _PARAMETER_SNAPSHOT_CACHE.reset(token)

    def jurisdiction_chain(self, code: str) -> list[str]:
        from psycopg.rows import dict_row

        cache = _PARAMETER_SNAPSHOT_CACHE.get()
        if cache is not None and code in cache.chains:
            return list(cache.chains[code])
        current = self._current()
        if current is not None:
            return current.jurisdiction_chain(code)

        sql = """
        WITH RECURSIVE chain AS (
            SELECT code, parent_code, 0 AS depth, ARRAY[code] AS visited
            FROM jurisdictions
            WHERE code = %s
            UNION ALL
            SELECT j.code, j.parent_code, c.depth + 1, c.visited || j.code
            FROM jurisdictions j
            JOIN chain c ON j.code = c.parent_code
            WHERE NOT (j.code = ANY(c.visited))
        )
        SELECT code FROM chain ORDER BY depth ASC;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (code,))
            result = [str(r["code"]) for r in cur.fetchall()]
        if cache is not None:
            cache.chains[code] = result
        return list(result)

    def list_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[PolicyChapterRecord]:
        return self._query_chapters(as_of, jurisdiction, program, None, as_of_recorded)

    def get_chapter_by_slug(
        self,
        slug: str,
        as_of: date,
        jurisdiction: str,
        as_of_recorded: datetime | None = None,
    ) -> PolicyChapterRecord | None:
        """The first chapter with this slug along the jurisdiction chain, read as one row."""
        rows = self._query_chapters(as_of, jurisdiction, None, slug, as_of_recorded)
        return rows[0] if rows else None

    def _query_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None,
        slug: str | None,
        as_of_recorded: datetime | None,
    ) -> list[PolicyChapterRecord]:
        from psycopg.rows import dict_row

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        current = self._current(as_of_recorded)
        if current is not None:
            return current.chapters_in_chain(chain, as_of, program, slug)
        recorded_ts = as_of_recorded or datetime.now(UTC)
        sql = """
        SELECT
            c.chapter_id::text AS chapter_id,
            c.slug,
            c.program,
            c.jurisdiction_code,
            c.citation,
            c.title,
            lower(c.effective_period) AS effective_from,
            upper(c.effective_period) AS effective_to,
            c.public_summary,
            c.practitioner_guide,
            c.verbatim_authority,
            c.source_url
        FROM policy_chapters c
        WHERE c.jurisdiction_code = ANY(%s::text[])
          AND c.effective_period @> %s::date
          AND c.recorded_period @> %s::timestamptz
          AND (%s::text IS NULL OR c.program = %s::text)
          AND (%s::text IS NULL OR c.slug = %s::text)
        ORDER BY
            array_position(%s::text[], c.jurisdiction_code) ASC,
            c.program ASC,
            c.slug ASC
        LIMIT CASE WHEN %s::text IS NULL THEN NULL ELSE 1 END;
        """
        params = (chain, as_of, recorded_ts, program, program, slug, slug, chain, slug)
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return [PolicyChapterRecord(**row) for row in cur.fetchall()]

    def list_chapter_addresses(self, as_of: date) -> list[tuple[str, str]]:
        """Each active chapter's own jurisdiction and slug, without its text, for the sitemap."""
        current = self._current()
        if current is not None:
            return sorted((c.jurisdiction_code, c.slug) for c in current.chapters_on(as_of))
        sql = """
        SELECT jurisdiction_code, slug
        FROM policy_chapters
        WHERE effective_period @> %s::date
          AND recorded_period @> %s::timestamptz
        ORDER BY jurisdiction_code ASC, slug ASC;
        """
        with self._checkout() as conn, conn.cursor() as cur:
            cur.execute(sql, (as_of, datetime.now(UTC)))
            return [(str(code), str(slug)) for code, slug in cur.fetchall()]

    def count_chapters_by_jurisdiction(
        self,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> dict[str, int]:
        from psycopg.rows import dict_row

        current = self._current(as_of_recorded)
        if current is not None:
            counts: dict[str, int] = {}
            for chapter in current.chapters_on(as_of):
                counts[chapter.jurisdiction_code] = counts.get(chapter.jurisdiction_code, 0) + 1
            return counts
        recorded_ts = as_of_recorded or datetime.now(UTC)
        sql = """
        SELECT
            jurisdiction_code,
            COUNT(*)::int AS chapter_count
        FROM policy_chapters
        WHERE effective_period @> %s::date
          AND recorded_period @> %s::timestamptz
        GROUP BY jurisdiction_code;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (as_of, recorded_ts))
            return {
                str(row["jurisdiction_code"]): int(row["chapter_count"])
                for row in cur.fetchall()
            }

    def active_provenance_snapshot(
        self,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> tuple[int, list[str], list[ParameterRecord]]:
        from psycopg.rows import dict_row

        if as_of_recorded is None:
            current = self._current()
            if current is not None:
                return current.provenance(as_of)
        recorded_ts = as_of_recorded or datetime.now(UTC)
        chapter_sql = """
        SELECT
            COUNT(*)::int AS chapter_count,
            COALESCE(
                array_agg(DISTINCT program ORDER BY program),
                ARRAY[]::text[]
            ) AS programs
        FROM policy_chapters
        WHERE effective_period @> %s::date
          AND recorded_period @> %s::timestamptz;
        """
        param_sql = """
        SELECT
            p.param_id::text AS param_id,
            p.chapter_id::text AS chapter_id,
            p.jurisdiction_code,
            p.param_key,
            p.dimension,
            p.value_int,
            p.unit,
            lower(p.effective_period) AS effective_from,
            upper(p.effective_period) AS effective_to,
            p.citation,
            p.source_quote,
            p.source_url,
            p.checked_date,
            p.quote_sha256
        FROM parameters p
        JOIN policy_chapters c ON c.chapter_id = p.chapter_id
        WHERE c.effective_period @> %s::date
          AND c.recorded_period @> %s::timestamptz
          AND p.effective_period @> %s::date
          AND p.recorded_period @> %s::timestamptz
        ORDER BY p.chapter_id ASC, p.param_key ASC, p.dimension ASC;
        """
        # A snapshot of "now" is reused until the rows change. A snapshot as of a past recorded
        # time is read fresh, since it is rare and a cache would not know when it is stale.
        cacheable = as_of_recorded is None
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            fingerprint: tuple[Any, ...] | None = None
            if cacheable:
                cur.execute(PROVENANCE_FINGERPRINT_SQL)
                fingerprint_row = cur.fetchone()
                fingerprint = tuple(fingerprint_row.values()) if fingerprint_row else None
                cached = (
                    self._provenance_cache.get(as_of, fingerprint)
                    if fingerprint is not None
                    else None
                )
                if cached is not None:
                    return cached[0], list(cached[1]), list(cached[2])
            cur.execute(chapter_sql, (as_of, recorded_ts))
            summary_row = cur.fetchone()
            chapter_count = int(summary_row["chapter_count"]) if summary_row else 0
            programs = [str(p) for p in (summary_row["programs"] or [])] if summary_row else []
            cur.execute(param_sql, (as_of, recorded_ts, as_of, recorded_ts))
            params = [ParameterRecord(**row) for row in cur.fetchall()]
        if cacheable and fingerprint is not None:
            self._provenance_cache.put(as_of, fingerprint, (chapter_count, programs, params))
            return chapter_count, list(programs), list(params)
        return chapter_count, programs, params

    def search_manual(
        self,
        query: str,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
        limit: int = 5,
    ) -> list[PolicyChapterRecord]:
        from psycopg.rows import dict_row

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        recorded_ts = as_of_recorded or datetime.now(UTC)
        sql = """
        SELECT
            c.chapter_id::text AS chapter_id,
            c.slug,
            c.program,
            c.jurisdiction_code,
            c.citation,
            c.title,
            lower(c.effective_period) AS effective_from,
            upper(c.effective_period) AS effective_to,
            c.public_summary,
            c.practitioner_guide,
            c.verbatim_authority,
            c.source_url,
            ts_rank_cd(c.fts_doc, websearch_to_tsquery('english', %s)) AS rank_score
        FROM policy_chapters c
        WHERE c.jurisdiction_code = ANY(%s::text[])
          AND c.effective_period @> %s::date
          AND c.recorded_period @> %s::timestamptz
          AND (%s::text IS NULL OR c.program = %s::text)
          AND (
              c.fts_doc @@ websearch_to_tsquery('english', %s)
              OR lower(c.citation) LIKE '%%' || lower(%s) || '%%'
              OR lower(c.program) LIKE '%%' || lower(%s) || '%%'
          )
        ORDER BY
            rank_score DESC,
            array_position(%s::text[], c.jurisdiction_code) ASC
        LIMIT %s;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                sql,
                (
                    query,
                    chain,
                    as_of,
                    recorded_ts,
                    program,
                    program,
                    query,
                    query,
                    query,
                    chain,
                    limit,
                ),
            )
            rows = cur.fetchall()
            cleaned = [{k: v for k, v in r.items() if k != "rank_score"} for r in rows]
            return [PolicyChapterRecord(**r) for r in cleaned]

    def resolve_parameters(
        self,
        jurisdiction: str,
        as_of: date,
        keys_and_dimensions: list[tuple[str, str]],
        as_of_recorded: datetime | None = None,
    ) -> ResolvedParameters:
        from psycopg.rows import dict_row

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain or not keys_and_dimensions:
            return ResolvedParameters(jurisdiction=jurisdiction, as_of=as_of)
        cache = _PARAMETER_SNAPSHOT_CACHE.get()
        current = self._current(
            as_of_recorded or (cache.explicit_recorded_ts if cache is not None else None)
        )
        if current is not None:
            return ResolvedParameters(
                current.resolve(chain, as_of, keys_and_dimensions),
                jurisdiction=jurisdiction,
                as_of=as_of,
            )
        if cache is not None:
            recorded_ts = as_of_recorded or cache.default_recorded_ts
            cache_key = (tuple(chain), as_of, recorded_ts)
            full_map = cache.params.get(cache_key)
            if full_map is None:
                all_sql = """
                SELECT DISTINCT ON (p.param_key, p.dimension)
                    p.param_id::text AS param_id,
                    p.chapter_id::text AS chapter_id,
                    p.jurisdiction_code,
                    p.param_key,
                    p.dimension,
                    p.value_int,
                    p.unit,
                    lower(p.effective_period) AS effective_from,
                    upper(p.effective_period) AS effective_to,
                    p.citation,
                    p.source_quote,
                    p.source_url,
                    p.checked_date,
                    p.quote_sha256
                FROM parameters p
                JOIN policy_chapters c ON c.chapter_id = p.chapter_id
                WHERE p.jurisdiction_code = ANY(%s::text[])
                  AND p.effective_period @> %s::date
                  AND p.recorded_period @> %s::timestamptz
                  AND c.recorded_period @> %s::timestamptz
                ORDER BY
                    p.param_key ASC,
                    p.dimension ASC,
                    array_position(%s::text[], p.jurisdiction_code) ASC;
                """
                with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(all_sql, (chain, as_of, recorded_ts, recorded_ts, chain))
                    full_map = {
                        (r.param_key, r.dimension): r
                        for r in (ParameterRecord(**row) for row in cur.fetchall())
                    }
                cache.params[cache_key] = full_map
            wanted = set(keys_and_dimensions)
            return ResolvedParameters(
                {k: full_map[k] for k in wanted if k in full_map}, jurisdiction=jurisdiction, as_of=as_of
            )

        recorded_ts = as_of_recorded or datetime.now(UTC)
        wanted_keys = sorted({k for k, _ in keys_and_dimensions})
        wanted_dims = sorted({d for _, d in keys_and_dimensions})
        sql = """
        SELECT DISTINCT ON (p.param_key, p.dimension)
            p.param_id::text AS param_id,
            p.chapter_id::text AS chapter_id,
            p.jurisdiction_code,
            p.param_key,
            p.dimension,
            p.value_int,
            p.unit,
            lower(p.effective_period) AS effective_from,
            upper(p.effective_period) AS effective_to,
            p.citation,
            p.source_quote,
            p.source_url,
            p.checked_date,
            p.quote_sha256
        FROM parameters p
        JOIN policy_chapters c ON c.chapter_id = p.chapter_id
        WHERE p.jurisdiction_code = ANY(%s::text[])
          AND p.param_key = ANY(%s::text[])
          AND p.dimension = ANY(%s::text[])
          AND p.effective_period @> %s::date
          AND p.recorded_period @> %s::timestamptz
          AND c.recorded_period @> %s::timestamptz
        ORDER BY p.param_key ASC, p.dimension ASC, array_position(%s::text[], p.jurisdiction_code) ASC;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (chain, wanted_keys, wanted_dims, as_of, recorded_ts, recorded_ts, chain))
            rows = [ParameterRecord(**row) for row in cur.fetchall()]
        wanted = set(keys_and_dimensions)
        return ResolvedParameters(
            {(r.param_key, r.dimension): r for r in rows if (r.param_key, r.dimension) in wanted},
            jurisdiction=jurisdiction,
            as_of=as_of,
        )

    def list_chapter_parameters(
        self,
        chapter_id: str,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        from psycopg.rows import dict_row

        current = self._current(as_of_recorded)
        if current is not None:
            return current.chapter_parameters(chapter_id, as_of)
        recorded_ts = as_of_recorded or datetime.now(UTC)
        sql = """
        SELECT
            p.param_id::text AS param_id,
            p.chapter_id::text AS chapter_id,
            p.jurisdiction_code,
            p.param_key,
            p.dimension,
            p.value_int,
            p.unit,
            lower(p.effective_period) AS effective_from,
            upper(p.effective_period) AS effective_to,
            p.citation,
            p.source_quote,
            p.source_url,
            p.checked_date,
            p.quote_sha256
        FROM parameters p
        WHERE p.chapter_id = %s::uuid
          AND p.effective_period @> %s::date
          AND p.recorded_period @> %s::timestamptz
        ORDER BY p.param_key ASC, p.dimension ASC;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (chapter_id, as_of, recorded_ts))
            return [ParameterRecord(**row) for row in cur.fetchall()]

    def list_all_parameter_records(
        self,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        from psycopg.rows import dict_row

        if as_of_recorded is None:
            current = self._current()
            if current is not None:
                return current.all_parameters()
        recorded_ts = as_of_recorded or datetime.now(UTC)
        sql = """
        SELECT
            p.param_id::text AS param_id,
            p.chapter_id::text AS chapter_id,
            p.jurisdiction_code,
            p.param_key,
            p.dimension,
            p.value_int,
            p.unit,
            lower(p.effective_period) AS effective_from,
            upper(p.effective_period) AS effective_to,
            p.citation,
            p.source_quote,
            p.source_url,
            p.checked_date,
            p.quote_sha256
        FROM parameters p
        WHERE p.recorded_period @> %s::timestamptz
        ORDER BY p.jurisdiction_code ASC, p.param_key ASC, p.dimension ASC, lower(p.effective_period) ASC;
        """
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (recorded_ts,))
            return [ParameterRecord(**row) for row in cur.fetchall()]

    def publish_chapter_revision(
        self,
        draft: ChapterRevisionDraft,
    ) -> PolicyChapterRecord:
        from psycopg.rows import dict_row

        now_utc = datetime.now(UTC)
        new_id = str(uuid.uuid4())
        eff_upper = draft.effective_to.isoformat() if draft.effective_to else ""
        eff_range = f"[{draft.effective_from.isoformat()},{eff_upper})"

        close_sql = """
        UPDATE policy_chapters
        SET recorded_period = tstzrange(lower(recorded_period), %s::timestamptz, '[)')
        WHERE slug = %s
          AND jurisdiction_code = %s
          AND lower(effective_period) < COALESCE(%s::date, 'infinity'::date)
          AND COALESCE(upper(effective_period), 'infinity'::date) > %s::date
          AND upper_inf(recorded_period)
        RETURNING chapter_id::text AS old_chapter_id;
        """
        insert_sql = """
        INSERT INTO policy_chapters (
            chapter_id, slug, program, jurisdiction_code, citation, title,
            effective_period, recorded_period, public_summary, practitioner_guide,
            verbatim_authority, source_url
        ) VALUES (
            %s::uuid, %s, %s, %s, %s, %s,
            %s::daterange, tstzrange(%s::timestamptz, NULL, '[)'), %s, %s, %s, %s
        )
        RETURNING
            chapter_id::text AS chapter_id,
            slug, program, jurisdiction_code, citation, title,
            lower(effective_period) AS effective_from,
            upper(effective_period) AS effective_to,
            public_summary, practitioner_guide, verbatim_authority, source_url;
        """
        clone_params_sql = """
        WITH closed_params AS (
            UPDATE parameters
            SET recorded_period = tstzrange(lower(recorded_period), %s::timestamptz, '[)')
            WHERE chapter_id = %s::uuid
              AND upper_inf(recorded_period)
            RETURNING
                jurisdiction_code, param_key, dimension, value_int, unit,
                citation, source_quote, source_url, checked_date, quote_sha256
        )
        INSERT INTO parameters (
            chapter_id, jurisdiction_code, param_key, dimension, value_int, unit,
            citation, source_quote, source_url, checked_date, quote_sha256,
            effective_period, recorded_period
        )
        SELECT
            %s::uuid, jurisdiction_code, param_key, dimension, value_int, unit,
            citation, source_quote, source_url, checked_date, quote_sha256,
            %s::daterange, tstzrange(%s::timestamptz, NULL, '[)')
        FROM closed_params;
        """
        with self._checkout() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                close_sql,
                (
                    now_utc,
                    draft.slug,
                    draft.jurisdiction_code,
                    draft.effective_to,
                    draft.effective_from,
                ),
            )
            closed = cur.fetchall()
            cur.execute(
                insert_sql,
                (
                    new_id,
                    draft.slug,
                    draft.program,
                    draft.jurisdiction_code,
                    draft.citation,
                    draft.title,
                    eff_range,
                    now_utc,
                    draft.public_summary,
                    draft.practitioner_guide,
                    draft.verbatim_authority,
                    draft.source_url,
                ),
            )
            created_row = cur.fetchone()
            for row in closed:
                cur.execute(
                    clone_params_sql,
                    (now_utc, row["old_chapter_id"], new_id, eff_range, now_utc),
                )
            assert created_row is not None
            created = PolicyChapterRecord(**created_row)
        # The snapshot of current rows no longer holds this chapter's newest text.
        cache: CurrentRowsCache | None = getattr(self, "_current_rows", None)
        if cache is not None:
            cache.invalidate()
        return created

    def record_audit_event(
        self,
        workflow_role: WorkflowRole,
        jurisdiction: str,
        as_of_date: date,
        as_of_recorded: datetime,
        input_payload: dict[str, Any],
        decision_output: dict[str, Any],
        citations_used: list[str],
    ) -> str:
        from psycopg.rows import dict_row

        from policy_system.settings import audit_logging_enabled_from_env

        if not audit_logging_enabled_from_env():
            return ""

        op_payload, fti_payload, has_fti = segregate_fti_payload(input_payload)
        if has_fti and self._fti_conn is None and not self._allow_single_db_dev:
            raise RuntimeError(
                "FTI_DATABASE_URL is required to persist Federal Tax Information audit payloads "
                "(ARCH-04), or pass --single-db-dev explicitly for non-production single-DB runs."
            )

        agency_val = str(
            input_payload.get("agency_id")
            or input_payload.get("partner_agency_id")
            or "pa_dhs"
        )
        sql = """
        INSERT INTO audit_events (
            agency_id,
            workflow_role,
            jurisdiction_code,
            as_of_date,
            as_of_recorded,
            contains_fti,
            operational_payload,
            fti_payload,
            decision_output,
            citations_used
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::text[])
        RETURNING event_id::text AS event_id;
        """
        use_fti = bool(has_fti and self._fti_conn is not None)
        with self._checkout(use_fti=use_fti) as conn, conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_val,
                    owner_sub="audit_writer",
                    role_code="platform_admin",
                    aal_level="AAL3",
                    irc_authority="6103_l_7,6103_l_21,7216_vita",
                )
                cur.execute(
                    sql,
                    (
                        agency_val,
                        workflow_role,
                        jurisdiction,
                        as_of_date,
                        as_of_recorded,
                        has_fti,
                        json.dumps(op_payload, sort_keys=True, default=str),
                        None
                        if fti_payload is None
                        else json.dumps(fti_payload, sort_keys=True, default=str),
                        json.dumps(decision_output, sort_keys=True, default=str),
                        citations_used,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                return str(row["event_id"])

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        from psycopg.rows import dict_row

        sql = """
        SELECT
            sequence_id,
            prev_event_sha256,
            event_sha256,
            contains_fti,
            encode(
                digest(
                    sequence_id::text || '|' ||
                    prev_event_sha256 || '|' ||
                    workflow_role || '|' ||
                    jurisdiction_code || '|' ||
                    as_of_date::text || '|' ||
                    contains_fti::text || '|' ||
                    operational_payload::text || '|' ||
                    coalesce(fti_payload::text, '') || '|' ||
                    decision_output::text,
                    'sha256'
                ),
                'hex'
            ) AS expected_sha256
        FROM audit_events
        ORDER BY sequence_id ASC;
        """
        checked = 0
        fti_count = 0
        fti_flags = [False] + ([True] if self._fti_conn is not None else [])
        for use_fti_flag in fti_flags:
            prev_expected = GENESIS_AUDIT_HASH
            with self._checkout(use_fti=use_fti_flag) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="pa_dhs",
                    owner_sub="audit_verifier",
                    role_code="platform_admin",
                    aal_level="AAL3",
                    irc_authority="6103_l_7,6103_l_21,7216_vita",
                )
                cur.execute(sql)
                for row in cur.fetchall():
                    checked += 1
                    if row["contains_fti"]:
                        fti_count += 1
                    seq_id = int(row["sequence_id"])
                    if row["prev_event_sha256"] != prev_expected or (
                        row["event_sha256"] != row["expected_sha256"]
                    ):
                        return AuditChainVerificationReport(
                            valid=False,
                            checked_events=checked,
                            fti_events_count=fti_count,
                            first_broken_sequence_id=seq_id,
                            detail=f"Hash chain broken at sequence_id={seq_id}.",
                        )
                    prev_expected = str(row["event_sha256"])

        return AuditChainVerificationReport(
            valid=True,
            checked_events=checked,
            fti_events_count=fti_count,
            detail=f"Verified {checked} hash-chained audit events ({fti_count} FTI-segregated).",
        )



__all__ = [
    "AgencySubmissionRecord",
    "AuditChainVerificationReport",
    "AuditEventRecord",
    "ChapterRevisionDraft",
    "GENESIS_AUDIT_HASH",
    "JurisdictionRecord",
    "ParameterRecord",
    "ParameterUnit",
    "PolicyChapterRecord",
    "PolicyRepository",
    "PolicyRepositoryProtocol",
    "WorkflowRole",
    "_FTI_CASE_KEYS",
    "_FTI_MEMBER_KEYS",
    "candidate_quote_literals",
    "compute_audit_event_digest",
    "compute_sha256_hex",
    "quote_contains_literal",
    "segregate_fti_payload",
    "verify_parameter_against_quote",
    "MissingParameterError",
    "ResolvedParameters",
]
