from __future__ import annotations

import re

from pydantic import BaseModel, Field

from policy_system.repository import ParameterRecord, verify_parameter_against_quote

_DOLLAR_PATTERN = re.compile(r"\$([0-9][0-9,]*(?:\.[0-9]{1,2})?)")
_PERCENT_PATTERN = re.compile(r"\b(\d+(?:\.\d+)?)%")
_CITE_TAG_PATTERN = re.compile(r"\[cite:([a-z0-9-]+)\]")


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


def _parse_dollar_to_cents(num_str: str) -> int:
    cleaned = num_str.replace(",", "").strip()
    if "." in cleaned:
        whole_s, frac_s = cleaned.split(".", 1)
        frac_s = (frac_s + "00")[:2]
        return int(whole_s) * 100 + int(frac_s)
    return int(cleaned) * 100


def _claim_sentences(text: str) -> list[str]:
    """Splits answer sentences while keeping trailing citation tags attached."""
    pieces = re.split(r"(?<=[.!?])\s+|\n+", text)
    sentences: list[str] = []
    for raw_piece in pieces:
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


def extract_quote_attested_numbers(
    parameters: list[ParameterRecord],
    verbatim_texts: list[str],
) -> tuple[set[int], set[str], int, list[str]]:
    """
    Tests stored parameters against their source quote and SHA-256.
    """
    verified_cents: set[int] = {0}
    verified_pcts: set[str] = set()
    passed_count = 0
    failed_params: list[str] = []

    for parameter in parameters:
        valid, reason = verify_parameter_against_quote(parameter)
        if not valid:
            failed_params.append(reason)
            continue
        passed_count += 1
        if parameter.unit == "cents":
            verified_cents.add(parameter.value_int)
            if parameter.value_int % 100 != 0:
                verified_cents.add((parameter.value_int // 100) * 100)
        elif parameter.unit == "bps":
            verified_pcts.add(f"{parameter.value_int / 100:g}%")
            verified_pcts.add(f"{parameter.value_int / 100:.2f}%")
        elif parameter.unit == "ppm":
            verified_pcts.add(f"{parameter.value_int / 10_000:g}%")
            verified_pcts.add(f"{parameter.value_int / 10_000:.4f}%")

    word_pct_pattern = re.compile(
        r"\b(\d+(?:\.\d+)?)\s*(?:%|percent(?:age\s+points?)?\b)",
        re.IGNORECASE,
    )
    attested_quotes = list(verbatim_texts) + [
        parameter.source_quote
        for parameter in parameters
        if verify_parameter_against_quote(parameter)[0]
    ]
    for quote in attested_quotes:
        for match in _DOLLAR_PATTERN.finditer(quote):
            verified_cents.add(_parse_dollar_to_cents(match.group(1)))
        for match in word_pct_pattern.finditer(quote):
            verified_pcts.add(f"{float(match.group(1)):g}%")
            verified_pcts.add(f"{match.group(1)}%")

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
    Checks figures, citation IDs, and complete claims against verified evidence.
    """
    quote_verified_count = 0
    quote_failures: list[str] = []
    allowed_cents = set(authorized_cents)
    allowed_pcts = set(authorized_pct_strs)

    if parameters is not None:
        quote_cents, quote_pcts, quote_verified_count, quote_failures = (
            extract_quote_attested_numbers(parameters, verbatim_texts or [])
        )
        allowed_cents |= quote_cents
        allowed_pcts |= quote_pcts

    checked_figures: list[str] = []
    unverified_figures: list[str] = []
    checked_citations: list[str] = []
    unverified_citations: list[str] = []
    checked_claims: list[str] = []
    unverified_claims: list[str] = []

    for match in _DOLLAR_PATTERN.finditer(answer_text):
        token = f"${match.group(1)}"
        if _parse_dollar_to_cents(match.group(1)) in allowed_cents:
            checked_figures.append(token)
        else:
            unverified_figures.append(token)

    for match in _PERCENT_PATTERN.finditer(answer_text):
        raw_percent = match.group(1)
        token = f"{raw_percent}%"
        if f"{float(raw_percent):g}%" in allowed_pcts or token in allowed_pcts:
            checked_figures.append(token)
        else:
            unverified_figures.append(token)

    for match in _CITE_TAG_PATTERN.finditer(answer_text):
        slug = match.group(1)
        if slug in authorized_slugs:
            checked_citations.append(slug)
        else:
            unverified_citations.append(slug)

    if evidence_by_slug is not None:
        for claim in _claim_sentences(answer_text):
            cited = _CITE_TAG_PATTERN.findall(claim)
            plain_claim = _CITE_TAG_PATTERN.sub("", claim).strip(" \t\r\n\"'“”‘’")
            normalized_claim = re.sub(r"\s+", " ", plain_claim).strip().casefold()
            supported = bool(cited) and all(slug in authorized_slugs for slug in cited)
            if supported:
                source_sentences = [
                    sentence
                    for slug in cited
                    for source_text in evidence_by_slug.get(slug, [])
                    for sentence in _normalized_sentences(source_text)
                ]
                supported = any(
                    normalized_claim and normalized_claim == evidence
                    for evidence in source_sentences
                ) or any(
                    normalized_claim == approved_claim
                    and bool(set(cited) & allowed_for_claim)
                    for approved_claim, allowed_for_claim in (calculation_claims or {}).items()
                )
            if supported:
                checked_claims.append(plain_claim)
            else:
                unverified_claims.append(plain_claim or claim)

    passed = not (
        unverified_figures
        or unverified_citations
        or quote_failures
        or unverified_claims
    )
    notes: list[str] = []
    if passed:
        notes.append(
            "Check passed. Every figure matches a verified source quote or a "
            "deterministic case calculation."
        )
        notes.append("Every citation maps to an active stored authority.")
    else:
        if quote_failures:
            notes.append(
                "Blocked parameter(s) failing the source quote check: "
                f"{'; '.join(quote_failures)}"
            )
        if unverified_figures:
            notes.append(
                "Blocked figures not attested in source quotes or the case worksheet: "
                f"{', '.join(unverified_figures)}."
            )
        if unverified_citations:
            notes.append(
                "Blocked citation IDs absent from active authorities: "
                f"{', '.join(unverified_citations)}."
            )
        if unverified_claims:
            notes.append(
                "Blocked claims that were not complete source excerpts or approved "
                f"calculation results: {'; '.join(unverified_claims[:5])}."
            )

    return EntailmentCheckResult(
        passed=passed,
        checked_figures=checked_figures,
        checked_citations=checked_citations,
        unverified_figures=unverified_figures,
        unverified_citations=unverified_citations,
        checked_claims=checked_claims,
        unverified_claims=unverified_claims,
        quote_verified_parameters=quote_verified_count,
        quote_failed_parameters=quote_failures,
        notes=notes,
    )
