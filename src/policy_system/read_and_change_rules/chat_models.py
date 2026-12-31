from __future__ import annotations

import math
import re
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonRoster
from policy_system.decide_eligibility.rules.jurisdiction_calendar import (
    a_year_before,
    today_in_requested_jurisdiction,
)
from policy_system.decide_eligibility.verification.z3_session import (
    RemainingUnknownField,
    Z3ProofVerificationResult,
)
from policy_system.stored_records.repository import (
    ParameterRecord,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
)
from policy_system.stored_records.repository_models import active_parameters_by_chapter

if TYPE_CHECKING:
    from policy_system.connect_software.http_api import (
        AudienceLens,
    )
else:
    AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]


# "ssn", then an optional ":", "=" or "#", then nine digits. The separator and the space after it
# sit in one optional group, so no two space runs can trade characters while matching.
_SSN_PATTERN = re.compile(r"(?:\b\d{3}-\d{2}-\d{4}\b|\bssn\s*(?:[:=#]\s*)?\d{9}\b)", re.IGNORECASE)
_DOLLAR_PATTERN = re.compile(r"\$([0-9][0-9,]*(?:\.[0-9]{1,2})?)")
_PERCENT_PATTERN = re.compile(r"\b(\d+(?:\.\d+)?)%")
_CITE_TAG_PATTERN = re.compile(r"\[cite:([a-z0-9-]+)\]")

# Grammatical English function words only; zero domain/topic keyword lists.
_FUNCTION_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "get",
        "gets",
        "getting",
        "got",
        "had",
        "has",
        "have",
        "having",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "make",
        "makes",
        "may",
        "might",
        "more",
        "much",
        "many",
        "must",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "out",
        "over",
        "per",
        "shall",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "under",
        "up",
        "us",
        "use",
        "used",
        "using",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "whether",
        "which",
        "while",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "within",
        "without",
        "would",
        "you",
        "your",
    }
)


def _normalize_stem(token: str) -> str:
    """Morphological suffix normalization without domain-specific word lists."""
    t = token.lower().strip()
    if len(t) <= 3 or t.isdigit():
        return t
    if t.endswith("children") and len(t) >= 8:
        return t[:-3]
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith("ing") and len(t) > 5:
        base = t[:-3]
        if len(base) >= 3 and base[-1] == base[-2]:
            base = base[:-1]
        return base
    if t.endswith("tion") and len(t) > 6:
        return t[:-4] + "t"
    if t.endswith("ed") and len(t) > 4:
        return t[:-2]
    if t.endswith("es") and len(t) > 4 and not t.endswith(("ses", "xes", "zes")):
        return t[:-1]
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]
    return t


def _tokenize_content_stems(text: str) -> list[str]:
    stems: list[str] = []
    for raw in re.split(r"\W+", text.lower()):
        if len(raw) < 3 or raw.isdigit() or raw in _FUNCTION_WORDS:
            continue
        stems.append(_normalize_stem(raw))
    return stems


def _chapter_corpus_text(
    ch: PolicyChapterRecord,
    params: list[ParameterRecord] | None = None,
) -> str:
    parts = [
        ch.slug.replace("-", " "),
        ch.program,
        ch.citation,
        ch.title,
        ch.public_summary,
        ch.practitioner_guide,
        ch.verbatim_authority,
    ]
    if params:
        for p in params:
            parts.append(p.param_key.replace("_", " "))
            parts.append(p.source_quote)
    return " ".join(parts)


def _build_corpus_index(
    repo: PolicyRepositoryProtocol,
    as_of: date,
    jurisdiction: str,
) -> tuple[list[PolicyChapterRecord], dict[str, set[str]], dict[str, int]]:
    """
    Builds an in-memory inverted stem index and document-frequency map directly over
    the active stored policy_chapters and parameters.source_quote corpus.
    """
    chapters = repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)
    by_chapter = active_parameters_by_chapter(repo, as_of)
    chapter_stems: dict[str, set[str]] = {}
    doc_freq: dict[str, int] = {}
    for ch in chapters:
        params = by_chapter.get(ch.chapter_id, [])
        stems = set(_tokenize_content_stems(_chapter_corpus_text(ch, params)))
        chapter_stems[ch.slug] = stems
        for st in stems:
            doc_freq[st] = doc_freq.get(st, 0) + 1
    return chapters, chapter_stems, doc_freq


def _stem_in_corpus(stem: str, doc_freq: dict[str, int]) -> bool:
    if stem in doc_freq:
        return True
    if len(stem) >= 5:
        prefix = stem[:5]
        return any(
            c_stem.startswith(prefix) or stem.startswith(c_stem[:5])
            for c_stem in doc_freq
            if len(c_stem) >= 5
        )
    return False


def _stem_matches_chapter(stem: str, ch_stems: set[str]) -> bool:
    if stem in ch_stems:
        return True
    if len(stem) >= 5:
        prefix = stem[:5]
        return any(
            cs.startswith(prefix) or stem.startswith(cs[:5])
            for cs in ch_stems
            if len(cs) >= 5
        )
    return False


def rank_chapters_over_stored_rules(
    repo: PolicyRepositoryProtocol,
    query: str,
    as_of: date,
    jurisdiction: str,
    program: str | None = None,
    limit: int = 5,
) -> tuple[list[PolicyChapterRecord], list[str]]:
    """
    Ranks active chapters by IDF-weighted stem overlap over stored rule text and returns
    both the top-ranked chapters and any query content stems absent from the entire corpus.
    """
    chapters, chapter_stems, doc_freq = _build_corpus_index(repo, as_of, jurisdiction)
    if program is not None:
        chapters = [c for c in chapters if c.program == program]
    q_stems = _tokenize_content_stems(query)
    uncovered = [st for st in q_stems if not _stem_in_corpus(st, doc_freq)]
    if not q_stems or not chapters:
        return [], uncovered

    n_docs = max(1, len(chapter_stems))
    chain = repo.jurisdiction_chain(jurisdiction)
    scored: list[tuple[float, int, PolicyChapterRecord]] = []
    for ch in chapters:
        c_stems = chapter_stems.get(ch.slug, set())
        score = 0.0
        for st in q_stems:
            if _stem_matches_chapter(st, c_stems):
                df = doc_freq.get(st, 1)
                idf = math.log((n_docs + 1.0) / (df + 0.5)) + 1.0
                score += idf
        if score > 0.0:
            jur_rank = -chain.index(ch.jurisdiction_code) if ch.jurisdiction_code in chain else -99
            scored.append((score, jur_rank, ch))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:limit]], uncovered


def detect_unanswered_clauses(
    repo: PolicyRepositoryProtocol,
    message: str,
    as_of: date,
    jurisdiction: str,
) -> list[str]:
    parts = re.split(
        r"(?:,\s*and\s+|\band\s+(?=can\b|does\b|do\b|is\b|are\b|whether\b)|;|\?)",
        message,
        flags=re.IGNORECASE,
    )
    cleaned_clauses = [p.strip(" ,.?!") for p in parts if p and len(p.strip(" ,.?!")) >= 8]
    if len(cleaned_clauses) <= 1:
        return []
    _, _, doc_freq = _build_corpus_index(repo, as_of, jurisdiction)
    gaps: list[str] = []
    for clause in cleaned_clauses:
        stems = _tokenize_content_stems(clause)
        if not stems:
            continue
        if any(not _stem_in_corpus(st, doc_freq) for st in stems):
            gaps.append(clause)
    return gaps


def find_nearest_background_chapters(
    repo: PolicyRepositoryProtocol,
    message: str,
    as_of: date,
    jurisdiction: str,
) -> list[PolicyChapterRecord]:
    """
    Finds the closest background chapters strictly by IDF search over stored rule text
    using whatever query terms DO appear in the corpus (with zero hardcoded topic lists).
    """
    ranked, _ = rank_chapters_over_stored_rules(
        repo=repo,
        query=message,
        as_of=as_of,
        jurisdiction=jurisdiction,
        limit=2,
    )
    if ranked:
        return ranked
    return repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)[:2]


def _fmt_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    if rem == 0:
        return f"{sign}${dollars:,}"
    return f"{sign}${dollars:,}.{rem:02d}"


def _fmt_cents_two_dec(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def _parse_dollar_to_cents(num_str: str) -> int:
    cleaned = num_str.replace(",", "").strip()
    if "." in cleaned:
        whole_s, frac_s = cleaned.split(".", 1)
        frac_s = (frac_s + "00")[:2]
        return int(whole_s) * 100 + int(frac_s)
    return int(cleaned) * 100


def _short_citation_badge(citation: str) -> str:
    head = citation.split("&")[0].split(",")[0].strip()
    return head[:28] if len(head) <= 28 else head[:25].rstrip() + "..."


def _authority_tier_label(jur_code: str) -> str:
    if jur_code == "us":
        return "Federal rule"
    if jur_code in ("phl", "nyc"):
        return "Municipal rule"
    if jur_code == "pr":
        return "Territory rule"
    return "State rule"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


ModelProviderName = Literal["ollama", "anthropic", "gemini", "openai"]


class ChatProviderOption(BaseModel):
    provider: ModelProviderName
    label: str
    is_local: bool
    configured: bool
    available: bool
    models: list[str] = Field(default_factory=list)
    detail: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    history: list[ChatMessage] = Field(default_factory=list)
    jurisdiction: str = "pa"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    compare_as_of_date: date | None = None
    audience: AudienceLens = "caseworker"
    program: str | None = None
    members: PersonRoster | None = None
    case: DwellingAndCaseFacts | None = None
    session_id: str | None = None
    require_llm: bool = False
    # "none" answers from stored rules only. Any other provider is used only for this request
    # and never replaced by another one. Anthropic, Gemini and OpenAI are outside companies:
    # the question, recent history and attached results go to them only with
    # external_provider_consent set for this request.
    provider: Literal["none", "ollama", "anthropic", "gemini", "openai"] = "none"
    model: str | None = Field(default=None, max_length=200)
    external_provider_consent: bool = False


class CitedSourceItem(BaseModel):
    slug: str
    program: str
    jurisdiction_code: str
    authority_label: str
    citation: str
    short_badge: str
    title: str
    effective_from: date
    effective_to: date | None = None
    verbatim_authority: str
    verbatim_sha256: str
    public_summary: str
    practitioner_guide: str | None = None
    source_url: str
    # True when every stored figure's quote holds its figure; None when there is no figure.
    quote_check_passed: bool | None = None
    parameters: list[ParameterRecord] = Field(default_factory=list)
    prior_parameters: list[ParameterRecord] = Field(default_factory=list)
    is_background_only: bool = False
    # Yearly figures here that hold an earlier year's amount (rules/figure_years.py).
    figure_year_notes: list[str] = Field(default_factory=list)


class ChatToolTrace(BaseModel):
    tool_name: str
    arguments: dict[str, Any]
    result_summary: str


class EntailmentCheckResult(BaseModel):
    passed: bool
    checked_figures: list[str] = Field(default_factory=list)
    checked_citations: list[str] = Field(default_factory=list)
    unverified_figures: list[str] = Field(default_factory=list)
    unverified_citations: list[str] = Field(default_factory=list)
    checked_claims: list[str] = Field(default_factory=list)
    unverified_claims: list[str] = Field(default_factory=list)
    quote_verified_parameters: int = 0
    quote_failed_parameters: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RuleStepTrace(BaseModel):
    program: str
    step: str
    label: str
    display_value: str
    amount_cents: int | None = None
    citation: str


class ChatTurnResponse(BaseModel):
    status: Literal["VERIFIED", "NO_VERIFIED_AUTHORITY", "ENTAILMENT_FAILED"]
    synthesis_mode: Literal["LLM_MCP_VERIFIED", "DETERMINISTIC_RULES_ONLY"]
    llm_provider: str | None = None
    status_line: str
    answer_paragraphs: list[str] = Field(default_factory=list)
    answer_plain_text: str = ""
    sources: list[CitedSourceItem] = Field(default_factory=list)
    nearest_background_sources: list[CitedSourceItem] = Field(default_factory=list)
    unanswered_parts: list[str] = Field(default_factory=list)
    rule_steps: list[RuleStepTrace] = Field(default_factory=list)
    evaluation: Any | None = None
    tool_traces: list[ChatToolTrace] = Field(default_factory=list)
    entailment_check: EntailmentCheckResult
    z3_session_id: str | None = None
    remaining_unknowns: list[RemainingUnknownField] = Field(default_factory=list)
    z3_proof_verification: Z3ProofVerificationResult | None = None
    audit_event_id: str | None = None
    governance_notice: str = (
        "Advice only. You make the decision. Don't type Social Security numbers."
    )


class ChatProviderStatus(BaseModel):
    llm_configured: bool
    active_provider: str | None = None
    active_model: str | None = None
    default_claude_model: str = "claude-sonnet-5-5"
    supported_providers: list[str] = Field(
        default_factory=lambda: ["ollama", "anthropic", "gemini", "openai"]
    )
    providers: list[ChatProviderOption] = Field(default_factory=list)
    mcp_tools: list[str] = Field(
        default_factory=lambda: [
            "search_living_policy_manual",
            "read_policy_chapter",
            "evaluate_household_programs",
            "audit_pre_issuance_qc",
            "convert_pay_to_monthly_cents",
        ]
    )
    entailment_guard_enabled: bool = True
    ssn_input_blocker_enabled: bool = True


class RuleSuggestionItem(BaseModel):
    slug: str
    program: str
    jurisdiction_code: str
    citation: str
    short_badge: str
    title: str


class TermHelpItem(BaseModel):
    term: str
    title: str
    plain_definition: str
    citation: str
    slug: str


class RuleMapRequest(BaseModel):
    program: str = "SNAP"
    jurisdiction: str = "pa"
    as_of_date: date = Field(default_factory=today_in_requested_jurisdiction)
    # With no date to compare against, the map compares the same day a year earlier.
    compare_as_of_date: date | None = Field(
        default_factory=lambda fields: a_year_before(
            fields.get("as_of_date") or today_in_requested_jurisdiction(fields)
        )
    )
    members: PersonRoster
    case: DwellingAndCaseFacts


class RuleMapNode(BaseModel):
    node_id: str
    short_label: str
    title: str
    value_display: str
    compare_value_display: str | None = None
    diff_note: str
    coded_formula: str
    reads_from: str
    citation: str
    # The quote of the stored figure this step reads; None for a step that reads no figure.
    verbatim_quote: str | None = None
    # True when that quote holds the figure, False when it does not, None when there is none.
    quote_check_passed: bool | None = None
    # Set when the figure is a yearly one that holds an earlier year's amount.
    figure_year_note: str | None = None
    effective_dates: str
    source_url: str
    col: int
    row: int


class RuleMapEdge(BaseModel):
    from_id: str
    to_id: str


class RuleMapResponse(BaseModel):
    program: str
    jurisdiction: str
    jurisdiction_chain: list[str]
    as_of_date: date
    compare_as_of_date: date | None = None
    is_past_version: bool = False
    latest_effective_from: date | None = None
    headline_status: str
    headline_benefit_display: str
    compare_benefit_display: str | None = None
    nodes: list[RuleMapNode] = Field(default_factory=list)
    edges: list[RuleMapEdge] = Field(default_factory=list)
    snap_cliff_summary: str | None = None
    snap_denial_unsat_core: list[str] = Field(default_factory=list)


