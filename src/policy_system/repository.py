from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field

from policy_system.axiom_contracts import AxiomRuleRecord
from policy_system.settings import audit_logging_enabled_from_env

if TYPE_CHECKING:
    import psycopg

    from policy_system.axiom_publication import AxiomPolicyStoreProtocol
    from policy_system.branding import PostgresBrandStore
    from policy_system.partners import PostgresPartnerStore

WorkflowRole = Literal[
    "caseworker",
    "navigator",
    "vita_preparer",
    "public",
    "mcp_client",
    "policy_editor",
]

ParameterUnit = Literal[
    "cents",
    "bps",
    "ppm",
    "count",
    "boolean_int",
    "months",
    "years",
]


class JurisdictionRecord(BaseModel):
    code: str
    parent_code: str | None = None
    name: str
    level: str


class PolicyChapterRecord(BaseModel):
    chapter_id: str
    slug: str
    program: str
    jurisdiction_code: str
    citation: str
    title: str
    effective_from: date
    effective_to: date | None = None
    public_summary: str
    practitioner_guide: str
    verbatim_authority: str
    source_url: str


class ParameterRecord(BaseModel):
    param_id: str
    chapter_id: str
    jurisdiction_code: str
    param_key: str
    dimension: str
    value_int: int
    unit: ParameterUnit
    effective_from: date
    effective_to: date | None = None
    citation: str
    source_quote: str
    source_url: str
    checked_date: date
    quote_sha256: str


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


class ParameterRevisionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction_code: str = Field(min_length=2, max_length=40)
    param_key: str = Field(min_length=1, max_length=120)
    dimension: str = Field(min_length=1, max_length=120)
    value_int: int = Field(strict=True, ge=-(2**63), le=2**63 - 1)
    unit: ParameterUnit
    effective_from: date
    effective_to: date | None = None
    citation: str = Field(min_length=1, max_length=1000)
    source_quote: str = Field(min_length=1, max_length=50_000)
    source_url: str = Field(min_length=1, max_length=2048)


class ChapterRevisionDraft(BaseModel):
    slug: str = Field(min_length=1, max_length=200)
    program: str = Field(min_length=1, max_length=200)
    jurisdiction_code: str = Field(min_length=2, max_length=40)
    citation: str = Field(min_length=1, max_length=1000)
    title: str = Field(min_length=1, max_length=500)
    effective_from: date
    effective_to: date | None = None
    public_summary: str = Field(min_length=1, max_length=20_000)
    practitioner_guide: str = Field(min_length=1, max_length=40_000)
    verbatim_authority: str = Field(min_length=1, max_length=50_000)
    source_url: str = Field(min_length=1, max_length=2048)


class AuditChainVerificationReport(BaseModel):
    valid: bool
    checked_events: int
    first_broken_sequence_id: int | None = None
    detail: str


def compute_sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def candidate_quote_literals(value_int: int, unit: ParameterUnit) -> list[str]:
    """Builds exact surface forms expected inside a primary-source quote for value_int."""
    candidates: list[str] = []
    if unit == "cents":
        abs_val = abs(value_int)
        sign = "-" if value_int < 0 else ""
        dollars, rem = divmod(abs_val, 100)
        if rem == 0:
            candidates.extend(
                [
                    f"{sign}${dollars:,}",
                    f"{sign}${dollars}",
                    f"{sign}${dollars:,}.00",
                    f"{sign}${dollars}.00",
                    f"{sign}{dollars:,}",
                    f"{sign}{dollars}",
                ]
            )
        else:
            candidates.extend(
                [
                    f"{sign}${dollars:,}.{rem:02d}",
                    f"{sign}${dollars}.{rem:02d}",
                    f"{sign}{dollars:,}.{rem:02d}",
                    f"{sign}{dollars}.{rem:02d}",
                ]
            )
    elif unit == "bps":
        if value_int % 100 == 0:
            whole_pct = value_int // 100
            candidates.extend(
                [
                    f"{whole_pct}%",
                    f"{whole_pct} percent",
                    f"{whole_pct}.0%",
                    f"{whole_pct}.00%",
                ]
            )
            if 0 < whole_pct < 100:
                dec = f"{whole_pct / 100:.2f}"
                candidates.extend([dec, dec.lstrip("0")])
        else:
            pct_f = value_int / 100
            candidates.extend(
                [
                    f"{pct_f:g}%",
                    f"{pct_f:.2f}%",
                    f"{pct_f:g} percent",
                    f"{pct_f:.2f} percent",
                ]
            )
    elif unit == "ppm":
        pct_ppm = value_int / 10_000
        dec_ppm = value_int / 1_000_000
        candidates.extend(
            [
                f"{pct_ppm:g}%",
                f"{pct_ppm:.4f}%",
                f"{dec_ppm:g}",
                f"{dec_ppm:.6f}".rstrip("0").rstrip("."),
            ]
        )
        if 0 < value_int < 1_000_000:
            # Tax forms often drop the leading zero (".00002").
            candidates.append(f"{dec_ppm:.6f}".rstrip("0").lstrip("0"))
    else:
        candidates.append(str(value_int))
    return candidates


def quote_contains_literal(quote: str, literal: str) -> bool:
    """Checks whether literal appears in quote on standalone numeric boundaries."""
    escaped = re.escape(literal)
    pattern = rf"(?<![0-9A-Za-z.]){escaped}(?![0-9])"
    return re.search(pattern, quote, flags=re.IGNORECASE) is not None


def quote_attests_value(quote: str, value_int: int, unit: ParameterUnit) -> bool:
    """Checks whether quote prints value_int in one of the forms the source can use."""
    literals = candidate_quote_literals(value_int, unit)
    if unit == "bps" and "percentage is" in quote.lower():
        # 26 U.S.C. 32(b)(1) prints rates as bare numbers ("34", "15.98") under a
        # "The credit percentage is:" column heading.
        literals.append(f"{value_int / 100:g}")
    return any(quote_contains_literal(quote, lit) for lit in literals)


def verify_parameter_against_quote(param: ParameterRecord) -> tuple[bool, str]:
    """
    Verifies both SHA-256 digest integrity of source_quote and that the stored figure
    is literally attested inside source_quote.
    """
    if not param.source_quote.strip():
        return False, f"Parameter {param.param_key} ({param.dimension}) has empty source_quote."
    expected_hash = compute_sha256_hex(param.source_quote)
    if param.quote_sha256 != expected_hash:
        return (
            False,
            f"Parameter {param.param_key} ({param.dimension}) quote_sha256 mismatch "
            f"(expected {expected_hash}, got {param.quote_sha256}).",
        )
    if quote_attests_value(param.source_quote, param.value_int, param.unit):
        return True, "Verified against source_quote and quote_sha256."
    return (
        False,
        f"Parameter {param.param_key} ({param.dimension}) value {param.value_int} ({param.unit}) "
        f"not found in source_quote: {param.source_quote!r}",
    )


class PolicyRepositoryProtocol(Protocol):
    """Dependency-inverted bi-temporal repository contract."""

    def brand_store(self) -> PostgresBrandStore | None: ...

    def axiom_policy_store(self) -> AxiomPolicyStoreProtocol: ...

    def list_jurisdictions(self) -> list[JurisdictionRecord]: ...

    def list_parameter_versions(self) -> list[ParameterRecord]: ...

    def list_chapter_versions(self) -> list[PolicyChapterRecord]: ...

    def list_published_axiom_rules(
        self, jurisdiction: str, as_of: date, as_of_recorded: datetime,
    ) -> list[AxiomRuleRecord]: ...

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

    def jurisdiction_chain(self, code: str) -> list[str]: ...

    def read_app_reference_data(self) -> AppReferenceData: ...

    def list_approved_source_hosts(self) -> frozenset[str]: ...

    def list_verification_rule_approved_additions(self) -> dict[str, dict[str, Any]]: ...

    def read_glossary_bundle(self) -> dict[str, Any]: ...

    def list_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[PolicyChapterRecord]: ...

    def get_chapter_by_slug(
        self,
        slug: str,
        as_of: date,
        jurisdiction: str,
        as_of_recorded: datetime | None = None,
    ) -> PolicyChapterRecord | None: ...

    def search_manual(
        self,
        query: str,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
        limit: int = 5,
    ) -> list[PolicyChapterRecord]: ...

    def resolve_parameters(
        self,
        jurisdiction: str,
        as_of: date,
        keys_and_dimensions: list[tuple[str, str]],
        as_of_recorded: datetime | None = None,
    ) -> dict[tuple[str, str], ParameterRecord]: ...

    def list_chapter_parameters(
        self,
        chapter_id: str,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]: ...

    def publish_chapter_revision(
        self,
        draft: ChapterRevisionDraft,
        parameter_drafts: list[ParameterRevisionDraft] | None = None,
    ) -> PolicyChapterRecord: ...

    def record_audit_event(
        self,
        workflow_role: WorkflowRole,
        jurisdiction: str,
        as_of_date: date,
        as_of_recorded: datetime,
        input_payload: dict[str, Any],
        decision_output: dict[str, Any],
        citations_used: list[str],
    ) -> str | None: ...

    def verify_audit_chain(self) -> AuditChainVerificationReport: ...


class PolicyRepository:
    """Bi-temporal PostgreSQL adapter using psycopg v3 and GiST range containment."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def axiom_policy_store(self) -> AxiomPolicyStoreProtocol:
        from policy_system.axiom_policy_store import PostgresAxiomPolicyStore

        return PostgresAxiomPolicyStore(self._conn)

    def list_published_axiom_rules(
        self, jurisdiction: str, as_of: date, as_of_recorded: datetime,
    ) -> list[AxiomRuleRecord]:
        from psycopg.rows import dict_row

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT rule_record
                FROM published_axiom_rules
                WHERE jurisdiction_code = ANY(%s)
                  AND effective_period @> %s::date
                  AND recorded_period @> %s::timestamptz
                ORDER BY program_code, rule_id, version
            """, (chain, as_of, as_of_recorded))
            return [
                AxiomRuleRecord.model_validate(row["rule_record"]) for row in cur.fetchall()
            ]

    def brand_store(self) -> PostgresBrandStore:
        from policy_system.branding import PostgresBrandStore

        return PostgresBrandStore(self._conn)

    def partner_store(self) -> PostgresPartnerStore:
        from policy_system.partners import PostgresPartnerStore

        return PostgresPartnerStore(self._conn)

    def document_verification_inventory(
        self, recorded_at: datetime,
    ) -> list[dict[str, Any]]:
        """Read every visible rule, without valid-time or recorded-time filtering."""
        from psycopg.rows import dict_row

        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT rule_id::text AS rule_id, rule_key, program, jurisdiction_code,
                       verification_purpose, case_stage,
                       lower(effective_period) AS effective_from,
                       upper(effective_period) AS effective_to,
                       effective_period::text AS effective_period,
                       recorded_period::text AS recorded_period,
                       recorded_period @> %s::timestamptz AS currently_recorded,
                       rule_definition, citation, source_quote, source_url, checked_date,
                       quote_sha256
                FROM document_verification_rules
                ORDER BY rule_id
            """, (recorded_at,))
            return list(cur.fetchall())

    def list_chapter_versions(self) -> list[PolicyChapterRecord]:
        from psycopg.rows import dict_row

        sql = """
        SELECT chapter_id::text AS chapter_id, slug, program, jurisdiction_code,
               citation, title, lower(effective_period) AS effective_from,
               upper(effective_period) AS effective_to, public_summary,
               practitioner_guide, verbatim_authority, source_url
        FROM policy_chapters
        WHERE recorded_period @> %s::timestamptz
        ORDER BY jurisdiction_code, slug, lower(effective_period)
        """
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (datetime.now(UTC),))
            return [PolicyChapterRecord(**row) for row in cur.fetchall()]

    def list_parameter_versions(self) -> list[ParameterRecord]:
        """Read all valid-time windows at the current recorded-time snapshot."""
        from psycopg.rows import dict_row

        sql = """
        SELECT p.param_id::text AS param_id, p.chapter_id::text AS chapter_id,
               p.jurisdiction_code, p.param_key, p.dimension, p.value_int, p.unit,
               lower(p.effective_period) AS effective_from,
               upper(p.effective_period) AS effective_to,
               p.citation, p.source_quote, p.source_url, p.checked_date, p.quote_sha256
        FROM parameters p
        JOIN policy_chapters c ON c.chapter_id = p.chapter_id
        WHERE p.recorded_period @> %s::timestamptz
          AND c.recorded_period @> %s::timestamptz
        ORDER BY p.jurisdiction_code, p.param_key, p.dimension, lower(p.effective_period)
        """
        now = datetime.now(UTC)
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (now, now))
            return [ParameterRecord(**row) for row in cur.fetchall()]

    def list_active_document_verification_rules(
        self, as_of: date,
    ) -> list[DocumentVerificationRuleRecord]:
        """Load a dated inventory once, rather than querying each coverage scope."""
        from psycopg.rows import dict_row

        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT rule_id::text AS rule_id, rule_key, program, jurisdiction_code,
                       verification_purpose, case_stage,
                       lower(effective_period) AS effective_from,
                       upper(effective_period) AS effective_to,
                       rule_definition, citation, source_quote, source_url, checked_date,
                       quote_sha256
                FROM document_verification_rules
                WHERE effective_period @> %s::date
                  AND recorded_period @> %s::timestamptz
                ORDER BY program, jurisdiction_code, rule_key
            """, (as_of, datetime.now(UTC)))
            return [DocumentVerificationRuleRecord(**row) for row in cur.fetchall()]

    def list_document_verification_rules(
        self,
        program: str,
        jurisdiction: str,
        as_of: date,
        verification_purpose: str | None = None,
        case_stage: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[DocumentVerificationRuleRecord]:
        from psycopg.rows import dict_row

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        recorded_ts = as_of_recorded or datetime.now(UTC)
        sql = """
        SELECT rule_id::text AS rule_id, rule_key, program, jurisdiction_code,
               verification_purpose, case_stage,
               lower(effective_period) AS effective_from,
               upper(effective_period) AS effective_to,
               rule_definition, citation, source_quote, source_url, checked_date,
               quote_sha256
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
        """
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                sql,
                (
                    program, chain, as_of, recorded_ts,
                    verification_purpose, verification_purpose,
                    case_stage, case_stage, chain,
                ),
            )
            return [
                DocumentVerificationRuleRecord(**row)
                for row in cur.fetchall()
            ]

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        from psycopg.rows import dict_row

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
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql)
            return [JurisdictionRecord(**row) for row in cur.fetchall()]

    def read_app_reference_data(self) -> AppReferenceData:
        from psycopg.rows import dict_row

        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT path, title, nav_label AS nav, description, related_paths AS related"
                " FROM ui_goal_sections ORDER BY sort_order"
            )
            goals = [dict(row) for row in cur.fetchall()]
            cur.execute("SELECT path, title, view FROM ui_staff_pages ORDER BY path")
            staff = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT href, title, group_title AS \"group\", audience, access, access_type,"
                " description, shared_into FROM ui_capability_cards ORDER BY sort_order"
            )
            cards = [dict(row) for row in cur.fetchall()]
            cur.execute("SELECT path, label FROM ui_workspace_nav ORDER BY sort_order")
            nav = [dict(row) for row in cur.fetchall()]
            cur.execute("SELECT jurisdiction_code FROM partner_certification_jurisdictions")
            partner = frozenset(str(row["jurisdiction_code"]) for row in cur.fetchall())
        return AppReferenceData(
            goal_sections=goals, staff_pages=staff, capability_cards=cards,
            workspace_nav=nav, partner_jurisdictions=partner,
        )

    def list_approved_source_hosts(self) -> frozenset[str]:
        with self._conn.cursor() as cur:
            cur.execute("SELECT host FROM approved_source_hosts")
            return frozenset(str(row[0]) for row in cur.fetchall())

    def list_verification_rule_approved_additions(self) -> dict[str, dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT rule_id::text, additions FROM verification_rule_approved_additions"
            )
            return {str(row[0]): dict(row[1]) for row in cur.fetchall()}

    def read_glossary_bundle(self) -> dict[str, Any]:
        from psycopg.rows import dict_row

        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT key, value FROM glossary_metadata")
            metadata = {row["key"]: row["value"] for row in cur.fetchall()}
            cur.execute(
                "SELECT jurisdiction_code, parent_code, select_label, level"
                " FROM glossary_jurisdictions ORDER BY sort_order"
            )
            jurisdictions = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT entry_id, jurisdiction_code, term, resident_plain_term,"
                " resident_definition, resident_example, not_used_in, replaces_entry_id"
                " FROM glossary_entries ORDER BY sort_order"
            )
            entries = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT entry_id, citation, url FROM glossary_bindings ORDER BY sort_order"
            )
            bindings = [dict(row) for row in cur.fetchall()]
        projection = metadata.pop("projection_sha256", None)
        return {
            "metadata": metadata, "jurisdictions": jurisdictions, "entries": entries,
            "bindings": bindings, "projection_sha256": projection,
        }

    def jurisdiction_chain(self, code: str) -> list[str]:
        from psycopg.rows import dict_row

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
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (code,))
            return [str(r["code"]) for r in cur.fetchall()]

    def list_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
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
            c.source_url
        FROM policy_chapters c
        WHERE c.jurisdiction_code = ANY(%s::text[])
          AND c.effective_period @> %s::date
          AND c.recorded_period @> %s::timestamptz
          AND (%s::text IS NULL OR c.program = %s::text)
        ORDER BY
            array_position(%s::text[], c.jurisdiction_code) ASC,
            c.program ASC,
            c.slug ASC;
        """
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (chain, as_of, recorded_ts, program, program, chain))
            return [PolicyChapterRecord(**row) for row in cur.fetchall()]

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
        with self._conn.cursor(row_factory=dict_row) as cur:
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
    ) -> dict[tuple[str, str], ParameterRecord]:
        from psycopg.rows import dict_row

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain or not keys_and_dimensions:
            return {}
        recorded_ts = as_of_recorded or datetime.now(UTC)
        wanted_keys = sorted({k for k, _ in keys_and_dimensions})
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
          AND p.effective_period @> %s::date
          AND p.recorded_period @> %s::timestamptz
          AND c.recorded_period @> %s::timestamptz
        ORDER BY
            p.param_key ASC,
            p.dimension ASC,
            array_position(%s::text[], p.jurisdiction_code) ASC;
        """
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (chain, wanted_keys, as_of, recorded_ts, recorded_ts, chain))
            rows = [ParameterRecord(**row) for row in cur.fetchall()]
        wanted = set(keys_and_dimensions)
        return {(r.param_key, r.dimension): r for r in rows if (r.param_key, r.dimension) in wanted}

    def list_chapter_parameters(
        self,
        chapter_id: str,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        from psycopg.rows import dict_row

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
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, (chapter_id, as_of, recorded_ts))
            return [ParameterRecord(**row) for row in cur.fetchall()]

    def publish_chapter_revision(
        self,
        draft: ChapterRevisionDraft,
        parameter_drafts: list[ParameterRevisionDraft] | None = None,
    ) -> PolicyChapterRecord:
        from psycopg.rows import dict_row

        if draft.effective_to is not None and draft.effective_to <= draft.effective_from:
            raise ValueError("The rule end date must be after its start date.")
        candidates = parameter_drafts or []
        candidate_pairs: set[tuple[str, str]] = set()
        for candidate in candidates:
            pair = (candidate.param_key, candidate.dimension)
            if pair in candidate_pairs:
                raise ValueError(f"Duplicate parameter candidate: {pair[0]} ({pair[1]}).")
            candidate_pairs.add(pair)
            if (
                candidate.jurisdiction_code != draft.jurisdiction_code
                or candidate.effective_from != draft.effective_from
                or candidate.effective_to != draft.effective_to
            ):
                raise ValueError(
                    "Parameter candidates must match the rule revision jurisdiction and dates."
                )

        new_id = str(uuid.uuid4())
        close_sql = """
        UPDATE policy_chapters
        SET recorded_period = tstzrange(lower(recorded_period), %s::timestamptz, '[)')
        WHERE slug = %s
          AND jurisdiction_code = %s
          AND effective_period && %s::daterange
          AND upper_inf(recorded_period)
        RETURNING
            chapter_id::text AS old_chapter_id, slug, program, jurisdiction_code,
            citation, title, lower(effective_period) AS effective_from,
            upper(effective_period) AS effective_to, public_summary, practitioner_guide,
            verbatim_authority, source_url;
        """
        close_params_sql = """
        UPDATE parameters
        SET recorded_period = tstzrange(lower(recorded_period), %s::timestamptz, '[)')
        WHERE chapter_id = %s::uuid
          AND upper_inf(recorded_period)
        RETURNING
            jurisdiction_code, param_key, dimension, value_int, unit,
            citation, source_quote, source_url, checked_date, quote_sha256,
            lower(effective_period) AS effective_from,
            upper(effective_period) AS effective_to;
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
        insert_param_sql = """
        INSERT INTO parameters (
            chapter_id, jurisdiction_code, param_key, dimension, value_int, unit,
            citation, source_quote, source_url, checked_date, quote_sha256,
            effective_period, recorded_period
        ) VALUES (
            %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
            %s::daterange, tstzrange(%s::timestamptz, NULL, '[)')
        );
        """

        def intersect(
            left_start: date,
            left_end: date | None,
            right_start: date,
            right_end: date | None,
        ) -> tuple[date, date | None] | None:
            start = max(left_start, right_start)
            ends = [end for end in (left_end, right_end) if end is not None]
            end = min(ends) if ends else None
            return (start, end) if end is None or start < end else None

        def range_literal(start: date, end: date | None) -> str:
            return f"[{start.isoformat()},{end.isoformat() if end else ''})"

        def insert_chapter(
            cur: Any,
            chapter_id: str,
            source: dict[str, Any],
            start: date,
            end: date | None,
        ) -> dict[str, Any]:
            cur.execute(
                insert_sql,
                (
                    chapter_id,
                    source["slug"],
                    source["program"],
                    source["jurisdiction_code"],
                    source["citation"],
                    source["title"],
                    range_literal(start, end),
                    now_utc,
                    source["public_summary"],
                    source["practitioner_guide"],
                    source["verbatim_authority"],
                    source["source_url"],
                ),
            )
            row = cur.fetchone()
            assert row is not None
            return cast(dict[str, Any], row)

        def insert_parameter(
            cur: Any,
            chapter_id: str,
            parameter: dict[str, Any],
            start: date,
            end: date | None,
        ) -> None:
            cur.execute(
                insert_param_sql,
                (
                    chapter_id,
                    parameter["jurisdiction_code"],
                    parameter["param_key"],
                    parameter["dimension"],
                    parameter["value_int"],
                    parameter["unit"],
                    parameter["citation"],
                    parameter["source_quote"],
                    parameter["source_url"],
                    parameter["checked_date"],
                    parameter["quote_sha256"],
                    range_literal(start, end),
                    now_utc,
                ),
            )

        with self._conn.transaction(), self._conn.cursor(row_factory=dict_row) as cur:
            # Serialize revisions of the same rule. The exclusion constraints remain
            # the final guard against overlaps between distinct rules.
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{draft.jurisdiction_code}:{draft.slug}",),
            )
            # Sample the transaction time only after serialization. A concurrent
            # publisher may have committed while this transaction waited on the lock.
            cur.execute("SELECT clock_timestamp() AS recorded_at")
            timestamp_row = cur.fetchone()
            if timestamp_row is None:
                raise RuntimeError("The database returned no publication timestamp.")
            now_utc = timestamp_row["recorded_at"]
            cur.execute(
                close_sql,
                (
                    now_utc,
                    draft.slug,
                    draft.jurisdiction_code,
                    range_literal(draft.effective_from, draft.effective_to),
                ),
            )
            closed = cur.fetchall()
            for row in closed:
                cur.execute(
                    close_params_sql, (now_utc, row["old_chapter_id"]),
                )
                row["closed_parameters"] = cur.fetchall()

            for old in closed:
                effective_from = old["effective_from"]
                effective_to = old["effective_to"]
                changed = intersect(
                    effective_from, effective_to, draft.effective_from, draft.effective_to
                )
                if changed is None:
                    continue
                fragments = [
                    (effective_from, changed[0]),
                    (changed[1], effective_to),
                ]
                for fragment_start, fragment_end in fragments:
                    if fragment_start is None or (
                        fragment_end is not None and fragment_start >= fragment_end
                    ):
                        continue
                    fragment_id = str(uuid.uuid4())
                    insert_chapter(cur, fragment_id, old, fragment_start, fragment_end)
                    for parameter in old["closed_parameters"]:
                        parameter_range = intersect(
                            parameter["effective_from"],
                            parameter["effective_to"],
                            fragment_start,
                            fragment_end,
                        )
                        if parameter_range is not None:
                            insert_parameter(
                                cur,
                                fragment_id,
                                parameter,
                                parameter_range[0],
                                parameter_range[1],
                            )

            new_source = {
                "slug": draft.slug,
                "program": draft.program,
                "jurisdiction_code": draft.jurisdiction_code,
                "citation": draft.citation,
                "title": draft.title,
                "public_summary": draft.public_summary,
                "practitioner_guide": draft.practitioner_guide,
                "verbatim_authority": draft.verbatim_authority,
                "source_url": draft.source_url,
            }
            created_row = insert_chapter(
                cur, new_id, new_source, draft.effective_from, draft.effective_to,
            )
            for old in closed:
                for parameter in old["closed_parameters"]:
                    if (
                        parameter["param_key"],
                        parameter["dimension"],
                    ) in candidate_pairs:
                        continue
                    overlap = intersect(
                        parameter["effective_from"],
                        parameter["effective_to"],
                        max(old["effective_from"], draft.effective_from),
                        min(
                            [end for end in (old["effective_to"], draft.effective_to)
                             if end is not None],
                            default=None,
                        ),
                    )
                    if overlap is not None:
                        insert_parameter(cur, new_id, parameter, overlap[0], overlap[1])

            for parameter in candidates:
                insert_parameter(
                    cur,
                    new_id,
                    {
                        "jurisdiction_code": parameter.jurisdiction_code,
                        "param_key": parameter.param_key,
                        "dimension": parameter.dimension,
                        "value_int": parameter.value_int,
                        "unit": parameter.unit,
                        "citation": parameter.citation,
                        "source_quote": parameter.source_quote,
                        "source_url": parameter.source_url,
                        "checked_date": date.today(),
                        "quote_sha256": compute_sha256_hex(parameter.source_quote),
                    },
                    parameter.effective_from,
                    parameter.effective_to,
                )
            return PolicyChapterRecord(**created_row)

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

        from psycopg.rows import dict_row

        sql = """
        WITH previous AS (
            SELECT
                COALESCE(MAX(sequence_id), 0) + 1 AS sequence_id,
                COALESCE(
                    (SELECT event_sha256 FROM audit_events ORDER BY sequence_id DESC LIMIT 1),
                    repeat('0', 64)
                ) AS previous_hash
            FROM audit_events
        ),
        hashed AS (
            SELECT
                sequence_id,
                previous_hash,
                encode(
                    digest(
                        sequence_id::text || '|' || previous_hash || '|' ||
                        %s::text || '|' || %s::text || '|' || %s::text || '|' ||
                        to_char(
                            %s::timestamptz AT TIME ZONE 'UTC',
                            'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                        ) || '|' || %s::jsonb::text || '|' ||
                        %s::jsonb::text || '|' || %s::text[],
                        'sha256'
                    ),
                    'hex'
                ) AS event_hash
            FROM previous
        )
        INSERT INTO audit_events (
            sequence_id, prev_event_sha256, event_sha256,
            workflow_role, jurisdiction_code, as_of_date, as_of_recorded,
            input_payload, decision_output, citations_used
        )
        SELECT
            hashed.sequence_id, hashed.previous_hash, hashed.event_hash,
            %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::text[]
        FROM hashed
        RETURNING event_id::text AS event_id;
        """
        with self._conn.transaction():
            with self._conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (731_041_227,))
                payload_input = json.dumps(input_payload, sort_keys=True, default=str)
                payload_output = json.dumps(decision_output, sort_keys=True, default=str)
                cur.execute(
                    sql,
                    (
                        workflow_role,
                        jurisdiction,
                        as_of_date,
                        as_of_recorded,
                        payload_input,
                        payload_output,
                        citations_used,
                        workflow_role,
                        jurisdiction,
                        as_of_date,
                        as_of_recorded,
                        payload_input,
                        payload_output,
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
            encode(
                digest(
                    sequence_id::text || '|' || prev_event_sha256 || '|' ||
                    workflow_role || '|' || jurisdiction_code || '|' ||
                    as_of_date::text || '|' ||
                    to_char(
                        as_of_recorded AT TIME ZONE 'UTC',
                        'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                    ) || '|' ||
                    input_payload::text || '|' || decision_output::text || '|' ||
                    citations_used::text[],
                    'sha256'
                ),
                'hex'
            ) AS expected_sha256
        FROM audit_events
        ORDER BY sequence_id ASC;
        """
        checked = 0
        previous = "0" * 64
        try:
            with self._conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql)
                for row in cur.fetchall():
                    checked += 1
                    sequence_id = int(row["sequence_id"])
                    if (
                        sequence_id != checked
                        or row["prev_event_sha256"] != previous
                        or row["event_sha256"] != row["expected_sha256"]
                    ):
                        return AuditChainVerificationReport(
                            valid=False,
                            checked_events=checked,
                            first_broken_sequence_id=sequence_id,
                            detail=f"Audit hash chain verification failed at event {sequence_id}.",
                        )
                    previous = str(row["event_sha256"])
        except Exception as exc:
            if getattr(exc, "sqlstate", None) in {"42703", "42P01"}:
                raise RuntimeError(
                    "Audit hash-chain migration is required before verification is available."
                ) from exc
            raise
        return AuditChainVerificationReport(
            valid=True,
            checked_events=checked,
            detail=f"Verified {checked} append-only audit events.",
        )
