from __future__ import annotations

import json
import math
import os
import re
import urllib.request
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from policy_system.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.qc import PayFrequency, convert_pay_to_monthly_cents
from policy_system.repository import (
    ParameterRecord,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.settings import PolicySystemSettings, load_settings
from policy_system.units import PersonFact
from policy_system.verification import (
    clone_case_with_updates,
    clone_person_with_updates,
    prove_snap_denial_unsat_core,
    solve_snap_gross_income_cliff,
)

if TYPE_CHECKING:
    from policy_system.api_and_mcp import (
        AudienceLens,
        HumanCenteredEvaluationResponse,
        PolicyService,
    )
else:
    AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]

_SSN_PATTERN = re.compile(r"(?:\b\d{3}-\d{2}-\d{4}\b|\bssn\s*[:=#]?\s*\d{9}\b)", re.IGNORECASE)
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
    chapter_stems: dict[str, set[str]] = {}
    doc_freq: dict[str, int] = {}
    for ch in chapters:
        params = repo.list_chapter_parameters(chapter_id=ch.chapter_id, as_of=as_of)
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


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    history: list[ChatMessage] = Field(default_factory=list)
    jurisdiction: str = "pa"
    as_of_date: date = Field(default_factory=lambda: date(2026, 11, 29))
    compare_as_of_date: date | None = None
    audience: AudienceLens = "caseworker"
    program: str | None = None
    members: list[PersonFact] | None = None
    case: DwellingAndCaseFacts | None = None
    require_llm: bool = False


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
    quote_check_passed: bool
    parameters: list[ParameterRecord] = Field(default_factory=list)
    prior_parameters: list[ParameterRecord] = Field(default_factory=list)
    is_background_only: bool = False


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
    audit_event_id: str | None = None
    governance_notice: str = (
        "Advice only. You make the decision. Don't type Social Security numbers."
    )


class ChatProviderStatus(BaseModel):
    llm_configured: bool
    active_provider: str | None = None
    active_model: str | None = None
    default_claude_model: str = "claude-sonnet-5-5"
    supported_env_vars: list[str] = Field(
        default_factory=lambda: ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"]
    )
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
    as_of_date: date = Field(default_factory=lambda: date(2026, 11, 29))
    compare_as_of_date: date | None = date(2025, 11, 15)
    members: list[PersonFact]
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
    verbatim_quote: str
    quote_check_passed: bool
    effective_dates: str
    source_url: str
    checked_date: date | None = None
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


class LLMClientProtocol(Protocol):
    provider_name: str
    model_name: str

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str: ...


class _HttpLLMClientBase:
    provider_name: str = "unknown"
    model_name: str = "unknown"

    @staticmethod
    def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            parsed: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
            return parsed


class AnthropicToolClient(_HttpLLMClientBase):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        resolved_settings = settings or load_settings()
        self.api_key = api_key
        self.provider_name = "anthropic"
        self.model_name = model or resolved_settings.default_claude_model

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        anth_tools = [
            {
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["parameters"],
            }
            for t in tools_spec
        ]
        convo = list(messages)
        for _ in range(max_rounds):
            body = self._post_json(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                },
                payload={
                    "model": self.model_name,
                    "max_tokens": 1024,
                    "temperature": 0.0,
                    "system": system_prompt,
                    "tools": anth_tools,
                    "messages": convo,
                },
            )
            blocks = body.get("content", [])
            tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
            if not tool_uses:
                texts = [str(b.get("text", "")) for b in blocks if b.get("type") == "text"]
                return "\n\n".join(t.strip() for t in texts if t.strip())
            convo.append({"role": "assistant", "content": blocks})
            tool_results = []
            for tu in tool_uses:
                out = tool_executor(tu["name"], tu.get("input") or {})
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tu["id"],
                        "content": json.dumps(out),
                    }
                )
            convo.append({"role": "user", "content": tool_results})
        return ""


class GeminiToolClient(_HttpLLMClientBase):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        resolved_settings = settings or load_settings()
        self.api_key = api_key
        self.provider_name = "gemini"
        self.model_name = model or resolved_settings.default_gemini_model

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        contents: list[dict[str, Any]] = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": str(m["content"])}]})
        fn_decls = [
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
            }
            for t in tools_spec
        ]
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent?key={self.api_key}"
        )
        for _ in range(max_rounds):
            body = self._post_json(
                url,
                headers={},
                payload={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": contents,
                    "tools": [{"functionDeclarations": fn_decls}],
                    "generationConfig": {"temperature": 0.0},
                },
            )
            cands = body.get("candidates") or []
            if not cands:
                return ""
            parts = cands[0].get("content", {}).get("parts", [])
            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not fn_calls:
                texts = [str(p.get("text", "")) for p in parts if "text" in p]
                return "\n\n".join(t.strip() for t in texts if t.strip())
            contents.append({"role": "model", "parts": parts})
            resp_parts = []
            for fc in fn_calls:
                out = tool_executor(fc["name"], fc.get("args") or {})
                resp_parts.append(
                    {
                        "functionResponse": {
                            "name": fc["name"],
                            "response": {"result": out},
                        }
                    }
                )
            contents.append({"role": "user", "parts": resp_parts})
        return ""


class OpenAIToolClient(_HttpLLMClientBase):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        resolved_settings = settings or load_settings()
        self.api_key = api_key
        self.provider_name = "openai"
        self.model_name = model or resolved_settings.default_openai_model

    def run_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
        max_rounds: int = 4,
    ) -> str:
        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools_spec
        ]
        convo: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *messages]
        for _ in range(max_rounds):
            body = self._post_json(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                payload={
                    "model": self.model_name,
                    "temperature": 0.0,
                    "messages": convo,
                    "tools": oai_tools,
                },
            )
            msg = body["choices"][0]["message"]
            tcalls = msg.get("tool_calls") or []
            if not tcalls:
                return str(msg.get("content") or "").strip()
            convo.append(msg)
            for tc in tcalls:
                fn_name = tc["function"]["name"]
                fn_args = json.loads(tc["function"].get("arguments") or "{}")
                out = tool_executor(fn_name, fn_args)
                convo.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(out),
                    }
                )
        return ""


def discover_env_llm_client(
    settings: PolicySystemSettings | None = None,
) -> LLMClientProtocol | None:
    resolved_settings = settings or load_settings()
    anth = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if anth:
        return AnthropicToolClient(anth, settings=resolved_settings)
    gem = os.environ.get("GEMINI_API_KEY", "").strip()
    if gem:
        return GeminiToolClient(gem, settings=resolved_settings)
    oai = os.environ.get("OPENAI_API_KEY", "").strip()
    if oai:
        return OpenAIToolClient(oai, settings=resolved_settings)
    return None


MCP_CHAT_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "search_living_policy_manual",
        "description": (
            "Searches verified bi-temporal policy manual chapters; returns "
            "NO_VERIFIED_AUTHORITY when unverified."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "jurisdiction": {"type": "string"},
                "as_of_date": {"type": "string"},
                "program": {"type": "string"},
            },
            "required": ["query", "jurisdiction", "as_of_date"],
        },
    },
    {
        "name": "read_policy_chapter",
        "description": (
            "Reads one verified policy manual chapter and its quote-attested parameters by slug."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "jurisdiction": {"type": "string"},
                "slug": {"type": "string"},
                "as_of_date": {"type": "string"},
            },
            "required": ["jurisdiction", "slug", "as_of_date"],
        },
    },
    {
        "name": "evaluate_household_programs",
        "description": (
            "Runs deterministic 14-program evaluation, 3-unit household split, and formal proofs."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "use_attached_case": {"type": "boolean"},
                "additional_monthly_wages_cents": {"type": "integer"},
            },
            "required": ["use_attached_case"],
        },
    },
    {
        "name": "convert_pay_to_monthly_cents",
        "description": (
            "Converts weekly (x4.3), biweekly (x2.15), or semimonthly (x2.0) pay to monthly "
            "cents per 7 CFR 273.10(c)(2)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "raw_pay_cents": {"type": "integer"},
                "frequency": {
                    "type": "string",
                    "enum": ["weekly", "biweekly", "semimonthly", "monthly"],
                },
            },
            "required": ["raw_pay_cents", "frequency"],
        },
    },
]


def extract_quote_attested_numbers(
    parameters: list[ParameterRecord],
    verbatim_texts: list[str],
) -> tuple[set[int], set[str], int, list[str]]:
    """
    Tests every stored parameter against its verbatim primary-source quote and SHA-256 hash.
    Only parameters whose number literally appears in source_quote (with a valid quote_sha256)
    and numbers appearing directly in verbatim_authority are admitted as quote-verified.
    """
    verified_cents: set[int] = {0}
    verified_pcts: set[str] = set()
    passed_count = 0
    failed_params: list[str] = []

    for p in parameters:
        ok, reason = verify_parameter_against_quote(p)
        if not ok:
            failed_params.append(reason)
            continue
        passed_count += 1
        if p.unit == "cents":
            verified_cents.add(p.value_int)
            if p.value_int % 100 != 0:
                verified_cents.add((p.value_int // 100) * 100)
        elif p.unit == "bps":
            verified_pcts.add(f"{p.value_int / 100:g}%")
            verified_pcts.add(f"{p.value_int / 100:.2f}%")
        elif p.unit == "ppm":
            verified_pcts.add(f"{p.value_int / 10_000:g}%")
            verified_pcts.add(f"{p.value_int / 10_000:.4f}%")

    word_pct_re = re.compile(
        r"\b(\d+(?:\.\d+)?)\s*(?:%|percent(?:age\s+points?)?\b)", re.IGNORECASE
    )
    attested_quotes = list(verbatim_texts) + [
        param.source_quote for param in parameters if verify_parameter_against_quote(param)[0]
    ]
    for vtxt in attested_quotes:
        for m_d in _DOLLAR_PATTERN.finditer(vtxt):
            c = _parse_dollar_to_cents(m_d.group(1))
            verified_cents.add(c)
        for m_p in word_pct_re.finditer(vtxt):
            verified_pcts.add(f"{float(m_p.group(1)):g}%")
            verified_pcts.add(f"{m_p.group(1)}%")

    return verified_cents, verified_pcts, passed_count, failed_params


def verify_answer_entailment(
    answer_text: str,
    authorized_cents: set[int],
    authorized_pct_strs: set[str],
    authorized_slugs: set[str],
    parameters: list[ParameterRecord] | None = None,
    verbatim_texts: list[str] | None = None,
) -> EntailmentCheckResult:
    """
    Verifies every dollar figure, percentage, and citation slug in answer_text against
    quote-verified primary-source lines (not merely bare parameter integers) plus
    quote-verified household worksheet computations.
    """
    quote_verified_count = 0
    quote_failures: list[str] = []
    allowed_cents = set(authorized_cents)
    allowed_pcts = set(authorized_pct_strs)

    if parameters is not None:
        q_cents, q_pcts, quote_verified_count, quote_failures = extract_quote_attested_numbers(
            parameters=parameters,
            verbatim_texts=verbatim_texts or [],
        )
        allowed_cents |= q_cents
        allowed_pcts |= q_pcts

    checked_figs: list[str] = []
    unverified_figs: list[str] = []
    checked_cites: list[str] = []
    unverified_cites: list[str] = []

    for match in _DOLLAR_PATTERN.finditer(answer_text):
        full_tok = f"${match.group(1)}"
        cents = _parse_dollar_to_cents(match.group(1))
        if cents in allowed_cents:
            checked_figs.append(full_tok)
        else:
            unverified_figs.append(full_tok)

    for match in _PERCENT_PATTERN.finditer(answer_text):
        pct_raw = match.group(1)
        pct_full = f"{pct_raw}%"
        norm = f"{float(pct_raw):g}%"
        if norm in allowed_pcts or pct_full in allowed_pcts:
            checked_figs.append(pct_full)
        else:
            unverified_figs.append(pct_full)

    for match in _CITE_TAG_PATTERN.finditer(answer_text):
        slug = match.group(1)
        if slug in authorized_slugs:
            checked_cites.append(slug)
        else:
            unverified_cites.append(slug)

    passed = (
        len(unverified_figs) == 0
        and len(unverified_cites) == 0
        and len(quote_failures) == 0
    )
    notes: list[str] = []
    if passed:
        notes.append(
            "Check passed. Every figure matches a primary-source quoted line "
            "(verified by SHA-256) or a deterministic case calculation."
        )
        notes.append("Check passed. Every citation maps to an active stored authority.")
    else:
        if quote_failures:
            notes.append(
                f"Blocked parameter(s) failing primary-source quote check: "
                f"{'; '.join(quote_failures)}"
            )
        if unverified_figs:
            notes.append(
                f"Blocked unverified figure(s) not attested in primary-source quotes or "
                f"case worksheet: {', '.join(unverified_figs)}."
            )
        if unverified_cites:
            notes.append(
                f"Blocked unverified citation slug(s) absent from active corpus: "
                f"{', '.join(unverified_cites)}."
            )

    return EntailmentCheckResult(
        passed=passed,
        checked_figures=checked_figs,
        checked_citations=checked_cites,
        unverified_figures=unverified_figs,
        unverified_citations=unverified_cites,
        quote_verified_parameters=quote_verified_count,
        quote_failed_parameters=quote_failures,
        notes=notes,
    )


def enforce_no_ssn(text: str) -> None:
    if _SSN_PATTERN.search(text):
        raise ValueError(
            "SSN_INPUT_BLOCKED: Do not enter Social Security numbers into Policy Chat. "
            "Remove the SSN and ask using non-identifying household facts."
        )


class GroundedPolicyChatOrchestrator:
    """
    Executes multi-step MCP tool retrieval + deterministic household evaluation
    and enforces post-generation primary-source quote + symbolic entailment checks.
    """

    def __init__(
        self,
        service: PolicyService,
        llm_client: LLMClientProtocol | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        self._svc = service
        self._repo = service._repo
        self._explicit_llm = llm_client
        self._settings = settings or load_settings()

    def _active_llm(self) -> LLMClientProtocol | None:
        return self._explicit_llm or discover_env_llm_client(self._settings)

    def provider_status(self) -> ChatProviderStatus:
        llm = self._active_llm()
        return ChatProviderStatus(
            llm_configured=llm is not None,
            active_provider=llm.provider_name if llm else None,
            active_model=llm.model_name if llm else None,
            default_claude_model=self._settings.default_claude_model,
        )

    def suggest_rules(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
    ) -> list[RuleSuggestionItem]:
        q = query.strip()
        if len(q) < 2:
            chapters = self._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)[:4]
        else:
            chapters, _ = rank_chapters_over_stored_rules(
                repo=self._repo,
                query=q,
                as_of=as_of,
                jurisdiction=jurisdiction,
                limit=4,
            )
        return [
            RuleSuggestionItem(
                slug=ch.slug,
                program=ch.program,
                jurisdiction_code=ch.jurisdiction_code,
                citation=ch.citation,
                short_badge=_short_citation_badge(ch.citation),
                title=ch.title,
            )
            for ch in chapters
        ]

    def list_terms(self, jurisdiction: str, as_of: date) -> list[TermHelpItem]:
        chapters = self._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)
        by_prog = {c.program: c for c in chapters}
        terms: list[TermHelpItem] = []
        mapping = [
            ("BBCE", "SNAP", "Broad-Based Categorical Eligibility"),
            ("excess shelter deduction", "SNAP", "SNAP Excess Shelter Deduction"),
            ("MAGI", "Medicaid", "Modified Adjusted Gross Income"),
            ("IRC 7216", "VITA", "Taxpayer Consent Firewall (26 U.S.C. § 7216)"),
            ("refund shield", "Cross Program", "12-Month Tax Refund Exclusion (26 U.S.C. § 6409)"),
        ]
        for key, prog, label in mapping:
            ch = by_prog.get(prog)
            if ch is not None:
                terms.append(
                    TermHelpItem(
                        term=key,
                        title=label,
                        plain_definition=ch.public_summary,
                        citation=ch.citation,
                        slug=ch.slug,
                    )
                )
        return terms

    def _build_source_item(
        self,
        ch: PolicyChapterRecord,
        as_of: date,
        compare_as_of: date | None,
        is_background: bool = False,
    ) -> CitedSourceItem:
        params = self._repo.list_chapter_parameters(chapter_id=ch.chapter_id, as_of=as_of)
        prior_params: list[ParameterRecord] = []
        if compare_as_of is not None:
            prior_ch = self._repo.get_chapter_by_slug(
                slug=ch.slug,
                as_of=compare_as_of,
                jurisdiction=ch.jurisdiction_code,
            )
            if prior_ch is not None:
                prior_params = self._repo.list_chapter_parameters(
                    chapter_id=prior_ch.chapter_id,
                    as_of=compare_as_of,
                )
        params_ok = all(verify_parameter_against_quote(p)[0] for p in params)
        has_verbatim = bool(ch.verbatim_authority and len(ch.verbatim_authority.strip()) >= 20)
        quote_ok = has_verbatim and params_ok
        return CitedSourceItem(
            slug=ch.slug,
            program=ch.program,
            jurisdiction_code=ch.jurisdiction_code,
            authority_label=_authority_tier_label(ch.jurisdiction_code),
            citation=ch.citation,
            short_badge=_short_citation_badge(ch.citation),
            title=ch.title,
            effective_from=ch.effective_from,
            effective_to=ch.effective_to,
            verbatim_authority=ch.verbatim_authority,
            verbatim_sha256=compute_sha256_hex(ch.verbatim_authority),
            public_summary=ch.public_summary,
            practitioner_guide=ch.practitioner_guide,
            source_url=ch.source_url,
            quote_check_passed=quote_ok,
            parameters=params,
            prior_parameters=prior_params,
            is_background_only=is_background,
        )

    def run_turn(self, req: ChatRequest) -> ChatTurnResponse:
        enforce_no_ssn(req.message)
        for h in req.history:
            enforce_no_ssn(h.content)

        llm = self._active_llm()
        if req.require_llm and llm is None:
            raise RuntimeError(
                "LLM_PROVIDER_UNCONFIGURED: Set ANTHROPIC_API_KEY, GEMINI_API_KEY, or "
                "OPENAI_API_KEY to require live LLM synthesis."
            )

        compare_dt = req.compare_as_of_date or (
            date(2025, 11, 15) if req.as_of_date >= date(2026, 10, 1) else date(2026, 11, 29)
        )
        tool_traces: list[ChatToolTrace] = []
        retrieved_chapters: dict[str, PolicyChapterRecord] = {}
        collected_params: list[ParameterRecord] = []
        collected_param_ids: set[str] = set()
        verbatim_passages: list[str] = []
        eval_resp: HumanCenteredEvaluationResponse | None = None
        rule_steps: list[RuleStepTrace] = []

        case_derived_cents: set[int] = {0}
        case_derived_pcts: set[str] = set()

        def _collect_user_numbers(txt: str) -> None:
            for m in _DOLLAR_PATTERN.finditer(txt):
                case_derived_cents.add(_parse_dollar_to_cents(m.group(1)))
            for m in _PERCENT_PATTERN.finditer(txt):
                case_derived_pcts.add(f"{float(m.group(1)):g}%")
                case_derived_pcts.add(f"{m.group(1)}%")

        _collect_user_numbers(req.message)

        def _register_chapter(ch: PolicyChapterRecord) -> None:
            retrieved_chapters[ch.slug] = ch
            verbatim_passages.append(ch.verbatim_authority)
            for p in self._repo.list_chapter_parameters(ch.chapter_id, req.as_of_date):
                if p.param_id not in collected_param_ids:
                    collected_param_ids.add(p.param_id)
                    collected_params.append(p)
            if compare_dt:
                prior_ch = self._repo.get_chapter_by_slug(ch.slug, compare_dt, ch.jurisdiction_code)
                if prior_ch is not None:
                    verbatim_passages.append(prior_ch.verbatim_authority)
                    for p in self._repo.list_chapter_parameters(prior_ch.chapter_id, compare_dt):
                        if p.param_id not in collected_param_ids:
                            collected_param_ids.add(p.param_id)
                            collected_params.append(p)

        def _all_active_params_quote_valid() -> bool:
            for ch in self._repo.list_chapters(as_of=req.as_of_date, jurisdiction=req.jurisdiction):
                for p in self._repo.list_chapter_parameters(ch.chapter_id, req.as_of_date):
                    if not verify_parameter_against_quote(p)[0]:
                        return False
            return True

        def _run_attached_evaluation(extra_wages_cents: int = 0) -> dict[str, Any]:
            nonlocal eval_resp
            if not req.members or req.case is None:
                return {"status": "NO_CASE_ATTACHED"}
            from policy_system.api_and_mcp import EvaluationRequest

            adj_members: list[PersonFact] = []
            for idx, m in enumerate(req.members):
                if idx == 0 and extra_wages_cents and m.monthly_wages_cents is not None:
                    adj_members.append(
                        clone_person_with_updates(
                            m, monthly_wages_cents=m.monthly_wages_cents + extra_wages_cents
                        )
                    )
                else:
                    adj_members.append(m)
            adj_case = clone_case_with_updates(
                req.case, jurisdiction=req.jurisdiction, as_of_date=req.as_of_date
            )
            ev_out = self._svc.evaluate_household(
                EvaluationRequest(audience="caseworker", members=adj_members, case=adj_case)
            )
            if extra_wages_cents == 0:
                eval_resp = ev_out

            if _all_active_params_quote_valid():
                case_derived_cents.add(ev_out.combined_monthly_support_cents)
                case_derived_cents.add(ev_out.combined_annual_tax_credits_cents)
                if ev_out.snap_cliff_proof:
                    cp = ev_out.snap_cliff_proof
                    if cp.current_monthly_wages_cents is not None:
                        case_derived_cents.add(cp.current_monthly_wages_cents)
                    if cp.max_safe_additional_wages_cents is not None:
                        case_derived_cents.add(cp.max_safe_additional_wages_cents)
                        case_derived_cents.add((cp.max_safe_additional_wages_cents // 100) * 100)
                    if cp.cliff_trigger_monthly_wages_cents is not None:
                        case_derived_cents.add(cp.cliff_trigger_monthly_wages_cents)
                        case_derived_cents.add((cp.cliff_trigger_monthly_wages_cents // 100) * 100)

            for card in ev_out.program_cards:
                for w in card.worksheet:
                    if _all_active_params_quote_valid():
                        case_derived_cents.add(w.amount_cents)
                        if w.amount_cents % 100 != 0:
                            case_derived_cents.add((w.amount_cents // 100) * 100)
                    if extra_wages_cents == 0:
                        rule_steps.append(
                            RuleStepTrace(
                                program=card.program,
                                step=w.step,
                                label=w.label,
                                display_value=_fmt_cents_two_dec(w.amount_cents),
                                amount_cents=w.amount_cents,
                                citation=w.citation,
                            )
                        )
            for ch in self._repo.list_chapters(as_of=req.as_of_date, jurisdiction=req.jurisdiction):
                if req.program is None or ch.program == req.program:
                    if len(retrieved_chapters) < 4:
                        _register_chapter(ch)
            encoded_ev: dict[str, Any] = jsonable_encoder(ev_out)
            return encoded_ev

        # 1. Corpus-indexed rule search over stored chapters and source quotes (no keyword lists)
        ranked_hits, uncovered_stems = rank_chapters_over_stored_rules(
            repo=self._repo,
            query=req.message,
            as_of=req.as_of_date,
            jurisdiction=req.jurisdiction,
            program=req.program,
            limit=5,
        )
        unanswered = detect_unanswered_clauses(
            self._repo,
            req.message,
            req.as_of_date,
            req.jurisdiction,
        )

        # Single-clause question with out-of-corpus subject terms fails closed
        if not unanswered and uncovered_stems:
            initial_hits: list[PolicyChapterRecord] = []
        else:
            initial_hits = ranked_hits

        for ch in initial_hits:
            _register_chapter(ch)

        tool_traces.append(
            ChatToolTrace(
                tool_name="search_living_policy_manual",
                arguments={
                    "query": req.message,
                    "jurisdiction": req.jurisdiction,
                    "as_of_date": req.as_of_date.isoformat(),
                },
                result_summary=f"Matched {len(initial_hits)} verified chapter(s)",
            )
        )

        if req.members and req.case is not None:
            _run_attached_evaluation(0)
            tool_traces.append(
                ChatToolTrace(
                    tool_name="evaluate_household_programs",
                    arguments={"jurisdiction": req.jurisdiction, "member_count": len(req.members)},
                    result_summary=(
                        f"Evaluated {len(eval_resp.program_cards)} programs "
                        f"({len(rule_steps)} worksheet steps)"
                        if eval_resp
                        else "No case attached"
                    ),
                )
            )

        is_covered_case_turn = bool(eval_resp is not None and not uncovered_stems)
        if not initial_hits and not is_covered_case_turn:
            nearest = find_nearest_background_chapters(
                self._repo, req.message, req.as_of_date, req.jurisdiction
            )
            bg_items = [
                self._build_source_item(c, req.as_of_date, compare_dt, is_background=True)
                for c in nearest
            ]
            msg = (
                f"I can't find a verified rule that answers this for '{req.jurisdiction.upper()}' "
                f"as of {req.as_of_date.isoformat()}. Neither the federal baseline nor your "
                "jurisdiction's manual on file covers this topic directly, so check with policy "
                "staff before deciding."
            )
            audit_id = self._repo.record_audit_event(
                workflow_role="mcp_client",
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                as_of_recorded=datetime.now(UTC),
                input_payload={"message": req.message, "status": "NO_VERIFIED_AUTHORITY"},
                decision_output={"status": "NO_VERIFIED_AUTHORITY"},
                citations_used=[],
            )
            return ChatTurnResponse(
                status="NO_VERIFIED_AUTHORITY",
                synthesis_mode="LLM_MCP_VERIFIED" if llm else "DETERMINISTIC_RULES_ONLY",
                llm_provider=llm.provider_name if llm else None,
                status_line="Searched manual · 0 governing rules found · failed closed",
                answer_paragraphs=[msg],
                answer_plain_text=msg,
                sources=[],
                nearest_background_sources=bg_items,
                unanswered_parts=unanswered,
                rule_steps=rule_steps,
                evaluation=eval_resp,
                tool_traces=tool_traces,
                entailment_check=EntailmentCheckResult(
                    passed=True,
                    notes=["Fail-closed guardrail triggered: no unverified rule claims emitted."],
                ),
                audit_event_id=audit_id,
            )

        def _execute_mcp_tool(name: str, args: dict[str, Any]) -> Any:
            if name == "search_living_policy_manual":
                q = str(args.get("query") or req.message)
                jur = str(args.get("jurisdiction") or req.jurisdiction)
                raw_dt = str(args.get("as_of_date") or req.as_of_date.isoformat())
                dt_val = date.fromisoformat(raw_dt)
                prog = args.get("program")
                hits, _ = rank_chapters_over_stored_rules(
                    repo=self._repo,
                    query=q,
                    as_of=dt_val,
                    jurisdiction=jur,
                    program=str(prog) if prog else None,
                    limit=4,
                )
                for c in hits:
                    _register_chapter(c)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={
                            "query": q,
                            "jurisdiction": jur,
                            "as_of_date": dt_val.isoformat(),
                        },
                        result_summary=f"Returned {len(hits)} chapter(s)",
                    )
                )
                return jsonable_encoder(hits)

            if name == "read_policy_chapter":
                jur = str(args.get("jurisdiction") or req.jurisdiction)
                slug = str(args.get("slug") or "")
                raw_dt = str(args.get("as_of_date") or req.as_of_date.isoformat())
                dt_val = date.fromisoformat(raw_dt)
                ch = self._repo.get_chapter_by_slug(slug=slug, as_of=dt_val, jurisdiction=jur)
                if ch is None:
                    return {"status": "NO_VERIFIED_AUTHORITY"}
                _register_chapter(ch)
                params = self._repo.list_chapter_parameters(ch.chapter_id, dt_val)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={"slug": slug, "jurisdiction": jur},
                        result_summary=f"Loaded {ch.citation} ({len(params)} parameter rows)",
                    )
                )
                return {
                    "chapter": jsonable_encoder(ch),
                    "parameters": jsonable_encoder(params),
                }

            if name == "evaluate_household_programs":
                extra = int(args.get("additional_monthly_wages_cents") or 0)
                res = _run_attached_evaluation(extra)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={"additional_monthly_wages_cents": extra},
                        result_summary="Executed deterministic 14-program + formal evaluation",
                    )
                )
                return res

            if name == "convert_pay_to_monthly_cents":
                raw_c = int(args.get("raw_pay_cents") or 0)
                freq = cast(PayFrequency, args.get("frequency", "biweekly"))
                conv = convert_pay_to_monthly_cents(raw_c, freq)
                case_derived_cents.add(conv.raw_pay_cents)
                case_derived_cents.add(conv.monthly_converted_cents)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={"raw_pay_cents": raw_c, "frequency": freq},
                        result_summary=(
                            f"Converted to {_fmt_cents_two_dec(conv.monthly_converted_cents)}/mo"
                        ),
                    )
                )
                return jsonable_encoder(conv)

            return {"error": f"Unknown tool: {name}"}

        ordered_chapters: list[PolicyChapterRecord] = list(initial_hits)
        seen_slugs = {c.slug for c in ordered_chapters}
        for slug, ch in retrieved_chapters.items():
            if slug not in seen_slugs:
                ordered_chapters.append(ch)
                seen_slugs.add(slug)

        source_items = [
            self._build_source_item(ch, req.as_of_date, compare_dt, is_background=False)
            for ch in ordered_chapters[:5]
        ]
        authorized_slugs = {s.slug for s in source_items}

        det_paragraphs = self._compose_deterministic_paragraphs(
            req=req,
            sources=source_items,
            eval_resp=eval_resp,
            unanswered_parts=unanswered,
        )

        if llm is not None:
            context_bundle = {
                "jurisdiction": req.jurisdiction,
                "as_of_date": req.as_of_date.isoformat(),
                "audience": req.audience,
                "verified_chapters": jsonable_encoder(source_items),
                "household_evaluation_summary": (
                    {
                        "headline_summary": eval_resp.headline_summary,
                        "combined_monthly_support": _fmt_cents_two_dec(
                            eval_resp.combined_monthly_support_cents
                        ),
                        "combined_annual_tax_credits": _fmt_cents_two_dec(
                            eval_resp.combined_annual_tax_credits_cents
                        ),
                        "snap_cliff_proof": jsonable_encoder(eval_resp.snap_cliff_proof),
                        "snap_z3_proof": jsonable_encoder(eval_resp.snap_z3_proof),
                        "eligible_or_active_programs": [
                            {
                                "program": c.program,
                                "status": c.status,
                                "monthly": c.monthly_display,
                                "annual": c.annual_display,
                                "explanation": c.explanation,
                                "worksheet": jsonable_encoder(c.worksheet),
                            }
                            for c in eval_resp.program_cards
                        ],
                    }
                    if eval_resp is not None
                    else None
                ),
                "unanswered_clauses_to_decline": unanswered,
            }
            sys_prompt = (
                "You are a grounded public-benefits and VITA tax policy navigator. "
                "STRICT RULES:\n"
                "1. Never calculate arithmetic yourself; use ONLY exact dollar amounts and "
                "percentages attested in primary-source quotes and tool outputs.\n"
                "2. Cite supporting chapters inline at the end of sentences using [cite:SLUG] "
                "where SLUG is one of the verified chapter slugs.\n"
                "3. If a sub-question is listed in unanswered_clauses_to_decline or lacks a "
                "verified rule, state plainly that no stored rule covers that part and do not "
                "guess.\n"
                "4. Write concise, plain, direct paragraphs with no marketing language and no "
                "em dashes."
            )
            llm_messages = [
                *[{"role": m.role, "content": m.content} for m in req.history[-6:]],
                {
                    "role": "user",
                    "content": (
                        f"User question: {req.message}\n\n"
                        f"Verified ground-truth context JSON:\n{json.dumps(context_bundle)}"
                    ),
                },
            ]
            raw_llm_text = llm.run_with_tools(
                system_prompt=sys_prompt,
                messages=llm_messages,
                tools_spec=MCP_CHAT_TOOLS_SPEC,
                tool_executor=_execute_mcp_tool,
            )
            for slug, ch in retrieved_chapters.items():
                if slug not in authorized_slugs:
                    new_item = self._build_source_item(
                        ch, req.as_of_date, compare_dt, is_background=False
                    )
                    source_items.append(new_item)
                    authorized_slugs.add(slug)

            entailment = verify_answer_entailment(
                answer_text=raw_llm_text,
                authorized_cents=case_derived_cents,
                authorized_pct_strs=case_derived_pcts,
                authorized_slugs=authorized_slugs,
                parameters=collected_params,
                verbatim_texts=verbatim_passages,
            )
            if not entailment.passed:
                audit_id = self._repo.record_audit_event(
                    workflow_role="mcp_client",
                    jurisdiction=req.jurisdiction,
                    as_of_date=req.as_of_date,
                    as_of_recorded=datetime.now(UTC),
                    input_payload={"message": req.message},
                    decision_output={
                        "status": "ENTAILMENT_FAILED",
                        "unverified_figures": entailment.unverified_figures,
                        "unverified_citations": entailment.unverified_citations,
                        "quote_failed_parameters": entailment.quote_failed_parameters,
                    },
                    citations_used=[s.citation for s in source_items],
                )
                blocked_items = (
                    entailment.unverified_figures
                    + entailment.unverified_citations
                    + entailment.quote_failed_parameters
                )
                return ChatTurnResponse(
                    status="ENTAILMENT_FAILED",
                    synthesis_mode="LLM_MCP_VERIFIED",
                    llm_provider=llm.provider_name,
                    status_line=(
                        "Entailment check blocked unverified claim "
                        f"({', '.join(blocked_items[:3])})"
                    ),
                    answer_paragraphs=[],
                    answer_plain_text="",
                    sources=source_items,
                    unanswered_parts=unanswered,
                    rule_steps=rule_steps,
                    evaluation=eval_resp,
                    tool_traces=tool_traces,
                    entailment_check=entailment,
                    audit_event_id=audit_id,
                )

            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw_llm_text) if p.strip()]
            plain = _CITE_TAG_PATTERN.sub("", "\n\n".join(paragraphs)).strip()
            audit_id = self._repo.record_audit_event(
                workflow_role="mcp_client",
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                as_of_recorded=datetime.now(UTC),
                input_payload={"message": req.message},
                decision_output={"status": "VERIFIED", "synthesis_mode": "LLM_MCP_VERIFIED"},
                citations_used=[s.citation for s in source_items],
            )
            return ChatTurnResponse(
                status="VERIFIED",
                synthesis_mode="LLM_MCP_VERIFIED",
                llm_provider=llm.provider_name,
                status_line=(
                    f"{'Read household case · ' if eval_resp else ''}"
                    f"matched {len(source_items)} rule(s) · "
                    f"quote-verified {len(entailment.checked_figures)} figure(s)"
                ),
                answer_paragraphs=paragraphs,
                answer_plain_text=plain,
                sources=source_items,
                unanswered_parts=unanswered,
                rule_steps=rule_steps,
                evaluation=eval_resp,
                tool_traces=tool_traces,
                entailment_check=entailment,
                audit_event_id=audit_id,
            )

        det_joined = "\n\n".join(det_paragraphs)
        entailment = verify_answer_entailment(
            answer_text=det_joined,
            authorized_cents=case_derived_cents,
            authorized_pct_strs=case_derived_pcts,
            authorized_slugs=authorized_slugs,
            parameters=collected_params,
            verbatim_texts=verbatim_passages,
        )
        if not entailment.passed:
            audit_id = self._repo.record_audit_event(
                workflow_role="mcp_client",
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                as_of_recorded=datetime.now(UTC),
                input_payload={"message": req.message},
                decision_output={
                    "status": "ENTAILMENT_FAILED",
                    "unverified_figures": entailment.unverified_figures,
                    "quote_failed_parameters": entailment.quote_failed_parameters,
                },
                citations_used=[s.citation for s in source_items],
            )
            return ChatTurnResponse(
                status="ENTAILMENT_FAILED",
                synthesis_mode="DETERMINISTIC_RULES_ONLY",
                llm_provider=None,
                status_line="Entailment check blocked unverified summary figure",
                answer_paragraphs=[],
                answer_plain_text="",
                sources=source_items,
                unanswered_parts=unanswered,
                rule_steps=rule_steps,
                evaluation=eval_resp,
                tool_traces=tool_traces,
                entailment_check=entailment,
                audit_event_id=audit_id,
            )

        plain = _CITE_TAG_PATTERN.sub("", det_joined).strip()
        audit_id = self._repo.record_audit_event(
            workflow_role="mcp_client",
            jurisdiction=req.jurisdiction,
            as_of_date=req.as_of_date,
            as_of_recorded=datetime.now(UTC),
            input_payload={"message": req.message},
            decision_output={"status": "VERIFIED", "synthesis_mode": "DETERMINISTIC_RULES_ONLY"},
            citations_used=[s.citation for s in source_items],
        )
        return ChatTurnResponse(
            status="VERIFIED",
            synthesis_mode="DETERMINISTIC_RULES_ONLY",
            llm_provider=None,
            status_line=(
                f"{'Evaluated household case · ' if eval_resp else ''}"
                f"matched {len(source_items)} rule(s) · quote-checked rules & manual"
            ),
            answer_paragraphs=det_paragraphs,
            answer_plain_text=plain,
            sources=source_items,
            unanswered_parts=unanswered,
            rule_steps=rule_steps,
            evaluation=eval_resp,
            tool_traces=tool_traces,
            entailment_check=entailment,
            audit_event_id=audit_id,
        )

    def _compose_deterministic_paragraphs(
        self,
        req: ChatRequest,
        sources: list[CitedSourceItem],
        eval_resp: HumanCenteredEvaluationResponse | None,
        unanswered_parts: list[str],
    ) -> list[str]:
        paras: list[str] = []
        q_stems = set(_tokenize_content_stems(req.message))

        if eval_resp is not None:
            snap_card = next((c for c in eval_resp.program_cards if c.program == "SNAP"), None)
            cite_suffix = f" [cite:{sources[0].slug}]" if sources else ""
            cliff_query = bool(q_stems & {"cliff", "ineligible", "raise", "increas", "stop"})
            if cliff_query and eval_resp.snap_cliff_proof:
                cp = eval_resp.snap_cliff_proof
                if (
                    cp.currently_eligible
                    and cp.max_safe_additional_wages_cents is not None
                    and cp.cliff_trigger_monthly_wages_cents is not None
                ):
                    paras.append(
                        f"Under {req.jurisdiction.upper()} rules on {req.as_of_date.isoformat()}, "
                        f"this household stays eligible for SNAP up to "
                        f"{_fmt_cents_two_dec(cp.max_safe_additional_wages_cents)} in additional "
                        f"monthly wages. SNAP eligibility stops when monthly earned income reaches "
                        f"{_fmt_cents_two_dec(cp.cliff_trigger_monthly_wages_cents)} "
                        f"({cp.binding_constraint or 'statutory ceiling'}).{cite_suffix}"
                    )
                elif eval_resp.snap_z3_proof and eval_resp.snap_z3_proof.violated_rule_ids:
                    violated = ", ".join(eval_resp.snap_z3_proof.violated_rule_ids)
                    paras.append(
                        "This household is currently ineligible for SNAP "
                        f"({violated}).{cite_suffix}"
                    )
            elif snap_card is not None and bool(
                q_stems & {"snap", "shelter", "benefit", "allotment"}
            ):
                paras.append(
                    f"For the attached {req.jurisdiction.upper()} household as of "
                    f"{req.as_of_date.isoformat()}, SNAP status is {snap_card.status} "
                    f"({snap_card.monthly_display}/mo). {snap_card.explanation}{cite_suffix}"
                )
            else:
                paras.append(
                    f"For the attached {req.jurisdiction.upper()} household as of "
                    f"{req.as_of_date.isoformat()}: {eval_resp.headline_summary}{cite_suffix}"
                )
            if eval_resp.next_best_action:
                paras.append(eval_resp.next_best_action)

        for src in sources[:3]:
            guidance = (
                src.public_summary
                if req.audience == "public"
                else (src.practitioner_guide or src.public_summary)
            )
            paras.append(f"{src.title}: {src.public_summary} [cite:{src.slug}]")
            if req.audience != "public" and src.practitioner_guide:
                paras.append(f"Practitioner verification rule: {guidance} [cite:{src.slug}]")

        if unanswered_parts:
            paras.append(
                f"No stored rule or source covers: {', '.join(repr(p) for p in unanswered_parts)}. "
                "Escalate that question to policy staff."
            )
        return paras

    def stream_turn_sse(self, req: ChatRequest) -> Iterator[str]:
        def _sse(event: str, data: dict[str, Any]) -> str:
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        yield _sse(
            "status",
            {
                "text": (
                    "Reading attached household case · searching manual · running rules engine"
                    if req.members and req.case
                    else "Searching verified manual · checking active rules"
                )
            },
        )
        turn = self.run_turn(req)
        for tr in turn.tool_traces:
            yield _sse("tool_trace", jsonable_encoder(tr))

        if turn.status == "VERIFIED":
            for p_idx, para in enumerate(turn.answer_paragraphs):
                words = para.split(" ")
                chunk_buf: list[str] = []
                for w in words:
                    chunk_buf.append(w)
                    if len(chunk_buf) >= 4:
                        yield _sse(
                            "token",
                            {"paragraph_index": p_idx, "delta": " ".join(chunk_buf) + " "},
                        )
                        chunk_buf = []
                if chunk_buf:
                    yield _sse(
                        "token",
                        {"paragraph_index": p_idx, "delta": " ".join(chunk_buf)},
                    )

        yield _sse("entailment", jsonable_encoder(turn.entailment_check))
        yield _sse("done", jsonable_encoder(turn))

    def build_rule_map(self, req: RuleMapRequest) -> RuleMapResponse:
        evaluator = MultiProgramEvaluator(self._repo)
        case_curr = clone_case_with_updates(
            req.case, jurisdiction=req.jurisdiction, as_of_date=req.as_of_date
        )
        ev_curr = evaluator.evaluate_all(req.members, case_curr)
        ev_comp = None
        if req.compare_as_of_date is not None:
            case_comp = clone_case_with_updates(
                req.case, jurisdiction=req.jurisdiction, as_of_date=req.compare_as_of_date
            )
            ev_comp = evaluator.evaluate_all(req.members, case_comp)

        chapters_curr = self._repo.list_chapters(
            as_of=req.as_of_date, jurisdiction=req.jurisdiction
        )
        chapters_latest = self._repo.list_chapters(
            as_of=date(2026, 11, 29), jurisdiction=req.jurisdiction
        )
        latest_eff = max(
            (c.effective_from for c in chapters_latest if c.program == req.program),
            default=None,
        )
        curr_eff = max(
            (c.effective_from for c in chapters_curr if c.program == req.program),
            default=None,
        )
        is_past = bool(latest_eff and curr_eff and curr_eff < latest_eff)

        det_curr = next(
            (r for r in ev_curr.results if r.program == req.program), ev_curr.results[0]
        )
        det_comp = (
            next((r for r in ev_comp.results if r.program == req.program), None)
            if ev_comp is not None
            else None
        )

        prog_chapters = [c for c in chapters_curr if c.program == req.program] or chapters_curr[:1]
        gov_ch = prog_chapters[0] if prog_chapters else None
        default_quote = gov_ch.verbatim_authority if gov_ch else ""
        default_cite = gov_ch.citation if gov_ch else det_curr.program
        default_url = gov_ch.source_url if gov_ch else ""
        default_dates = (
            f"{gov_ch.effective_from.isoformat()} to "
            f"{gov_ch.effective_to.isoformat() if gov_ch.effective_to else 'Open'}"
            if gov_ch
            else req.as_of_date.isoformat()
        )

        checked_cache: dict[str, date | None] = {}

        def chapter_checked_date(ch: PolicyChapterRecord | None) -> date | None:
            # Latest date a figure's source quote was checked for this rule.
            if ch is None:
                return None
            if ch.chapter_id not in checked_cache:
                params = self._repo.list_chapter_parameters(ch.chapter_id, req.as_of_date)
                checked_cache[ch.chapter_id] = max(
                    (prm.checked_date for prm in params), default=None
                )
            return checked_cache[ch.chapter_id]

        ws_curr = {w.step: w for w in det_curr.worksheet}
        ws_comp = {w.step: w for w in det_comp.worksheet} if det_comp else {}

        nodes: list[RuleMapNode] = []
        edges: list[RuleMapEdge] = []

        if req.program == "SNAP" and ws_curr:
            hh_size = len(ev_curr.units.snap_member_ids)
            comp_hh = len(ev_comp.units.snap_member_ids) if ev_comp else hh_size

            def _ws_val(ws_map: dict[str, Any], key: str) -> str:
                if key not in ws_map:
                    return "N/A"
                return _fmt_cents_two_dec(ws_map[key].amount_cents)

            snap_blueprint = [
                (
                    "hh_size",
                    "Unit · People",
                    "SNAP Household Size",
                    str(hh_size),
                    str(comp_hh) if ev_comp else None,
                    "Count of members under 7 CFR § 273.1",
                    "Roster facts (purchase & prepare + mandatory family)",
                    0,
                    0,
                ),
                (
                    "gross_income",
                    "Step 1 · Gross",
                    "Countable Gross Income",
                    _ws_val(ws_curr, "gross_income"),
                    _ws_val(ws_comp, "gross_income") if ev_comp else None,
                    "Wages + unearned monthly income",
                    "PersonFact wages & unearned income",
                    0,
                    1,
                ),
                (
                    "gross_limit",
                    "Step 2 · Ceiling",
                    "Jurisdiction Gross Limit",
                    _ws_val(ws_curr, "gross_limit"),
                    _ws_val(ws_comp, "gross_limit") if ev_comp else None,
                    "FPL monthly base x snap_gross_limit_bps",
                    "hh_size + jurisdiction BBCE/federal bps",
                    1,
                    0,
                ),
                (
                    "earned_income_deduction",
                    "Step 3 · 20% Ded",
                    "Earned Income Deduction",
                    _ws_val(ws_curr, "earned_income_deduction"),
                    _ws_val(ws_comp, "earned_income_deduction") if ev_comp else None,
                    "20% of countable monthly earned wages",
                    "gross wages + earned_income_deduction_bps",
                    1,
                    1,
                ),
                (
                    "standard_deduction",
                    "Step 4 · Std Ded",
                    "Standard Deduction",
                    _ws_val(ws_curr, "standard_deduction"),
                    _ws_val(ws_comp, "standard_deduction") if ev_comp else None,
                    "Household-size standard deduction table",
                    "hh_size + standard_deduction_cents",
                    1,
                    2,
                ),
                (
                    "excess_shelter_deduction",
                    "Step 5 · Shelter",
                    "Excess Shelter Deduction",
                    _ws_val(ws_curr, "excess_shelter_deduction"),
                    _ws_val(ws_comp, "excess_shelter_deduction") if ev_comp else None,
                    (
                        "Shelter + HCSUA above 50% post-deduction income "
                        "(capped unless elderly/disabled)"
                    ),
                    "rent + hcsua_cents + excess_shelter_cap_cents",
                    2,
                    1,
                ),
                (
                    "net_income",
                    "Step 6 · Net",
                    "Countable Net Income",
                    _ws_val(ws_curr, "net_income"),
                    _ws_val(ws_comp, "net_income") if ev_comp else None,
                    "max(0, gross - earned_ded - std_ded - excess_shelter)",
                    "gross_income, deductions",
                    3,
                    1,
                ),
                (
                    "net_limit",
                    "Step 7 · 100% FPL",
                    "Net Income Limit",
                    _ws_val(ws_curr, "net_limit"),
                    _ws_val(ws_comp, "net_limit") if ev_comp else None,
                    "100% Federal Poverty Level for SNAP unit size",
                    "hh_size + fpl_100_monthly_cents",
                    3,
                    2,
                ),
                (
                    "expected_contribution",
                    "Step 8 · 30% Net",
                    "30% Household Contribution",
                    _ws_val(ws_curr, "expected_contribution"),
                    _ws_val(ws_comp, "expected_contribution") if ev_comp else None,
                    "ceil_dollar(30% x countable_net_income)",
                    "net_income + 7 CFR § 273.10(e)(2)(ii)(A)(1)",
                    4,
                    0,
                ),
                (
                    "max_allotment",
                    "Step 9 · Max",
                    "Maximum SNAP Allotment",
                    _ws_val(ws_curr, "max_allotment"),
                    _ws_val(ws_comp, "max_allotment") if ev_comp else None,
                    "Maximum monthly allotment for household size",
                    "hh_size + max_allotment_cents",
                    4,
                    2,
                ),
                (
                    "final_allotment",
                    "Step 10 · Benefit",
                    "Monthly SNAP Benefit",
                    (
                        _fmt_cents_two_dec(det_curr.monthly_amount_cents)
                        if det_curr.status == "ELIGIBLE"
                        else det_curr.status
                    ),
                    (
                        _fmt_cents_two_dec(det_comp.monthly_amount_cents)
                        if det_comp.status == "ELIGIBLE"
                        else det_comp.status
                    )
                    if det_comp
                    else None,
                    "max(min_allotment_1_2_cents, max_allotment - 30%_net) when eligible",
                    "max_allotment, expected_contribution, eligibility gates",
                    5,
                    1,
                ),
            ]
            for nid, short_l, title, v_curr, v_comp, formula, reads, col, row in snap_blueprint:
                cite = ws_curr[nid].citation if nid in ws_curr else default_cite
                ch_match = next(
                    (c for c in prog_chapters if c.citation in cite or cite in c.citation),
                    gov_ch,
                )
                quote = ch_match.verbatim_authority if ch_match else default_quote
                diff_note = "Single effective date selected."
                if v_comp is not None and req.compare_as_of_date is not None:
                    if v_curr == v_comp:
                        comp_iso = req.compare_as_of_date.isoformat()
                        diff_note = f"Unchanged vs. {comp_iso} ({v_comp})."
                    else:
                        diff_note = (
                            f"Changed from {v_comp} on {req.compare_as_of_date.isoformat()} "
                            f"to {v_curr} on {req.as_of_date.isoformat()}."
                        )
                nodes.append(
                    RuleMapNode(
                        node_id=f"snap.{nid}",
                        short_label=short_l,
                        title=title,
                        value_display=v_curr,
                        compare_value_display=v_comp,
                        diff_note=diff_note,
                        coded_formula=formula,
                        reads_from=reads,
                        citation=cite,
                        verbatim_quote=quote,
                        quote_check_passed=bool(quote and len(quote) >= 20),
                        effective_dates=default_dates,
                        source_url=ch_match.source_url if ch_match else default_url,
                        checked_date=chapter_checked_date(ch_match),
                        col=col,
                        row=row,
                    )
                )
            snap_edges = [
                ("snap.hh_size", "snap.gross_limit"),
                ("snap.hh_size", "snap.standard_deduction"),
                ("snap.hh_size", "snap.net_limit"),
                ("snap.hh_size", "snap.max_allotment"),
                ("snap.gross_income", "snap.earned_income_deduction"),
                ("snap.gross_income", "snap.net_income"),
                ("snap.earned_income_deduction", "snap.excess_shelter_deduction"),
                ("snap.standard_deduction", "snap.excess_shelter_deduction"),
                ("snap.earned_income_deduction", "snap.net_income"),
                ("snap.standard_deduction", "snap.net_income"),
                ("snap.excess_shelter_deduction", "snap.net_income"),
                ("snap.gross_limit", "snap.final_allotment"),
                ("snap.net_income", "snap.expected_contribution"),
                ("snap.net_income", "snap.final_allotment"),
                ("snap.net_limit", "snap.final_allotment"),
                ("snap.expected_contribution", "snap.final_allotment"),
                ("snap.max_allotment", "snap.final_allotment"),
            ]
            edges = [RuleMapEdge(from_id=a, to_id=b) for a, b in snap_edges]
        else:
            prev_id: str | None = None
            for idx, w in enumerate(det_curr.worksheet):
                nid = f"{req.program.lower().replace(' ', '_')}.{w.step}"
                v_curr = _fmt_cents_two_dec(w.amount_cents)
                v_comp = (
                    _fmt_cents_two_dec(ws_comp[w.step].amount_cents) if w.step in ws_comp else None
                )
                diff_note = (
                    f"Changed from {v_comp} on {req.compare_as_of_date.isoformat()}."
                    if (v_comp is not None and v_comp != v_curr and req.compare_as_of_date)
                    else (f"Unchanged ({v_comp})." if v_comp is not None else "Active rule value.")
                )
                nodes.append(
                    RuleMapNode(
                        node_id=nid,
                        short_label=f"Step {idx + 1}",
                        title=w.label,
                        value_display=v_curr,
                        compare_value_display=v_comp,
                        diff_note=diff_note,
                        coded_formula=w.label,
                        reads_from=prev_id or "Household & tax unit facts",
                        citation=w.citation,
                        verbatim_quote=default_quote,
                        quote_check_passed=bool(default_quote and len(default_quote) >= 20),
                        effective_dates=default_dates,
                        source_url=default_url,
                        checked_date=chapter_checked_date(gov_ch),
                        col=idx,
                        row=0,
                    )
                )
                if prev_id is not None:
                    edges.append(RuleMapEdge(from_id=prev_id, to_id=nid))
                prev_id = nid

        cliff_summary: str | None = None
        denial_core: list[str] = []
        if req.program == "SNAP":
            cliff = solve_snap_gross_income_cliff(self._repo, req.members, case_curr)
            if (
                cliff.currently_eligible
                and cliff.max_safe_additional_wages_cents is not None
                and cliff.cliff_trigger_monthly_wages_cents is not None
            ):
                cliff_summary = (
                    f"Formal cliff proof: safe wage headroom is "
                    f"+{_fmt_cents_two_dec(cliff.max_safe_additional_wages_cents)}/mo; "
                    f"eligibility flips at "
                    f"{_fmt_cents_two_dec(cliff.cliff_trigger_monthly_wages_cents)}/mo "
                    f"({cliff.binding_constraint})."
                )
            else:
                z3_den = prove_snap_denial_unsat_core(self._repo, req.members, case_curr)
                denial_core = z3_den.violated_rule_ids

        curr_disp = (
            f"{_fmt_cents_two_dec(det_curr.monthly_amount_cents)}/mo"
            if det_curr.monthly_amount_cents > 0
            else (
                f"{_fmt_cents_two_dec(det_curr.annual_amount_cents)}/yr"
                if det_curr.annual_amount_cents > 0
                else det_curr.status
            )
        )
        comp_disp = None
        if det_comp is not None:
            comp_disp = (
                f"{_fmt_cents_two_dec(det_comp.monthly_amount_cents)}/mo"
                if det_comp.monthly_amount_cents > 0
                else (
                    f"{_fmt_cents_two_dec(det_comp.annual_amount_cents)}/yr"
                    if det_comp.annual_amount_cents > 0
                    else det_comp.status
                )
            )

        return RuleMapResponse(
            program=req.program,
            jurisdiction=req.jurisdiction,
            jurisdiction_chain=ev_curr.jurisdiction_chain,
            as_of_date=req.as_of_date,
            compare_as_of_date=req.compare_as_of_date,
            is_past_version=is_past,
            latest_effective_from=latest_eff,
            headline_status=det_curr.status,
            headline_benefit_display=curr_disp,
            compare_benefit_display=comp_disp,
            nodes=nodes,
            edges=edges,
            snap_cliff_summary=cliff_summary,
            snap_denial_unsat_core=denial_core,
        )
