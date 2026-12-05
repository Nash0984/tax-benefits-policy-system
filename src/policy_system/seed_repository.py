from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from policy_system.axiom_contracts import AxiomRuleRecord
from policy_system.repository import (
    AppReferenceData,
    AuditChainVerificationReport,
    ChapterRevisionDraft,
    DocumentVerificationRuleRecord,
    JurisdictionRecord,
    ParameterRecord,
    ParameterRevisionDraft,
    ParameterUnit,
    PolicyChapterRecord,
    WorkflowRole,
    compute_sha256_hex,
)
from policy_system.settings import audit_logging_enabled_from_env

if TYPE_CHECKING:
    from policy_system.axiom_publication import AxiomPolicyStoreProtocol
    from policy_system.branding import PostgresBrandStore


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


def _unquote_sql_str(token: str) -> str:
    stripped = token.strip()
    if stripped.startswith("'") and stripped.endswith("'") and len(stripped) >= 2:
        return stripped[1:-1].replace("''", "'")
    return stripped


def _parse_daterange(token: str) -> tuple[date, date | None]:
    raw = _unquote_sql_str(token).strip()
    if not (raw.startswith("[") and raw.endswith(")")):
        raise ValueError(f"Expected half-open daterange '[start, end)', got: {raw!r}")
    left_s, right_s = [part.strip() for part in raw[1:-1].split(",", 1)]
    eff_from = date.fromisoformat(left_s)
    eff_to = date.fromisoformat(right_s) if right_s else None
    return eff_from, eff_to


class SeedSqlMemoryRepository:
    """
    Explicit SQL-seed repository for automated test suites and explicit `--seed-sql-dev` runs.
    Validates SHA-256 quote integrity on load and never acts as an implicit DATABASE_URL fallback.
    """

    def brand_store(self) -> PostgresBrandStore | None:
        return None

    def axiom_policy_store(self) -> AxiomPolicyStoreProtocol:
        return self._axiom_policy_store

    def __init__(
        self, sql_path: Path | None = None, *, include_document_rules: bool = True
    ) -> None:
        default_sql = Path(__file__).resolve().parent / "migrations" / "002_seed_programs.sql"
        target_path = sql_path or default_sql
        self.jurisdictions: dict[str, str | None] = {}
        self.jurisdiction_records: list[JurisdictionRecord] = []
        self.chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]] = []
        self.parameters: list[
            tuple[ParameterRecord, date, date | None, datetime, datetime | None]
        ] = []
        self.document_verification_rules: list[
            tuple[DocumentVerificationRuleRecord, datetime, datetime | None]
        ] = []
        self.ref_goal_sections: list[tuple[int, dict[str, Any]]] = []
        self.ref_staff_pages: list[dict[str, str]] = []
        self.ref_capability_cards: list[tuple[int, dict[str, Any]]] = []
        self.ref_workspace_nav: list[tuple[int, dict[str, str]]] = []
        self.ref_partner_jurisdictions: set[str] = set()
        self.ref_source_hosts: set[str] = set()
        self.ref_rule_additions: dict[str, dict[str, Any]] = {}
        self.ref_glossary_metadata: dict[str, str] = {}
        self.ref_glossary_jurisdictions: list[tuple[int, dict[str, Any]]] = []
        self.ref_glossary_entries: list[tuple[int, dict[str, Any]]] = []
        self.ref_glossary_bindings: list[tuple[int, dict[str, Any]]] = []
        self.audit_log: list[dict[str, Any]] = []
        self.published_axiom_rules: list[AxiomRuleRecord] = []
        from policy_system.axiom_policy_store import MemoryAxiomPolicyStore

        self._axiom_policy_store = MemoryAxiomPolicyStore(self.published_axiom_rules)
        self._load_seed_sql(target_path.read_text(encoding="utf-8"))
        if not include_document_rules:
            return
        document_rule_paths = sorted(
            path
            for path in target_path.parent.glob("*.sql")
            if path.name.endswith(
                (
                    "_document_verification_rules.sql", "_document_review_rules.sql",
                    "_app_reference_data.sql", "_reference_data_files.sql",
                )
            )
        )
        for document_rules_path in document_rule_paths:
            if target_path.name != document_rules_path.name:
                self._load_seed_sql(document_rules_path.read_text(encoding="utf-8"))

    def list_published_axiom_rules(
        self, jurisdiction: str, as_of: date, as_of_recorded: datetime,
    ) -> list[AxiomRuleRecord]:
        chain = self.jurisdiction_chain(jurisdiction)
        return [
            rule for rule in self.published_axiom_rules
            if rule.jurisdiction_code in chain
            and rule.effective_from <= as_of
            and (rule.effective_to is None or as_of < rule.effective_to)
            and rule.recorded_from <= as_of_recorded
            and (rule.recorded_to is None or as_of_recorded < rule.recorded_to)
        ]

    def _load_seed_sql(self, sql_text: str) -> None:
        recorded_start = datetime(2026, 1, 1, tzinfo=UTC)
        header_re = re.compile(
            r"^\s*INSERT\s+INTO\s+([a-z_]+)\s*(?:\([^)]*\))?\s*VALUES\s*(.*)$",
            re.IGNORECASE | re.DOTALL,
        )
        param_idx = 0
        for stmt in _split_sql_statements(sql_text):
            match = header_re.match(stmt)
            if match is None:
                continue
            table = match.group(1).lower()
            values_body = re.split(
                r"\s+ON\s+CONFLICT\b", match.group(2), maxsplit=1, flags=re.IGNORECASE
            )[0]
            tuples = _split_sql_tuples(values_body)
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
            elif table == "ui_goal_sections":
                for row in tuples:
                    self.ref_goal_sections.append((int(row[5]), dict(
                        path=_unquote_sql_str(row[0]), title=_unquote_sql_str(row[1]),
                        nav=_unquote_sql_str(row[2]), description=_unquote_sql_str(row[3]),
                        related=json.loads(_unquote_sql_str(row[4])),
                    )))
            elif table == "ui_staff_pages":
                for row in tuples:
                    self.ref_staff_pages.append(dict(
                        path=_unquote_sql_str(row[0]), title=_unquote_sql_str(row[1]),
                        view=_unquote_sql_str(row[2]),
                    ))
            elif table == "ui_capability_cards":
                for row in tuples:
                    self.ref_capability_cards.append((int(row[8]), dict(
                        href=_unquote_sql_str(row[0]), title=_unquote_sql_str(row[1]),
                        group=_unquote_sql_str(row[2]), audience=_unquote_sql_str(row[3]),
                        access=_unquote_sql_str(row[4]), access_type=_unquote_sql_str(row[5]),
                        description=_unquote_sql_str(row[6]),
                        shared_into=json.loads(_unquote_sql_str(row[7])),
                    )))
            elif table == "ui_workspace_nav":
                for row in tuples:
                    self.ref_workspace_nav.append((int(row[2]), dict(
                        path=_unquote_sql_str(row[0]), label=_unquote_sql_str(row[1]),
                    )))
            elif table == "approved_source_hosts":
                for row in tuples:
                    self.ref_source_hosts.add(_unquote_sql_str(row[0]))
            elif table == "verification_rule_approved_additions":
                for row in tuples:
                    self.ref_rule_additions[_unquote_sql_str(row[0])] = json.loads(
                        _unquote_sql_str(row[1])
                    )
            elif table == "glossary_metadata":
                for row in tuples:
                    self.ref_glossary_metadata[_unquote_sql_str(row[0])] = _unquote_sql_str(row[1])
            elif table == "glossary_jurisdictions":
                for row in tuples:
                    self.ref_glossary_jurisdictions.append((int(row[4]), dict(
                        jurisdiction_code=_unquote_sql_str(row[0]),
                        parent_code=None if row[1].upper() == "NULL" else _unquote_sql_str(row[1]),
                        select_label=_unquote_sql_str(row[2]), level=_unquote_sql_str(row[3]),
                    )))
            elif table == "glossary_entries":
                for row in tuples:
                    self.ref_glossary_entries.append((int(row[8]), dict(
                        entry_id=_unquote_sql_str(row[0]),
                        jurisdiction_code=_unquote_sql_str(row[1]),
                        term=_unquote_sql_str(row[2]),
                        resident_plain_term=_unquote_sql_str(row[3]),
                        resident_definition=_unquote_sql_str(row[4]),
                        resident_example=_unquote_sql_str(row[5]),
                        not_used_in=json.loads(_unquote_sql_str(row[6])),
                        replaces_entry_id=(
                            None if row[7].upper() == "NULL" else _unquote_sql_str(row[7])
                        ),
                    )))
            elif table == "glossary_bindings":
                for row in tuples:
                    self.ref_glossary_bindings.append((int(row[3]), dict(
                        entry_id=_unquote_sql_str(row[0]), citation=_unquote_sql_str(row[1]),
                        url=_unquote_sql_str(row[2]),
                    )))
            # Migration 014 named this table partner_snap_jurisdictions; 016 renamed it.
            elif table in ("partner_snap_jurisdictions", "partner_certification_jurisdictions"):
                for row in tuples:
                    self.ref_partner_jurisdictions.add(_unquote_sql_str(row[0]))
            elif table in (
                "document_verification_rules", "recovered_document_verification_rules",
            ):
                for row in tuples:
                    eff_from, eff_to = _parse_daterange(row[6])
                    source_quote = _unquote_sql_str(row[9])
                    rule = DocumentVerificationRuleRecord(
                        rule_id=_unquote_sql_str(row[0]),
                        rule_key=_unquote_sql_str(row[1]),
                        program=_unquote_sql_str(row[2]),
                        jurisdiction_code=_unquote_sql_str(row[3]),
                        verification_purpose=_unquote_sql_str(row[4]),
                        case_stage=_unquote_sql_str(row[5]),
                        effective_from=eff_from,
                        effective_to=eff_to,
                        rule_definition=json.loads(_unquote_sql_str(row[7])),
                        citation=_unquote_sql_str(row[8]),
                        source_quote=source_quote,
                        source_url=_unquote_sql_str(row[10]),
                        checked_date=date.fromisoformat(_unquote_sql_str(row[11])),
                        quote_sha256=compute_sha256_hex(source_quote),
                    )
                    self.document_verification_rules.append(
                        (rule, recorded_start, None)
                    )

    def read_app_reference_data(self) -> AppReferenceData:
        return AppReferenceData(
            goal_sections=[row for _, row in sorted(self.ref_goal_sections, key=lambda x: x[0])],
            staff_pages=sorted(self.ref_staff_pages, key=lambda row: row["path"]),
            capability_cards=[
                row for _, row in sorted(self.ref_capability_cards, key=lambda x: x[0])
            ],
            workspace_nav=[row for _, row in sorted(self.ref_workspace_nav, key=lambda x: x[0])],
            partner_jurisdictions=frozenset(self.ref_partner_jurisdictions),
        )

    def list_approved_source_hosts(self) -> frozenset[str]:
        return frozenset(self.ref_source_hosts)

    def list_verification_rule_approved_additions(self) -> dict[str, dict[str, Any]]:
        return {key: dict(value) for key, value in self.ref_rule_additions.items()}

    def read_glossary_bundle(self) -> dict[str, Any]:
        metadata = dict(self.ref_glossary_metadata)
        projection = metadata.pop("projection_sha256", None)

        def ordered(rows: list[tuple[int, dict[str, Any]]]) -> list[dict[str, Any]]:
            return [dict(row) for _, row in sorted(rows, key=lambda item: item[0])]

        return {
            "metadata": metadata,
            "jurisdictions": ordered(self.ref_glossary_jurisdictions),
            "entries": ordered(self.ref_glossary_entries),
            "bindings": ordered(self.ref_glossary_bindings),
            "projection_sha256": projection,
        }

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        rank = {"municipal": 1, "state": 2, "territory": 3, "federal": 4}
        return sorted(self.jurisdiction_records, key=lambda j: (rank.get(j.level, 5), j.name))

    def list_parameter_versions(self) -> list[ParameterRecord]:
        now = datetime.now(UTC)
        current_chapters = {
            chapter.chapter_id
            for chapter, start, end in self.chapters
            if self._in_recorded(now, start, end)
        }
        return sorted(
            (
                parameter.model_copy()
                for parameter, _, _, start, end in self.parameters
                if self._in_recorded(now, start, end)
                and parameter.chapter_id in current_chapters
            ),
            key=lambda p: (p.jurisdiction_code, p.param_key, p.dimension, p.effective_from),
        )

    def list_chapter_versions(self) -> list[PolicyChapterRecord]:
        now = datetime.now(UTC)
        return [
            chapter.model_copy()
            for chapter, start, end in self.chapters
            if self._in_recorded(now, start, end)
        ]

    def list_active_document_verification_rules(
        self, as_of: date,
    ) -> list[DocumentVerificationRuleRecord]:
        recorded_at = datetime.now(UTC)
        return [
            rule.model_copy()
            for rule, start, end in self.document_verification_rules
            if self._in_dates(as_of, rule.effective_from, rule.effective_to)
            and self._in_recorded(recorded_at, start, end)
        ]

    def jurisdiction_chain(self, code: str) -> list[str]:
        if code not in self.jurisdictions:
            return []
        chain: list[str] = []
        curr: str | None = code
        while curr is not None:
            chain.append(curr)
            curr = self.jurisdictions.get(curr)
        return chain

    def list_document_verification_rules(
        self,
        program: str,
        jurisdiction: str,
        as_of: date,
        verification_purpose: str | None = None,
        case_stage: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[DocumentVerificationRuleRecord]:
        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        recorded_at = as_of_recorded or datetime.now(UTC)
        matching = [
            rule.model_copy()
            for rule, recorded_from, recorded_to in self.document_verification_rules
            if rule.program == program
            and rule.jurisdiction_code in chain
            and self._in_dates(as_of, rule.effective_from, rule.effective_to)
            and self._in_recorded(recorded_at, recorded_from, recorded_to)
            and (
                verification_purpose is None
                or rule.verification_purpose == verification_purpose
            )
            and (case_stage is None or rule.case_stage in {case_stage, "any"})
        ]
        matching.sort(
            key=lambda rule: (
                chain.index(rule.jurisdiction_code),
                rule.verification_purpose,
                0 if rule.case_stage == case_stage else 1,
                rule.case_stage,
                rule.rule_key,
            )
        )
        return matching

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

    def get_chapter_by_slug(
        self,
        slug: str,
        as_of: date,
        jurisdiction: str,
        as_of_recorded: datetime | None = None,
    ) -> PolicyChapterRecord | None:
        for ch in self.list_chapters(
            as_of=as_of,
            jurisdiction=jurisdiction,
            as_of_recorded=as_of_recorded,
        ):
            if ch.slug == slug:
                return ch
        return None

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
    ) -> dict[tuple[str, str], ParameterRecord]:
        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return {}
        rec_ts = as_of_recorded or datetime.now(UTC)
        wanted = set(keys_and_dimensions)
        resolved: dict[tuple[str, str], ParameterRecord] = {}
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

    def publish_chapter_revision(
        self,
        draft: ChapterRevisionDraft,
        parameter_drafts: list[ParameterRevisionDraft] | None = None,
    ) -> PolicyChapterRecord:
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
        replaced_pairs = {
            (item.param_key, item.dimension) for item in parameter_drafts or []
        }
        for p_rec, e_start, e_end, r_start, r_end in self.parameters:
            if p_rec.chapter_id in closed_chapter_ids and r_end is None:
                updated_params.append((p_rec, e_start, e_end, r_start, now_utc))
                if (p_rec.param_key, p_rec.dimension) in replaced_pairs:
                    continue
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
        for index, parameter in enumerate(parameter_drafts or []):
            parameter_record = ParameterRecord(
                param_id=f"{new_id}-parameter-{index + 1}",
                chapter_id=new_id,
                jurisdiction_code=parameter.jurisdiction_code,
                param_key=parameter.param_key,
                dimension=parameter.dimension,
                value_int=parameter.value_int,
                unit=parameter.unit,
                effective_from=parameter.effective_from,
                effective_to=parameter.effective_to,
                citation=parameter.citation,
                source_quote=parameter.source_quote,
                source_url=parameter.source_url,
                checked_date=date.today(),
                quote_sha256=compute_sha256_hex(parameter.source_quote),
            )
            cloned.append(
                (
                    parameter_record,
                    parameter.effective_from,
                    parameter.effective_to,
                    now_utc,
                    None,
                )
            )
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
    ) -> str | None:
        if not audit_logging_enabled_from_env():
            return None

        event_id = f"audit-{len(self.audit_log) + 1}"
        sequence_id = len(self.audit_log) + 1
        previous_hash = str(self.audit_log[-1]["event_sha256"]) if self.audit_log else "0" * 64
        payload = {
            "workflow_role": workflow_role,
            "jurisdiction": jurisdiction,
            "as_of_date": as_of_date,
            "as_of_recorded": as_of_recorded,
            "input_payload": input_payload,
            "decision_output": decision_output,
            "citations_used": citations_used,
        }
        canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
        event_hash = hashlib.sha256(
            f"{sequence_id}|{previous_hash}|{canonical}".encode()
        ).hexdigest()
        self.audit_log.append(
            {
                "event_id": event_id,
                "sequence_id": sequence_id,
                "prev_event_sha256": previous_hash,
                "event_sha256": event_hash,
                "workflow_role": workflow_role,
                "jurisdiction": jurisdiction,
                "as_of_date": as_of_date,
                "as_of_recorded": as_of_recorded,
                "input_payload": input_payload,
                "decision_output": decision_output,
                "citations_used": citations_used,
            }
        )
        return event_id

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        previous_hash = "0" * 64
        for expected_sequence, event in enumerate(self.audit_log, start=1):
            sequence_id = int(event.get("sequence_id", -1))
            payload = {
                key: event[key]
                for key in (
                    "workflow_role",
                    "jurisdiction",
                    "as_of_date",
                    "as_of_recorded",
                    "input_payload",
                    "decision_output",
                    "citations_used",
                )
            }
            canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
            expected_hash = hashlib.sha256(
                f"{expected_sequence}|{previous_hash}|{canonical}".encode()
            ).hexdigest()
            if (
                sequence_id != expected_sequence
                or event.get("prev_event_sha256") != previous_hash
                or event.get("event_sha256") != expected_hash
            ):
                return AuditChainVerificationReport(
                    valid=False,
                    checked_events=expected_sequence,
                    first_broken_sequence_id=sequence_id,
                    detail=f"Audit hash chain verification failed at event {sequence_id}.",
                )
            previous_hash = expected_hash
        return AuditChainVerificationReport(
            valid=True,
            checked_events=len(self.audit_log),
            detail=f"Verified {len(self.audit_log)} append-only audit events.",
        )
