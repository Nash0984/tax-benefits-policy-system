"""Reads source-linked document verification rules and stored reference data.

Two mixins share one contract: `PostgresDocumentRuleQueries` reads the tables created by
migrations 010, 011 and 013, plus the navigation rows of 014 and the partner list of 005.
`SeedDocumentRuleData` parses the same migration files for the in-memory seed repository. Neither mixin writes policy data.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ConfigDict

from policy_system.stored_records.repository_models import (
    JurisdictionRecord,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    compute_sha256_hex,
)

if TYPE_CHECKING:
    import psycopg


DOCUMENT_RULE_MIGRATION_SUFFIXES = (
    "_document_verification_rules.sql",
    "_partner_certifications.sql",
    "_brand_settings_and_site_navigation.sql",
    "_reference_data_files.sql",
)
SEED_RECORDED_START = datetime(2026, 1, 1, tzinfo=UTC)


class DocumentVerificationRuleRecord(BaseModel):
    rule_id: str
    rule_key: str
    program: str
    jurisdiction_code: str
    verification_purpose: str
    case_stage: str
    effective_from: date
    effective_to: date | None = None
    rule_definition: dict[str, object]
    citation: str
    source_quote: str
    source_url: str
    checked_date: date
    quote_sha256: str


class AppReferenceData(BaseModel):
    """Navigation, task cards, staff pages and partner jurisdictions stored in the database."""

    model_config = ConfigDict(frozen=True)
    goal_sections: list[dict[str, Any]]
    staff_pages: list[dict[str, str]]
    capability_cards: list[dict[str, Any]]
    workspace_nav: list[dict[str, str]]
    partner_jurisdictions: frozenset[str]


class DocumentRuleRepositoryProtocol(PolicyRepositoryProtocol, Protocol):
    """The repository contract with document rule and reference data reads."""

    def list_chapter_versions(self) -> list[PolicyChapterRecord]: ...

    def list_active_document_verification_rules(
        self, as_of: date,
    ) -> list[DocumentVerificationRuleRecord]: ...

    def list_document_verification_rules(
        self,
        program: str,
        jurisdiction: str,
        as_of: date,
        verification_purpose: str | None = None,
        case_stage: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[DocumentVerificationRuleRecord]: ...

    def read_app_reference_data(self) -> AppReferenceData: ...

    def list_verification_rule_approved_additions(self) -> dict[str, dict[str, Any]]: ...

    def read_glossary_bundle(self) -> dict[str, Any]: ...


_RULE_COLUMNS = """
    rule_id::text AS rule_id, rule_key, program, jurisdiction_code,
    verification_purpose, case_stage,
    lower(effective_period) AS effective_from,
    upper(effective_period) AS effective_to,
    rule_definition, citation, source_quote, source_url, checked_date,
    quote_sha256
"""


class PostgresDocumentRuleQueries:
    """PostgreSQL reads for the PolicyRepository. Uses the repository connection checkout."""

    def _checkout(self, *, use_fti: bool = False) -> Any:
        raise NotImplementedError

    def jurisdiction_chain(self, code: str) -> list[str]:
        raise NotImplementedError

    def _fetch_dicts(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        conn: psycopg.Connection[Any]
        with self._checkout(use_fti=False) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                return [dict(row) for row in cur.fetchall()]

    def list_chapter_versions(self) -> list[PolicyChapterRecord]:
        """Every valid-time window of every chapter at the current recorded-time snapshot."""
        rows = self._fetch_dicts(
            """
            SELECT chapter_id::text AS chapter_id, slug, program, jurisdiction_code,
                   citation, title, lower(effective_period) AS effective_from,
                   upper(effective_period) AS effective_to, public_summary,
                   practitioner_guide, verbatim_authority, source_url
            FROM policy_chapters
            WHERE recorded_period @> %s::timestamptz
            ORDER BY jurisdiction_code, slug, lower(effective_period)
            """,
            (datetime.now(UTC),),
        )
        return [PolicyChapterRecord(**row) for row in rows]

    def document_verification_inventory(self, recorded_at: datetime) -> list[dict[str, Any]]:
        """Read every visible rule, without valid-time or recorded-time filtering."""
        return self._fetch_dicts(
            f"""
            SELECT {_RULE_COLUMNS},
                   effective_period::text AS effective_period,
                   recorded_period::text AS recorded_period,
                   recorded_period @> %s::timestamptz AS currently_recorded
            FROM document_verification_rules
            ORDER BY rule_id
            """,
            (recorded_at,),
        )

    def list_active_document_verification_rules(
        self, as_of: date,
    ) -> list[DocumentVerificationRuleRecord]:
        """Load a dated inventory once, rather than querying each coverage scope."""
        rows = self._fetch_dicts(
            f"""
            SELECT {_RULE_COLUMNS}
            FROM document_verification_rules
            WHERE effective_period @> %s::date
              AND recorded_period @> %s::timestamptz
            ORDER BY program, jurisdiction_code, rule_key
            """,
            (as_of, datetime.now(UTC)),
        )
        return [DocumentVerificationRuleRecord(**row) for row in rows]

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
        recorded_ts = as_of_recorded or datetime.now(UTC)
        rows = self._fetch_dicts(
            f"""
            SELECT {_RULE_COLUMNS}
            FROM document_verification_rules
            WHERE program = %s
              AND jurisdiction_code = ANY(%s::text[])
              AND effective_period @> %s::date
              AND recorded_period @> %s::timestamptz
              AND (%s::text IS NULL OR verification_purpose = %s::text)
              AND (%s::text IS NULL OR case_stage = %s::text OR case_stage = 'any')
            ORDER BY array_position(%s::text[], jurisdiction_code),
                     verification_purpose, CASE WHEN case_stage = 'any' THEN 1 ELSE 0 END,
                     case_stage, rule_key
            """,
            (
                program, chain, as_of, recorded_ts,
                verification_purpose, verification_purpose,
                case_stage, case_stage, chain,
            ),
        )
        return [DocumentVerificationRuleRecord(**row) for row in rows]

    def read_app_reference_data(self) -> AppReferenceData:
        goals = self._fetch_dicts(
            "SELECT path, title, nav_label AS nav, description, related_paths AS related"
            " FROM ui_goal_sections ORDER BY sort_order"
        )
        staff = self._fetch_dicts("SELECT path, title, view FROM ui_staff_pages ORDER BY path")
        cards = self._fetch_dicts(
            "SELECT href, title, group_title AS \"group\", audience, access, access_type,"
            " description, shared_into FROM ui_capability_cards ORDER BY sort_order"
        )
        nav = self._fetch_dicts("SELECT path, label FROM ui_workspace_nav ORDER BY sort_order")
        partner = self._fetch_dicts(
            "SELECT jurisdiction_code FROM partner_certification_jurisdictions"
        )
        return AppReferenceData(
            goal_sections=goals,
            staff_pages=staff,
            capability_cards=cards,
            workspace_nav=nav,
            partner_jurisdictions=frozenset(str(row["jurisdiction_code"]) for row in partner),
        )

    def list_verification_rule_approved_additions(self) -> dict[str, dict[str, Any]]:
        rows = self._fetch_dicts(
            "SELECT rule_id::text AS rule_id, additions FROM verification_rule_approved_additions"
        )
        return {str(row["rule_id"]): dict(row["additions"]) for row in rows}

    def read_glossary_bundle(self) -> dict[str, Any]:
        metadata = {
            row["key"]: row["value"]
            for row in self._fetch_dicts("SELECT key, value FROM glossary_metadata")
        }
        jurisdictions = self._fetch_dicts(
            "SELECT jurisdiction_code, parent_code, select_label, level"
            " FROM glossary_jurisdictions ORDER BY sort_order"
        )
        entries = self._fetch_dicts(
            "SELECT entry_id, jurisdiction_code, term, resident_plain_term,"
            " resident_definition, resident_example, not_used_in, replaces_entry_id"
            " FROM glossary_entries ORDER BY sort_order"
        )
        bindings = self._fetch_dicts(
            "SELECT entry_id, citation, url FROM glossary_bindings ORDER BY sort_order"
        )
        projection = metadata.pop("projection_sha256", None)
        return {
            "metadata": metadata,
            "jurisdictions": jurisdictions,
            "entries": entries,
            "bindings": bindings,
            "projection_sha256": projection,
        }


@dataclass
class DocumentRuleSeed:
    """Rows parsed from the document rule and reference data migrations."""

    rules: list[tuple[DocumentVerificationRuleRecord, datetime, datetime | None]] = field(
        default_factory=list
    )
    goal_sections: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    staff_pages: list[dict[str, str]] = field(default_factory=list)
    capability_cards: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    workspace_nav: list[tuple[int, dict[str, str]]] = field(default_factory=list)
    partner_jurisdictions: set[str] = field(default_factory=set)
    rule_additions: dict[str, dict[str, Any]] = field(default_factory=dict)
    glossary_metadata: dict[str, str] = field(default_factory=dict)
    glossary_jurisdictions: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    glossary_entries: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    glossary_bindings: list[tuple[int, dict[str, Any]]] = field(default_factory=list)


def document_rule_migration_paths(directory: Path | None = None) -> list[Path]:
    """The packaged migrations that hold document rules and reference data, in order."""
    from policy_system.settings import REPO_ROOT_DIR

    folder = directory or (REPO_ROOT_DIR / "migrations")
    return sorted(
        path for path in folder.glob("*.sql")
        if path.name.endswith(DOCUMENT_RULE_MIGRATION_SUFFIXES)
    )


# "INSERT INTO table (columns) VALUES rest". The optional column list carries its own trailing
# space, so two space runs never sit side by side. The rest keeps its leading space; the
# caller strips it.
_INSERT_HEADER_RE = re.compile(
    r"^\s*INSERT\s+INTO\s+([a-z_]+)\s*(?:\([^)]*\)\s*)?VALUES(.*)$",
    re.IGNORECASE | re.DOTALL,
)
# A trailing ON CONFLICT clause. Possessive quantifiers prevent backtracking inside one attempt.
# The lookbehind lets only the first space of a whitespace run start an attempt; without it each
# space in a long run rescans the rest of the run, which takes quadratic time.
_ON_CONFLICT_TAIL_RE = re.compile(
    r"(?<!\s)\s++ON\s++CONFLICT\b[^']*+$",  # NOSONAR S8786: linear; see test_long_inputs_finish_in_linear_time
    re.IGNORECASE,
)


def parse_document_rule_seed(sql_texts: list[str]) -> DocumentRuleSeed:
    """Parse INSERT ... VALUES rows from the migrations; other statements are ignored."""
    from policy_system.stored_records.seed_repository import (
        _parse_daterange,
        _split_sql_statements,
        _split_sql_tuples,
        _unquote_sql_str,
    )

    def text(token: str) -> str:
        stripped = token.strip()
        if stripped.startswith("U&'") and stripped.endswith("'"):
            # PostgreSQL Unicode escapes keep the migration files 7-bit ASCII while a
            # verbatim source quote keeps its section signs, dashes and apostrophes.
            return re.sub(
                r"\\([0-9A-Fa-f]{4})|\\\\",
                lambda m: chr(int(m.group(1), 16)) if m.group(1) else "\\",
                stripped[3:-1],
            )
        return _unquote_sql_str(token)

    def optional(token: str) -> str | None:
        return None if token.upper() == "NULL" else text(token)

    seed = DocumentRuleSeed()
    for sql_text in sql_texts:
        for statement in _split_sql_statements(sql_text):
            match = _INSERT_HEADER_RE.match(statement)
            if match is None:
                continue
            table = match.group(1).lower()
            # A trailing ON CONFLICT clause has a parenthesized column list, not a row.
            values = _ON_CONFLICT_TAIL_RE.sub("", match.group(2).lstrip())
            for row in _split_sql_tuples(values):
                if table in ("document_verification_rules", "recovered_document_verification_rules"):
                    eff_from, eff_to = _parse_daterange(row[6])
                    source_quote = text(row[9])
                    rule = DocumentVerificationRuleRecord(
                        rule_id=text(row[0]),
                        rule_key=text(row[1]),
                        program=text(row[2]),
                        jurisdiction_code=text(row[3]),
                        verification_purpose=text(row[4]),
                        case_stage=text(row[5]),
                        effective_from=eff_from,
                        effective_to=eff_to,
                        rule_definition=json.loads(text(row[7])),
                        citation=text(row[8]),
                        source_quote=source_quote,
                        source_url=text(row[10]),
                        checked_date=date.fromisoformat(text(row[11])),
                        quote_sha256=compute_sha256_hex(source_quote),
                    )
                    seed.rules.append((rule, SEED_RECORDED_START, None))
                elif table == "ui_goal_sections":
                    seed.goal_sections.append((int(row[5]), {
                        "path": text(row[0]), "title": text(row[1]), "nav": text(row[2]),
                        "description": text(row[3]), "related": json.loads(text(row[4])),
                    }))
                elif table == "ui_staff_pages":
                    seed.staff_pages.append(
                        {"path": text(row[0]), "title": text(row[1]), "view": text(row[2])}
                    )
                elif table == "ui_capability_cards":
                    seed.capability_cards.append((int(row[8]), {
                        "href": text(row[0]), "title": text(row[1]), "group": text(row[2]),
                        "audience": text(row[3]), "access": text(row[4]),
                        "access_type": text(row[5]), "description": text(row[6]),
                        "shared_into": json.loads(text(row[7])),
                    }))
                elif table == "ui_workspace_nav":
                    seed.workspace_nav.append(
                        (int(row[2]), {"path": text(row[0]), "label": text(row[1])})
                    )
                elif table in ("partner_snap_jurisdictions", "partner_certification_jurisdictions"):
                    seed.partner_jurisdictions.add(text(row[0]))
                elif table == "verification_rule_approved_additions":
                    seed.rule_additions[text(row[0])] = json.loads(text(row[1]))
                elif table == "glossary_metadata":
                    seed.glossary_metadata[text(row[0])] = text(row[1])
                elif table == "glossary_jurisdictions":
                    seed.glossary_jurisdictions.append((int(row[4]), {
                        "jurisdiction_code": text(row[0]), "parent_code": optional(row[1]),
                        "select_label": text(row[2]), "level": text(row[3]),
                    }))
                elif table == "glossary_entries":
                    seed.glossary_entries.append((int(row[8]), {
                        "entry_id": text(row[0]), "jurisdiction_code": text(row[1]),
                        "term": text(row[2]), "resident_plain_term": text(row[3]),
                        "resident_definition": text(row[4]), "resident_example": text(row[5]),
                        "not_used_in": json.loads(text(row[6])),
                        "replaces_entry_id": optional(row[7]),
                    }))
                elif table == "glossary_bindings":
                    seed.glossary_bindings.append((int(row[3]), {
                        "entry_id": text(row[0]), "citation": text(row[1]), "url": text(row[2]),
                    }))
    return seed


def _in_dates(as_of: date, start: date, end: date | None) -> bool:
    return start <= as_of and (end is None or as_of < end)


def _in_recorded(ts: datetime, start: datetime, end: datetime | None) -> bool:
    return start <= ts and (end is None or ts < end)


class SeedDocumentRuleData:
    """In-memory reads for the seed repository, parsed from the packaged migrations once."""

    chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]]
    jurisdictions: dict[str, str | None]
    _document_rule_seed_cache: DocumentRuleSeed | None = None

    def jurisdiction_chain(self, code: str) -> list[str]:
        raise NotImplementedError

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        raise NotImplementedError

    @property
    def document_rule_seed(self) -> DocumentRuleSeed:
        if self._document_rule_seed_cache is None:
            self._document_rule_seed_cache = parse_document_rule_seed([
                path.read_text(encoding="utf-8") for path in document_rule_migration_paths()
            ])
        return self._document_rule_seed_cache

    @property
    def document_verification_rules(
        self,
    ) -> list[tuple[DocumentVerificationRuleRecord, datetime, datetime | None]]:
        return self.document_rule_seed.rules

    @property
    def ref_goal_sections(self) -> list[tuple[int, dict[str, Any]]]:
        return self.document_rule_seed.goal_sections

    @property
    def ref_capability_cards(self) -> list[tuple[int, dict[str, Any]]]:
        return self.document_rule_seed.capability_cards

    def list_chapter_versions(self) -> list[PolicyChapterRecord]:
        now = datetime.now(UTC)
        return [
            chapter.model_copy()
            for chapter, start, end in self.chapters
            if _in_recorded(now, start, end)
        ]

    def list_active_document_verification_rules(
        self, as_of: date,
    ) -> list[DocumentVerificationRuleRecord]:
        recorded_at = datetime.now(UTC)
        return [
            rule.model_copy()
            for rule, start, end in self.document_verification_rules
            if _in_dates(as_of, rule.effective_from, rule.effective_to)
            and _in_recorded(recorded_at, start, end)
        ]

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
            and _in_dates(as_of, rule.effective_from, rule.effective_to)
            and _in_recorded(recorded_at, recorded_from, recorded_to)
            and (verification_purpose is None or rule.verification_purpose == verification_purpose)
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

    def read_app_reference_data(self) -> AppReferenceData:
        seed = self.document_rule_seed
        return AppReferenceData(
            goal_sections=[row for _, row in sorted(seed.goal_sections, key=lambda x: x[0])],
            staff_pages=sorted(seed.staff_pages, key=lambda row: row["path"]),
            capability_cards=[
                row for _, row in sorted(seed.capability_cards, key=lambda x: x[0])
            ],
            workspace_nav=[row for _, row in sorted(seed.workspace_nav, key=lambda x: x[0])],
            partner_jurisdictions=frozenset(seed.partner_jurisdictions),
        )

    def list_verification_rule_approved_additions(self) -> dict[str, dict[str, Any]]:
        return {key: dict(value) for key, value in self.document_rule_seed.rule_additions.items()}

    def read_glossary_bundle(self) -> dict[str, Any]:
        seed = self.document_rule_seed
        metadata = dict(seed.glossary_metadata)
        projection = metadata.pop("projection_sha256", None)

        def ordered(rows: list[tuple[int, dict[str, Any]]]) -> list[dict[str, Any]]:
            return [dict(row) for _, row in sorted(rows, key=lambda item: item[0])]

        return {
            "metadata": metadata,
            "jurisdictions": ordered(seed.glossary_jurisdictions),
            "entries": ordered(seed.glossary_entries),
            "bindings": ordered(seed.glossary_bindings),
            "projection_sha256": projection,
        }
