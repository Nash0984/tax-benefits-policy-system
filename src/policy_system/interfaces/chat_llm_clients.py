from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import TYPE_CHECKING, Any, Literal, Protocol

from policy_system.persistence.repository import (
    ParameterRecord,
    verify_parameter_against_quote,
)
from policy_system.settings import PolicySystemSettings, load_settings

if TYPE_CHECKING:
    from policy_system.interfaces.http_api import (
        AudienceLens,
    )
else:
    AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]


from policy_system.interfaces.chat_models import (
    _CITE_TAG_PATTERN,
    _DOLLAR_PATTERN,
    _PERCENT_PATTERN,
    _SSN_PATTERN,
    EntailmentCheckResult,
    _parse_dollar_to_cents,
)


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
            "Runs deterministic 15-program evaluation, 3-unit household split, and formal proofs."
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
    evidence_by_slug: dict[str, list[str]] | None = None,
    calculation_claims: dict[str, set[str]] | None = None,
) -> EntailmentCheckResult:
    """
    Verifies every dollar figure, percentage, and citation slug in answer_text against
    quote-verified primary-source lines (not merely bare parameter integers) plus
    quote-verified household worksheet computations.

    With evidence_by_slug, every answer sentence must also be a whole sentence from the
    source it cites, or an approved calculation result (GitHub main's claim check).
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

    checked_claims, unverified_claims = _check_whole_claims(
        answer_text, authorized_slugs, evidence_by_slug, calculation_claims,
    )

    passed = (
        len(unverified_figs) == 0
        and len(unverified_cites) == 0
        and len(quote_failures) == 0
        and len(unverified_claims) == 0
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
        if unverified_claims:
            notes.append(
                "Blocked claims that were not whole source sentences or approved "
                f"calculation results: {'; '.join(unverified_claims[:5])}."
            )

    return EntailmentCheckResult(
        passed=passed,
        checked_figures=checked_figs,
        checked_citations=checked_cites,
        unverified_figures=unverified_figs,
        unverified_citations=unverified_cites,
        checked_claims=checked_claims,
        unverified_claims=unverified_claims,
        quote_verified_parameters=quote_verified_count,
        quote_failed_parameters=quote_failures,
        notes=notes,
    )


def _claim_sentences(text: str) -> list[str]:
    """Split answer sentences while keeping trailing citation tags attached."""
    sentences: list[str] = []
    for raw_piece in re.split(r"(?<=[.!?])\s+|\n+", text):
        piece = raw_piece.strip()
        if not piece:
            continue
        prefix = re.match(r"^((?:\[cite:[a-z0-9-]+\]\s*)+)(.*)$", piece)
        if prefix and sentences:
            sentences[-1] = f"{sentences[-1]} {prefix.group(1).strip()}"
            remainder = prefix.group(2).strip()
            if remainder:
                sentences.append(remainder)
        else:
            sentences.append(piece)
    return sentences


def _normalized_sentences(text: str) -> set[str]:
    return {
        re.sub(r"\s+", " ", sentence).strip().casefold()
        for sentence in _claim_sentences(text)
        if sentence.strip()
    }


def _check_whole_claims(
    answer_text: str,
    authorized_slugs: set[str],
    evidence_by_slug: dict[str, list[str]] | None,
    calculation_claims: dict[str, set[str]] | None,
) -> tuple[list[str], list[str]]:
    """Each cited sentence must equal a whole source sentence or an approved calculation."""
    checked: list[str] = []
    unverified: list[str] = []
    if evidence_by_slug is None:
        return checked, unverified
    quote_marks = " \t\r\n\"'\u201c\u201d\u2018\u2019"
    for claim in _claim_sentences(answer_text):
        cited = _CITE_TAG_PATTERN.findall(claim)
        plain_claim = _CITE_TAG_PATTERN.sub("", claim).strip(quote_marks)
        normalized_claim = re.sub(r"\s+", " ", plain_claim).strip().casefold()
        supported = bool(cited) and all(slug in authorized_slugs for slug in cited)
        if supported:
            source_sentences = {
                sentence
                for slug in cited
                for source_text in evidence_by_slug.get(slug, [])
                for sentence in _normalized_sentences(source_text)
            }
            supported = bool(normalized_claim) and (
                normalized_claim in source_sentences
                or any(
                    normalized_claim == approved and bool(set(cited) & allowed)
                    for approved, allowed in (calculation_claims or {}).items()
                )
            )
        if supported:
            checked.append(plain_claim)
        else:
            unverified.append(plain_claim or claim)
    return checked, unverified


def enforce_no_ssn(text: str) -> None:
    if _SSN_PATTERN.search(text):
        raise ValueError(
            "SSN_INPUT_BLOCKED: Do not enter Social Security numbers into Policy Chat. "
            "Remove the SSN and ask using non-identifying household facts."
        )


