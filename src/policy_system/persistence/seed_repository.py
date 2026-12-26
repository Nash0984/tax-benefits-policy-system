from __future__ import annotations

import json
import re
import threading
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

from policy_system.persistence.chapter_text_from_figures import apply_to_seed_chapters
from policy_system.persistence.partner_records import PartnerRecordsSeedMixin
from policy_system.persistence.published_rules_repository import SeedPublishedRulesMixin
from policy_system.persistence.repository import (
    AgencySubmissionRecord,
    ChapterRevisionDraft,
    JurisdictionRecord,
    ParameterRecord,
    ParameterUnit,
    PolicyChapterRecord,
    ResolvedParameters,
    WorkflowRole,
    compute_sha256_hex,
)
from policy_system.persistence.repository_chapter_lookup import ChapterLookupMixin
from policy_system.persistence.repository_document_rules import SeedDocumentRuleData
from policy_system.persistence.rules_jawn_figures import (
    apply_to_seed_rows,
    load_pinned_figures,
    pinned_commit_time,
)
from policy_system.persistence.seed_chapter_corrections import ChapterCorrectionsSeedMixin
from policy_system.persistence.seed_figure_corrections import SeedFigureCorrectionsMixin
from policy_system.persistence.seed_ingestion_jobs import SeedIngestionJobsMixin
from policy_system.persistence.site_navigation_store import SeedSiteNavigationMixin


def _split_sql_statements(sql_text: str) -> list[str]:
    """Splits SQL text on top-level semicolons outside single-quoted strings and '--' comments."""
    stmts: list[str] = []
    buf: list[str] = []
    in_string = False
    i = 0
    n = len(sql_text)
    while i < n:
        ch = sql_text[i]
        if in_string:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and sql_text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_string = False
            i += 1
            continue

        if ch == "-" and i + 1 < n and sql_text[i + 1] == "-":
            while i < n and sql_text[i] != "\n":
                i += 1
            continue

        if ch == "'":
            in_string = True
            buf.append(ch)
        elif ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1

    trailing = "".join(buf).strip()
    if trailing:
        stmts.append(trailing)
    return stmts


def _split_sql_tuples(values_body: str) -> list[list[str]]:
    """
    Parses a SQL VALUES (...), (...) body into lists of raw literal tokens,
    handling escaped single quotes ('') and commas/parentheses/semicolons inside string literals.
    """
    rows: list[list[str]] = []
    in_string = False
    depth = 0
    buf: list[str] = []
    current_row: list[str] = []
    i = 0
    n = len(values_body)

    while i < n:
        ch = values_body[i]
        if in_string:
            if ch == "'":
                if i + 1 < n and values_body[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_string = False
                buf.append(ch)
                i += 1
                continue
            buf.append(ch)
            i += 1
            continue

        if ch == "-" and i + 1 < n and values_body[i + 1] == "-":
            while i < n and values_body[i] != "\n":
                i += 1
            continue

        if ch == "'":
            in_string = True
            buf.append(ch)
        elif ch == "(":
            if depth == 0:
                current_row = []
                buf = []
            else:
                buf.append(ch)
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                token = "".join(buf).strip()
                if token:
                    current_row.append(token)
                rows.append(current_row)
                buf = []
            else:
                buf.append(ch)
        elif ch == "," and depth == 1:
            current_row.append("".join(buf).strip())
            buf = []
        elif depth >= 1:
            buf.append(ch)
        i += 1

    return rows


_SQL_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _unquote_sql_str(token: str) -> str:
    """A SQL string token without its quotes; an E'...' token also has its \\uXXXX escapes decoded."""
    stripped = token.strip()
    if stripped[:2] in ("E'", "e'") and stripped.endswith("'") and len(stripped) >= 3:
        return _SQL_UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), stripped[2:-1])
    if stripped.startswith("'") and stripped.endswith("'") and len(stripped) >= 2:
        return stripped[1:-1]
    return stripped


def _parse_daterange(token: str) -> tuple[date, date | None]:
    raw = _unquote_sql_str(token).strip()
    if not (raw.startswith("[") and raw.endswith(")")):
        raise ValueError(f"Expected half-open daterange '[start, end)', got: {raw!r}")
    left_s, right_s = [part.strip() for part in raw[1:-1].split(",", 1)]
    eff_from = date.fromisoformat(left_s)
    eff_to = date.fromisoformat(right_s) if right_s else None
    return eff_from, eff_to


_SEED_SNAPSHOT_LOCK = threading.Lock()
_SEED_SNAPSHOT_CACHE: dict[bool, tuple[Any, ...]] = {}


class SeedSqlMemoryRepository(
    ChapterLookupMixin,
    PartnerRecordsSeedMixin,
    ChapterCorrectionsSeedMixin,
    SeedFigureCorrectionsMixin,
    SeedDocumentRuleData,
    SeedIngestionJobsMixin,
    SeedPublishedRulesMixin,
    SeedSiteNavigationMixin,
):
    """
    Explicit SQL-seed repository for automated test suites and explicit `--seed-sql-dev` runs.
    Validates SHA-256 quote integrity on load and never acts as an implicit DATABASE_URL fallback.
    """

    def __init__(self, sql_path: Path | None = None, *, apply_rules_jawn: bool = True) -> None:
        from policy_system.settings import REPO_ROOT_DIR

        self.jurisdictions: dict[str, str | None] = {}
        self.jurisdiction_records: list[JurisdictionRecord] = []
        self.chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]] = []
        self.parameters: list[
            tuple[ParameterRecord, date, date | None, datetime, datetime | None]
        ] = []
        self.deprecated_params: dict[tuple[str, str, str], date] = {}
        self.pending_publications: list[dict[str, str]] = []
        self.staged_parameters: list[tuple[str, ParameterRecord]] = []
        self.audit_log: list[dict[str, Any]] = []
        self.intake_sessions: dict[str, dict[str, Any]] = {}
        self.document_submissions: dict[str, dict[str, Any]] = {}
        self.fti_extractions: dict[str, dict[str, Any]] = {}
        self.qc_reviews: dict[str, dict[str, Any]] = {}
        self.agency_submissions: dict[str, dict[str, Any]] = {}
        self.ingestion_jobs: dict[str, dict[str, Any]] = {}
        self._ingestion_jobs_lock = threading.RLock()

        if sql_path is None:
            with _SEED_SNAPSHOT_LOCK:
                cached = _SEED_SNAPSHOT_CACHE.get(apply_rules_jawn)
                if cached is None:
                    self._init_from_sql(
                        REPO_ROOT_DIR / "migrations" / "002_seed_programs.sql",
                        apply_corrections=True,
                        apply_rules_jawn=apply_rules_jawn,
                    )
                    cached = (
                        dict(self.jurisdictions),
                        list(self.jurisdiction_records),
                        list(self.chapters),
                        list(self.parameters),
                        dict(self.deprecated_params),
                        list(self.pending_publications),
                        list(self.staged_parameters),
                    )
                    _SEED_SNAPSHOT_CACHE[apply_rules_jawn] = cached
                else:
                    jurs, jur_recs, chapters, params, dep_params, pending_pubs, staged_params = cached
                    self.jurisdictions = dict(jurs)
                    self.jurisdiction_records = list(jur_recs)
                    self.chapters = list(chapters)
                    self.parameters = list(params)
                    self.deprecated_params = dict(dep_params)
                    self.pending_publications = [dict(p) for p in pending_pubs]
                    self.staged_parameters = list(staged_params)
        else:
            self._init_from_sql(
                sql_path,
                apply_corrections=False,
                apply_rules_jawn=apply_rules_jawn,
            )

    def _init_from_sql(
        self,
        target_path: Path,
        *,
        apply_corrections: bool,
        apply_rules_jawn: bool,
    ) -> None:
        from policy_system.settings import REPO_ROOT_DIR

        self.jurisdictions = {}
        self.jurisdiction_records = []
        self.chapters = []
        self.parameters = []
        self.deprecated_params = {}
        self.pending_publications = []
        self.staged_parameters = []
        self._load_seed_sql(target_path.read_text(encoding="utf-8"))
        if apply_corrections:
            self._apply_engine_figure_corrections()
            self._apply_chapter_text_corrections(REPO_ROOT_DIR / "migrations")
            if apply_rules_jawn:
                # The same figures db-sync loads into PostgreSQL from the pinned rules jawn records.
                self.parameters = apply_to_seed_rows(
                    self.parameters, load_pinned_figures(), pinned_commit_time()
                )
            self.chapters = apply_to_seed_chapters(
                self.chapters, [row for row, _, _, _, end in self.parameters if end is None]
            )

    def _load_seed_sql(self, sql_text: str, start_idx: int = 0) -> None:
        recorded_start = datetime(2026, 1, 1, tzinfo=UTC)
        header_re = re.compile(
            r"^\s*INSERT\s+INTO\s+([a-z_]+)(?:\s*\([^)]*\))?\s+VALUES\s+(.*)$",
            re.IGNORECASE | re.DOTALL,
        )
        param_idx = start_idx
        if "deprecated_after = '2026-01-01'" in sql_text:
            self.deprecated_params[('pa', 'state_eitc_cap_cents', 'default')] = date(2026, 1, 1)
        delete_re = re.compile(
            r"^\s*DELETE\s+FROM\s+parameters\s+WHERE\s+"
            r"param_key\s*=\s*'([^']+)'\s+AND\s+dimension\s*=\s*'([^']+)'\s+AND\s+"
            r"jurisdiction_code\s+IN\s*\(([^)]+)\)\s*$",
            re.IGNORECASE | re.DOTALL,
        )
        for stmt in _split_sql_statements(sql_text):
            del_match = delete_re.match(stmt)
            if del_match is not None:
                d_key = del_match.group(1)
                d_dim = del_match.group(2)
                d_jurs = {_unquote_sql_str(tok) for tok in del_match.group(3).split(",")}
                self.parameters = [
                    item
                    for item in self.parameters
                    if not (
                        item[0].param_key == d_key
                        and item[0].dimension == d_dim
                        and item[0].jurisdiction_code in d_jurs
                    )
                ]
                continue
            match = header_re.match(stmt)
            if match is None:
                continue
            table = match.group(1).lower()
            tuples = _split_sql_tuples(match.group(2))
            if table == "jurisdictions":
                for row in tuples:
                    code = _unquote_sql_str(row[0])
                    parent = None if row[1].upper() == "NULL" else _unquote_sql_str(row[1])
                    self.jurisdictions[code] = parent
                    self.jurisdiction_records.append(
                        JurisdictionRecord(
                            code=code,
                            parent_code=parent,
                            name=_unquote_sql_str(row[2]),
                            level=_unquote_sql_str(row[3]),
                        )
                    )
            elif table == "policy_chapters":
                for row in tuples:
                    eff_from, eff_to = _parse_daterange(row[6])
                    ch = PolicyChapterRecord(
                        chapter_id=_unquote_sql_str(row[0]),
                        slug=_unquote_sql_str(row[1]),
                        program=_unquote_sql_str(row[2]),
                        jurisdiction_code=_unquote_sql_str(row[3]),
                        citation=_unquote_sql_str(row[4]),
                        title=_unquote_sql_str(row[5]),
                        effective_from=eff_from,
                        effective_to=eff_to,
                        public_summary=_unquote_sql_str(row[7]),
                        practitioner_guide=_unquote_sql_str(row[8]),
                        verbatim_authority=_unquote_sql_str(row[9]),
                        source_url=_unquote_sql_str(row[10]),
                    )
                    self.chapters.append((ch, recorded_start, None))
            elif table == "pending_agency_publications":
                for row in tuples:
                    self.pending_publications.append({
                        "publication_id": _unquote_sql_str(row[0]),
                        "jurisdiction_code": _unquote_sql_str(row[1]),
                        "param_key": _unquote_sql_str(row[2]),
                        "dimension": _unquote_sql_str(row[3]),
                        "pending_from": _unquote_sql_str(row[4]),
                        "expected_release_window": _unquote_sql_str(row[5]),
                        "governing_citation": _unquote_sql_str(row[6]),
                        "agency_source_url": _unquote_sql_str(row[7]),
                    })
            elif table == "parameters":
                for row in tuples:
                    chapter_id = _unquote_sql_str(row[0])
                    jur_code = _unquote_sql_str(row[1])
                    param_key = _unquote_sql_str(row[2])
                    dimension = _unquote_sql_str(row[3])
                    value_int = int(row[4])
                    unit = cast(ParameterUnit, _unquote_sql_str(row[5]))
                    citation = _unquote_sql_str(row[6])
                    source_quote = _unquote_sql_str(row[7])
                    source_url = _unquote_sql_str(row[8])
                    checked_dt = date.fromisoformat(_unquote_sql_str(row[9]))
                    quote_sha256 = _unquote_sql_str(row[10])
                    eff_from, eff_to = _parse_daterange(row[11])

                    actual_sha = compute_sha256_hex(source_quote)
                    if quote_sha256 != actual_sha:
                        raise ValueError(
                            f"Seed SQL quote_sha256 mismatch on ({jur_code}, {param_key}, "
                            f"{dimension}): expected {actual_sha}, got {quote_sha256}"
                        )

                    param_rec = ParameterRecord(
                        param_id=f"param-{param_idx}",
                        chapter_id=chapter_id,
                        jurisdiction_code=jur_code,
                        param_key=param_key,
                        dimension=dimension,
                        value_int=value_int,
                        unit=unit,
                        effective_from=eff_from,
                        effective_to=eff_to,
                        citation=citation,
                        source_quote=source_quote,
                        source_url=source_url,
                        checked_date=checked_dt,
                        quote_sha256=quote_sha256,
                    )
                    param_idx += 1
                    self.parameters.append((param_rec, eff_from, eff_to, recorded_start, None))

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        rank = {"municipal": 1, "state": 2, "territory": 3, "federal": 4}
        return sorted(self.jurisdiction_records, key=lambda j: (rank.get(j.level, 5), j.name))

    def jurisdiction_chain(self, code: str) -> list[str]:
        if code not in self.jurisdictions:
            return []
        chain: list[str] = []
        curr: str | None = code
        while curr is not None:
            chain.append(curr)
            curr = self.jurisdictions.get(curr)
        return chain

    @staticmethod
    def _in_dates(as_of: date, start: date, end: date | None) -> bool:
        return start <= as_of and (end is None or as_of < end)

    @staticmethod
    def _in_recorded(ts: datetime, start: datetime, end: datetime | None) -> bool:
        return start <= ts and (end is None or ts < end)

    @staticmethod
    def _periods_overlap(
        a_start: date,
        a_end: date | None,
        b_start: date,
        b_end: date | None,
    ) -> bool:
        a_before_b = a_end is not None and a_end <= b_start
        b_before_a = b_end is not None and b_end <= a_start
        return not (a_before_b or b_before_a)

    def list_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[PolicyChapterRecord]:
        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        rec_ts = as_of_recorded or datetime.now(UTC)
        hits = [
            ch
            for ch, r_start, r_end in self.chapters
            if ch.jurisdiction_code in chain
            and self._in_dates(as_of, ch.effective_from, ch.effective_to)
            and self._in_recorded(rec_ts, r_start, r_end)
            and (program is None or ch.program == program)
        ]
        hits.sort(key=lambda c: (chain.index(c.jurisdiction_code), c.program, c.slug))
        return hits

    def list_chapter_addresses(self, as_of: date) -> list[tuple[str, str]]:
        rec_ts = datetime.now(UTC)
        return sorted(
            (ch.jurisdiction_code, ch.slug)
            for ch, r_start, r_end in self.chapters
            if self._in_dates(as_of, ch.effective_from, ch.effective_to)
            and self._in_recorded(rec_ts, r_start, r_end)
        )

    def count_chapters_by_jurisdiction(
        self,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> dict[str, int]:
        rec_ts = as_of_recorded or datetime.now(UTC)
        counts: dict[str, int] = {}
        for ch, r_start, r_end in self.chapters:
            if self._in_dates(as_of, ch.effective_from, ch.effective_to) and self._in_recorded(
                rec_ts, r_start, r_end
            ):
                counts[ch.jurisdiction_code] = counts.get(ch.jurisdiction_code, 0) + 1
        return counts

    def active_provenance_snapshot(
        self,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> tuple[int, list[str], list[ParameterRecord]]:
        rec_ts = as_of_recorded or datetime.now(UTC)
        active_chapter_ids: set[str] = set()
        programs: set[str] = set()
        for ch, r_start, r_end in self.chapters:
            if self._in_dates(as_of, ch.effective_from, ch.effective_to) and self._in_recorded(
                rec_ts, r_start, r_end
            ):
                active_chapter_ids.add(ch.chapter_id)
                programs.add(ch.program)
        params = [
            p_rec
            for p_rec, e_start, e_end, r_start, r_end in self.parameters
            if p_rec.chapter_id in active_chapter_ids
            and self._in_dates(as_of, e_start, e_end)
            and self._in_recorded(rec_ts, r_start, r_end)
        ]
        return len(active_chapter_ids), sorted(programs), params

    def search_manual(
        self,
        query: str,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
        limit: int = 5,
    ) -> list[PolicyChapterRecord]:
        stop_words = {
            "the",
            "and",
            "for",
            "with",
            "can",
            "how",
            "what",
            "are",
            "does",
            "from",
            "into",
            "our",
            "your",
            "this",
            "that",
        }
        tokens = [
            tok
            for tok in re.split(r"\W+", query.lower())
            if len(tok) > 2 and tok not in stop_words
        ]
        if not tokens:
            return []
        scored: list[tuple[int, int, PolicyChapterRecord]] = []
        chain = self.jurisdiction_chain(jurisdiction)
        chapters = self.list_chapters(
            as_of=as_of,
            jurisdiction=jurisdiction,
            program=program,
            as_of_recorded=as_of_recorded,
        )
        for ch in chapters:
            haystack = (
                f"{ch.program} {ch.citation} {ch.title} "
                f"{ch.public_summary} {ch.practitioner_guide} {ch.verbatim_authority}"
            ).lower()
            score = 0
            for tok in tokens:
                if tok in haystack or (
                    tok.endswith("s") and len(tok) >= 4 and tok[:-1] in haystack
                ):
                    score += 1
            if score > 0:
                scored.append((score, -chain.index(ch.jurisdiction_code), ch))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:limit]]

    def resolve_parameters(
        self,
        jurisdiction: str,
        as_of: date,
        keys_and_dimensions: list[tuple[str, str]],
        as_of_recorded: datetime | None = None,
    ) -> ResolvedParameters:
        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return ResolvedParameters(jurisdiction=jurisdiction, as_of=as_of)
        rec_ts = as_of_recorded or datetime.now(UTC)
        wanted = set(keys_and_dimensions)
        resolved = ResolvedParameters(jurisdiction=jurisdiction, as_of=as_of)
        for jur in chain:
            for p_rec, e_start, e_end, r_start, r_end in self.parameters:
                pair = (p_rec.param_key, p_rec.dimension)
                if (
                    pair in wanted
                    and pair not in resolved
                    and p_rec.jurisdiction_code == jur
                    and self._in_dates(as_of, e_start, e_end)
                    and self._in_recorded(rec_ts, r_start, r_end)
                ):
                    resolved[pair] = p_rec
        return resolved

    def list_chapter_parameters(
        self,
        chapter_id: str,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        rec_ts = as_of_recorded or datetime.now(UTC)
        return [
            p_rec
            for p_rec, e_start, e_end, r_start, r_end in self.parameters
            if p_rec.chapter_id == chapter_id
            and self._in_dates(as_of, e_start, e_end)
            and self._in_recorded(rec_ts, r_start, r_end)
        ]

    def list_all_parameter_records(
        self,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        rec_ts = as_of_recorded
        out: list[ParameterRecord] = []
        for p_rec, _es, _ee, r_start, r_end in self.parameters:
            if rec_ts is None:
                if r_end is None:
                    out.append(p_rec)
            else:
                if r_start <= rec_ts and (r_end is None or rec_ts < r_end):
                    out.append(p_rec)
        return out

    def publish_chapter_revision(self, draft: ChapterRevisionDraft) -> PolicyChapterRecord:
        now_utc = datetime.now(UTC)
        new_id = f"rev-{len(self.chapters) + 1}"
        closed_chapter_ids: list[str] = []
        updated: list[tuple[PolicyChapterRecord, datetime, datetime | None]] = []
        for ch, r_start, r_end in self.chapters:
            if (
                ch.slug == draft.slug
                and ch.jurisdiction_code == draft.jurisdiction_code
                and r_end is None
                and self._periods_overlap(
                    ch.effective_from,
                    ch.effective_to,
                    draft.effective_from,
                    draft.effective_to,
                )
            ):
                closed_chapter_ids.append(ch.chapter_id)
                updated.append((ch, r_start, now_utc))
            else:
                updated.append((ch, r_start, r_end))

        new_rec = PolicyChapterRecord(
            chapter_id=new_id,
            slug=draft.slug,
            program=draft.program,
            jurisdiction_code=draft.jurisdiction_code,
            citation=draft.citation,
            title=draft.title,
            effective_from=draft.effective_from,
            effective_to=draft.effective_to,
            public_summary=draft.public_summary,
            practitioner_guide=draft.practitioner_guide,
            verbatim_authority=draft.verbatim_authority,
            source_url=draft.source_url,
        )
        updated.append((new_rec, now_utc, None))
        self.chapters = updated

        updated_params: list[
            tuple[ParameterRecord, date, date | None, datetime, datetime | None]
        ] = []
        cloned: list[tuple[ParameterRecord, date, date | None, datetime, datetime | None]] = []
        for p_rec, e_start, e_end, r_start, r_end in self.parameters:
            if p_rec.chapter_id in closed_chapter_ids and r_end is None:
                updated_params.append((p_rec, e_start, e_end, r_start, now_utc))
                cloned_rec = ParameterRecord(
                    param_id=f"{p_rec.param_id}-rev-{len(cloned) + 1}",
                    chapter_id=new_id,
                    jurisdiction_code=p_rec.jurisdiction_code,
                    param_key=p_rec.param_key,
                    dimension=p_rec.dimension,
                    value_int=p_rec.value_int,
                    unit=p_rec.unit,
                    effective_from=draft.effective_from,
                    effective_to=draft.effective_to,
                    citation=p_rec.citation,
                    source_quote=p_rec.source_quote,
                    source_url=p_rec.source_url,
                    checked_date=p_rec.checked_date,
                    quote_sha256=p_rec.quote_sha256,
                )
                cloned.append((cloned_rec, draft.effective_from, draft.effective_to, now_utc, None))
            else:
                updated_params.append((p_rec, e_start, e_end, r_start, r_end))
        self.parameters = updated_params + cloned
        return new_rec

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
        from policy_system.persistence.repository import (
            GENESIS_AUDIT_HASH,
            AuditChainVerificationReport,
            compute_audit_event_digest,
            segregate_fti_payload,
        )
        from policy_system.settings import audit_logging_enabled_from_env

        _ = AuditChainVerificationReport
        if not audit_logging_enabled_from_env():
            return ""
        op_payload, fti_payload, has_fti = segregate_fti_payload(input_payload)
        seq_id = len(self.audit_log) + 1
        prev_hash = (
            GENESIS_AUDIT_HASH
            if not self.audit_log
            else str(self.audit_log[-1]["event_sha256"])
        )
        event_hash = compute_audit_event_digest(
            sequence_id=seq_id,
            prev_event_sha256=prev_hash,
            workflow_role=workflow_role,
            jurisdiction_code=jurisdiction,
            as_of_date=as_of_date,
            contains_fti=has_fti,
            operational_payload=op_payload,
            fti_payload=fti_payload,
            decision_output=decision_output,
        )
        event_id = f"audit-{seq_id}"
        self.audit_log.append(
            {
                "event_id": event_id,
                "sequence_id": seq_id,
                "workflow_role": workflow_role,
                "jurisdiction": jurisdiction,
                "jurisdiction_code": jurisdiction,
                "as_of_date": as_of_date,
                "as_of_recorded": as_of_recorded,
                "contains_fti": has_fti,
                "operational_payload": op_payload,
                "fti_payload": fti_payload,
                "input_payload": input_payload,
                "decision_output": decision_output,
                "citations_used": list(citations_used),
                "prev_event_sha256": prev_hash,
                "event_sha256": event_hash,
            }
        )
        return event_id

    def list_operational_audit_events(self) -> list[dict[str, Any]]:
        return [
            {k: v for k, v in ev.items() if k not in {"fti_payload", "input_payload"}}
            for ev in self.audit_log
        ]

    def list_fti_audit_events(self) -> list[dict[str, Any]]:
        return [dict(ev) for ev in self.audit_log if ev.get("contains_fti")]

    def verify_audit_chain(self) -> Any:
        from policy_system.persistence.repository import (
            GENESIS_AUDIT_HASH,
            AuditChainVerificationReport,
            compute_audit_event_digest,
        )

        prev_expected = GENESIS_AUDIT_HASH
        fti_count = 0
        for idx, ev in enumerate(self.audit_log, start=1):
            seq_id = int(ev["sequence_id"])
            has_fti = bool(ev["contains_fti"])
            if has_fti:
                fti_count += 1
            as_of_raw = ev["as_of_date"]
            as_of_d = (
                as_of_raw
                if isinstance(as_of_raw, date)
                else date.fromisoformat(str(as_of_raw))
            )
            expected_digest = compute_audit_event_digest(
                sequence_id=seq_id,
                prev_event_sha256=str(ev["prev_event_sha256"]),
                workflow_role=str(ev["workflow_role"]),
                jurisdiction_code=str(ev["jurisdiction_code"]),
                as_of_date=as_of_d,
                contains_fti=has_fti,
                operational_payload=dict(ev["operational_payload"]),
                fti_payload=None if ev.get("fti_payload") is None else dict(ev["fti_payload"]),
                decision_output=dict(ev["decision_output"]),
            )
            if (
                seq_id != idx
                or ev["prev_event_sha256"] != prev_expected
                or ev["event_sha256"] != expected_digest
            ):
                return AuditChainVerificationReport(
                    valid=False,
                    checked_events=idx,
                    fti_events_count=fti_count,
                    first_broken_sequence_id=seq_id,
                    detail=f"Hash chain broken at sequence_id={seq_id}.",
                )
            prev_expected = str(ev["event_sha256"])

        return AuditChainVerificationReport(
            valid=True,
            checked_events=len(self.audit_log),
            fti_events_count=fti_count,
            detail=(
                f"Verified {len(self.audit_log)} hash-chained audit events "
                f"({fti_count} FTI-segregated)."
            ),
        )

    def stage_candidate_parameter(self, agency_id: str, record: ParameterRecord) -> None:
        self.staged_parameters.append((agency_id, record))

    def list_staged_parameters(
        self, agency_id: str | None = None, jurisdiction_code: str | None = None
    ) -> list[ParameterRecord]:
        out: list[ParameterRecord] = []
        for ag_id, rec in self.staged_parameters:
            if agency_id is not None and ag_id != agency_id:
                continue
            if jurisdiction_code is not None and rec.jurisdiction_code != jurisdiction_code:
                continue
            out.append(rec)
        return out

    def promote_staged_parameters(self, agency_id: str, jurisdiction_code: str) -> int:
        recorded_now = datetime.now(UTC)
        kept: list[tuple[str, ParameterRecord]] = []
        promoted = 0
        for ag_id, rec in self.staged_parameters:
            if ag_id == agency_id and rec.jurisdiction_code == jurisdiction_code:
                self.parameters.append((rec, rec.effective_from, rec.effective_to, recorded_now, None))
                promoted += 1
            else:
                kept.append((ag_id, rec))
        self.staged_parameters = kept
        return promoted

    def upsert_intake_session(
        self,
        *,
        session_id: str,
        agency_id: str,
        jurisdiction_code: str,
        as_of_date: date,
        turn_count: int,
        session_payload: dict[str, Any],
        owner_sub: str = "anonymous_applicant",
    ) -> None:
        existing = self.intake_sessions.get(session_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError(
                "Cross-agency intake_session mutation denied by agency_id RLS policy."
            )
        self.intake_sessions[session_id] = {
            "session_id": session_id,
            "agency_id": agency_id,
            "owner_sub": owner_sub,
            "jurisdiction_code": jurisdiction_code,
            "as_of_date": as_of_date.isoformat(),
            "turn_count": turn_count,
            "session_state_json": json.loads(json.dumps(session_payload, default=str)),
        }

    def get_intake_session(
        self,
        session_id: str,
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> dict[str, Any] | None:
        row = self.intake_sessions.get(session_id)
        if row is None:
            return None
        if agency_id is not None and row["agency_id"] != agency_id:
            return None
        payload: dict[str, Any] = dict(row["session_state_json"])
        return payload

    def upsert_document_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        existing = self.document_submissions.get(submission_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError("Cross-agency document_submissions mutation denied by agency_id RLS.")
        self.document_submissions[submission_id] = {
            "agency_id": agency_id,
            "owner_sub": owner_sub,
            "jurisdiction_code": jurisdiction_code,
            "record_payload": json.loads(json.dumps(record_payload, default=str)),
        }

    def list_document_submissions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.document_submissions.values()
            if agency_id is None or item["agency_id"] == agency_id
        ]

    def upsert_fti_extraction(
        self,
        *,
        fti_extraction_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        existing = self.fti_extractions.get(fti_extraction_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError("Cross-agency fti_tax_extractions mutation denied by agency_id RLS.")
        self.fti_extractions[fti_extraction_id] = {
            "agency_id": agency_id,
            "owner_sub": owner_sub,
            "jurisdiction_code": jurisdiction_code,
            "record_payload": json.loads(json.dumps(record_payload, default=str)),
        }

    def list_fti_extractions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.fti_extractions.values()
            if agency_id is None or item["agency_id"] == agency_id
        ]

    def upsert_qc_review(
        self,
        *,
        review_id: str,
        agency_id: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        existing = self.qc_reviews.get(review_id)
        if existing is not None and existing["agency_id"] != agency_id:
            raise PermissionError("Cross-agency qc_case_reviews mutation denied by agency_id RLS.")
        self.qc_reviews[review_id] = {
            "agency_id": agency_id,
            "jurisdiction_code": jurisdiction_code,
            "record_payload": json.loads(json.dumps(record_payload, default=str)),
        }

    def list_qc_reviews(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.qc_reviews.values()
            if agency_id is None or item["agency_id"] == agency_id
        ]

    def upsert_agency_submission(self, record: AgencySubmissionRecord) -> None:
        existing = self.agency_submissions.get(record.submission_id)
        if existing is not None and existing["agency_id"] != record.agency_id:
            raise PermissionError("Cross-agency agency_submissions mutation denied by agency_id RLS.")
        self.agency_submissions[record.submission_id] = {
            **record.model_dump(exclude={"record_payload"}),
            "record_payload": json.loads(json.dumps(record.record_payload, default=str)),
        }

    def get_agency_submission(
        self,
        submission_id: str,
        *,
        agency_id: str | None = None,
    ) -> dict[str, Any] | None:
        item = self.agency_submissions.get(submission_id)
        if item is None:
            return None
        if agency_id is not None and item["agency_id"] != agency_id:
            return None
        return dict(item["record_payload"])

    def get_agency_submission_by_idempotency(
        self,
        agency_id: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        for item in self.agency_submissions.values():
            if item["agency_id"] == agency_id and item["idempotency_key"] == idempotency_key:
                return dict(item["record_payload"])
        return None

    def list_agency_submissions(
        self,
        *,
        agency_id: str | None = None,
        jurisdiction_code: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            dict(item["record_payload"])
            for item in self.agency_submissions.values()
            if (agency_id is None or item["agency_id"] == agency_id)
            and (jurisdiction_code is None or item["jurisdiction_code"] == jurisdiction_code)
        ]
