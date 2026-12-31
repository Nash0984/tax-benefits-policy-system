from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, Field

from policy_system.settings import PACKAGE_DIR
from policy_system.work_a_case.notices.glossary_readability import split_sentence_spans_with

_DATA_PATH = PACKAGE_DIR / "data" / "glossary_subset.json"

_WORD_RX = re.compile(r"(?:[^\W_]|')+")
_ES_LETTERS_RX = re.compile("[^a-z\u00f1\u00e1\u00e9\u00ed\u00f3\u00fa\u00fc]")
_ES_SILENT_U_RX = re.compile("(?<=[gq])u(?=[ei\u00e9\u00ed])")
_ES_GROUPS_RX = re.compile(
    "[iu\u00fc][aeo\u00e1\u00e9\u00f3]|[aeo\u00e1\u00e9\u00f3][iu\u00fc]|"
    "[iu\u00fc][iu\u00fc]|[aeiou\u00e1\u00e9\u00ed\u00f3\u00fa\u00fc]"
)
_QUOTED_RX = re.compile(r'"[^"]*"')

_MONTHS_SHORT = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DATE_WORDS_RX = re.compile(r"^([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$")
_DATE_ISO_RX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATE_SLASH_RX = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$")


class NoticeLintIssue(BaseModel):
    rule_id: str
    severity: Literal["error", "warning", "info"]
    message: str


class NoticeLintReport(BaseModel):
    passed: bool
    schema_version: str = "4.0.0"
    language: Literal["en", "es"] = "en"
    flesch_kincaid_grade: float
    fernandez_huerta_score: float | None = None
    avg_sentence_words: float
    upstream_glossary_bundle_sha256: str
    subset_sha256_verified: bool
    dropped_facts: list[str] = Field(default_factory=list)
    issues: list[NoticeLintIssue] = Field(default_factory=list)


def _round_half_up_2(value: float) -> float:
    return math.floor(value * 100 + 0.5) / 100


@lru_cache(maxsize=1)
def load_verified_glossary_subset() -> dict[str, Any]:
    """Loads and cryptographically verifies the 61-jurisdiction Glossary v4.0.0 peer subset."""
    raw = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    if raw.get("upstream_schema_version") != "4.0.0" or raw.get("lint_spec", {}).get("schema_version") != "4.0.0":
        raise RuntimeError("Glossary subset schema_version must be '4.0.0'.")
    if "jurisdiction_overrides" in raw:
        raise RuntimeError("Legacy jurisdiction_overrides found in Glossary v4 subset; peer entries required.")
    expected_sha = str(raw["subset_sha256"])
    check_copy = {k: v for k, v in raw.items() if k != "subset_sha256"}
    canonical = json.dumps(check_copy, indent=2, sort_keys=True, ensure_ascii=True).encode("utf-8")
    actual_sha = hashlib.sha256(canonical).hexdigest()
    if actual_sha != expected_sha:
        raise RuntimeError(
            f"Glossary v4 subset SHA-256 mismatch (expected {expected_sha}, got {actual_sha})."
        )
    return dict(raw)


def count_syllables_en(word: str, overrides: dict[str, int]) -> int:
    cleaned = re.sub(r"[^a-z]", "", word.lower())
    if not cleaned:
        return 0
    if cleaned in overrides:
        return int(overrides[cleaned])
    if len(cleaned) <= 3:
        return 1
    stem = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", cleaned)
    stem = re.sub(r"^y", "", stem)
    groups = re.findall(r"[aeiouy]{1,2}", stem)
    return max(1, len(groups))


def count_syllables_es(word: str) -> int:
    cleaned = _ES_SILENT_U_RX.sub("", _ES_LETTERS_RX.sub("", word.lower()))
    if not cleaned:
        return 0
    return max(1, len(_ES_GROUPS_RX.findall(cleaned)))


def compute_readability_v3(text: str, language: str, spec: dict[str, Any]) -> dict[str, Any]:
    norm = unicodedata.normalize("NFC", text or "")
    is_es = language.lower().startswith("es")
    words = _WORD_RX.findall(norm)
    spans = split_sentence_spans_with(norm, list(spec.get("sentence_abbreviations", [])))
    if not words:
        return {
            "language": "es" if is_es else "en",
            "words": 0,
            "sentences": 0,
            "syllables": 0,
            "avg_sentence_words": 0.0,
            "flesch_kincaid_grade": 0.0,
            "fernandez_huerta_score": 100.0 if is_es else None,
            "meets_plain_target": True,
        }
    n_sent = max(1, len(spans))
    n_words = len(words)
    overrides = dict(spec.get("syllable_overrides_en", {}))
    syllables = sum(count_syllables_es(w) if is_es else count_syllables_en(w, overrides) for w in words)
    asl = n_words / n_sent
    asw = syllables / n_words
    en_cfg = spec["readability_targets"]["en"]
    fk_raw = float(en_cfg["asl_weight"]) * asl + float(en_cfg["asw_weight"]) * asw + float(en_cfg["intercept"])
    fk_score = _round_half_up_2(max(0.0, fk_raw))
    if is_es:
        es_cfg = spec["readability_targets"]["es"]
        fh_score = _round_half_up_2(
            float(es_cfg["intercept"]) - float(es_cfg["asw_weight"]) * asw - float(es_cfg["asl_weight"]) * asl
        )
        meets = fh_score >= float(es_cfg["min_score"]) and asl <= float(es_cfg["max_avg_sentence_words"])
        return {
            "language": "es",
            "words": n_words,
            "sentences": n_sent,
            "syllables": syllables,
            "avg_sentence_words": _round_half_up_2(asl),
            "flesch_kincaid_grade": fk_score,
            "fernandez_huerta_score": fh_score,
            "meets_plain_target": meets,
        }
    meets = fk_score <= float(en_cfg["max_grade"]) and asl <= float(en_cfg["max_avg_sentence_words"])
    return {
        "language": "en",
        "words": n_words,
        "sentences": n_sent,
        "syllables": syllables,
        "avg_sentence_words": _round_half_up_2(asl),
        "flesch_kincaid_grade": fk_score,
        "fernandez_huerta_score": None,
        "meets_plain_target": meets,
    }


def extract_preserved_tokens(text: str, spec: dict[str, Any]) -> dict[str, list[str]]:
    pats = spec["preservation_patterns"]
    working = unicodedata.normalize("NFC", text or "")
    out: dict[str, list[str]] = {}
    for group in ("citations", "dates", "numbers"):
        rx = re.compile(pats[group[:-1]])
        found = [m.group(0) for m in rx.finditer(working)]
        out[group] = sorted(set(found))
        working = rx.sub(lambda m: " " * len(m.group(0)), working)
    return out


def normalize_preserved_token(group: str, value: str) -> str:
    v = re.sub(r"\s+", " ", value.strip())
    if group == "citations":
        return re.sub(r"C\.F\.R\.", "CFR", v).replace("Section ", "").replace("sec. ", "")
    if group == "numbers":
        return v.replace(",", "")
    if group == "dates":
        m_iso = _DATE_ISO_RX.match(v)
        if m_iso:
            return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
        m_w = _DATE_WORDS_RX.match(v)
        if m_w and m_w.group(1)[:3].lower() in _MONTHS_SHORT:
            mo = _MONTHS_SHORT[m_w.group(1)[:3].lower()]
            dy = int(m_w.group(2))
            yr = m_w.group(3)
            return f"{int(yr):04d}-{mo:02d}-{dy:02d}" if yr else f"{mo:02d}-{dy:02d}"
        m_s = _DATE_SLASH_RX.match(v)
        if m_s:
            mo, dy, yr = int(m_s.group(1)), int(m_s.group(2)), m_s.group(3)
            if yr and len(yr) == 2:
                yr = "20" + yr
            return f"{int(yr):04d}-{mo:02d}-{dy:02d}" if yr else f"{mo:02d}-{dy:02d}"
    return v


def validate_spanish_contraction_swaps(spec: dict[str, Any]) -> list[str]:
    """Verifies Spanish preposition contractions ('al', 'del') are preserved in inflected_substitutions_es."""
    errors: list[str] = []
    contracted = ("al", "del")
    for item in spec.get("inflected_substitutions_es", []):
        if item.get("grammar") == "preposition":
            src_last = str(item["from"]).split()[-1] in contracted
            dst_last = str(item["to"]).split()[-1] in contracted
            if src_last != dst_last:
                errors.append(f"Spanish preposition swap '{item['from']}' -> '{item['to']}' breaks contraction")
    return errors


def _mask_citations_and_quotes_v3(text: str, spec: dict[str, Any]) -> str:
    working = _QUOTED_RX.sub(lambda m: " " * len(m.group(0)), text)
    cite_rx = re.compile(spec["preservation_patterns"]["citation"])
    working = cite_rx.sub(lambda m: " " * len(m.group(0)), working)
    terms_of_art = list(spec.get("terms_of_art", []))
    if terms_of_art:
        alts = "|".join(re.escape(t) for t in terms_of_art)
        toa_rx = re.compile(rf"(?<![A-Za-z0-9_])(?:{alts})(?![A-Za-z0-9_])", re.IGNORECASE)
        working = toa_rx.sub(lambda m: " " * len(m.group(0)), working)
    return working


def lint_notice_text(
    resident_paragraphs: list[str],
    language: Literal["en", "es"] = "en",
    jurisdiction: str = "ALL",
    reference_source_text: str | None = None,
) -> NoticeLintReport:
    """
    Evaluates resident notice paragraphs (English or Spanish) against the SHA-256 verified
    Plain Language Public Benefits Glossary v4.0.0 lint_spec, enforcing readability,
    jurisdiction-excluded program guards (such as SNAP/ABAWD in Puerto Rico), and
    token-level citation/date/number preservation.
    """
    subset = load_verified_glossary_subset()
    spec = subset["lint_spec"]
    is_es = language == "es"
    issues: list[NoticeLintIssue] = []

    joined = unicodedata.normalize("NFC", " ".join(p.strip() for p in resident_paragraphs if p.strip()))
    masked = _mask_citations_and_quotes_v3(joined, spec)
    lower_joined = joined.lower()

    # 1. Jurisdiction-excluded program check (e.g., mainland SNAP/ABAWD in pr -> PAN under 7 U.S.C. 2028)
    if jurisdiction not in ("ALL", "us"):
        for entry in subset["entries"]:
            if entry.get("jurisdiction_code") != "us" or jurisdiction not in entry.get("not_used_in", []):
                continue
            tokens = list(entry.get("jurisdiction_mismatch_tokens", [])) + list(entry.get("match_tokens", []))
            for tok in tokens:
                if len(tok) < 3:
                    continue
                flags = 0 if (tok.isupper() and any(c.isalpha() for c in tok)) else re.IGNORECASE
                rx = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", flags)
                m = rx.search(masked)
                if m:
                    issues.append(
                        NoticeLintIssue(
                            rule_id=f"jurisdiction_mismatch:{jurisdiction}:{entry['entry_id']}",
                            severity="error",
                            message=(
                                f"'{m.group(0)}' does not apply in '{jurisdiction}'. "
                                "Use 'Programa de Asistencia Nutricional (PAN)' under 7 U.S.C. 2028."
                                if jurisdiction == "pr" and entry.get("canonical_domain") == "SNAP"
                                else f"'{m.group(0)}' does not apply in '{jurisdiction}'."
                            ),
                        )
                    )
                    break

    # 2. Corporate / bureaucratic banned buzzwords
    for bw in spec.get("banned_buzzwords", []):
        if re.search(rf"\b{re.escape(bw)}\b", masked, flags=re.IGNORECASE):
            issues.append(
                NoticeLintIssue(
                    rule_id=f"banned_buzzword:{bw}",
                    severity="error",
                    message=f"Banned buzzword '{bw}' found in resident notice copy.",
                )
            )

    # 3. Bare acronyms without plain explanation
    for acr, meta in spec.get("bare_acronyms", {}).items():
        if jurisdiction == "pr" and acr == "SNAP":
            continue
        rx_acr = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(acr)}(?![A-Za-z0-9_])")
        if rx_acr.search(masked):
            if str(meta.get("plain", "")).lower() in lower_joined or str(meta.get("expansion", "")).lower() in lower_joined:
                continue
            sev: Literal["error", "warning", "info"] = (
                "error" if meta.get("severity") == "error" else "warning"
            )
            issues.append(
                NoticeLintIssue(
                    rule_id=f"bare_acronym:{acr}",
                    severity=sev,
                    message=f"Spell out '{meta.get('plain')}' instead of bare '{acr}'.",
                )
            )

    # 4. Formal words & legalese (EN or ES)
    legalese_list = spec.get("legalese_terms_es", []) if is_es else spec.get("legalese_terms", [])
    for item in legalese_list:
        pat = item.get("pattern") or rf"(?<![A-Za-z0-9_]){re.escape(str(item['term']))}(?![A-Za-z0-9_])"
        if item.get("negative_lookahead"):
            pat = pat + f"(?!{item['negative_lookahead']})"
        if re.search(pat, masked, flags=re.IGNORECASE):
            issues.append(
                NoticeLintIssue(
                    rule_id=f"legalese:{item['term']}",
                    severity="warning",
                    message=f"Replace formal wording '{item['term']}' with '{item['suggestion']}'.",
                )
            )

    sub_list = spec.get("inflected_substitutions_es", []) if is_es else spec.get("inflected_substitutions", [])
    for sub_rule in sub_list:
        src_phrase = str(sub_rule["from"])
        neg = "".join(
            f"(?!{sub_rule[k]})" for k in ("negative_lookahead", "skip_before") if sub_rule.get(k)
        )
        need = f"(?={sub_rule['only_before']})" if sub_rule.get("only_before") else ""
        if sub_rule.get("only_after"):
            before = f"(?:{sub_rule['only_after']})\\s+"
            rx_s = rf"(?<![A-Za-z0-9_]){before}({re.escape(src_phrase)})(?![A-Za-z0-9_]){neg}{need}"
            if re.search(rx_s, masked, flags=re.IGNORECASE):
                issues.append(
                    NoticeLintIssue(
                        rule_id=f"bureaucratic_term:{src_phrase}",
                        severity="error",
                        message=f"Use '{sub_rule['to']}' instead of '{src_phrase}'.",
                    )
                )
        else:
            skip_a = f"((?:{sub_rule['skip_after']})\\s+)?" if sub_rule.get("skip_after") else "()"
            rx_s = rf"(?<![A-Za-z0-9_]){skip_a}({re.escape(src_phrase)})(?![A-Za-z0-9_]){neg}{need}"
            for m_sub in re.finditer(rx_s, masked, flags=re.IGNORECASE):
                if m_sub.group(1):
                    continue
                issues.append(
                    NoticeLintIssue(
                        rule_id=f"bureaucratic_term:{src_phrase}",
                        severity="error",
                        message=f"Use '{sub_rule['to']}' instead of '{src_phrase}'.",
                    )
                )
                break

    # 5. Fact preservation check (citations, dates, numbers)
    dropped_facts: list[str] = []
    if reference_source_text:
        src_tok = extract_preserved_tokens(reference_source_text, spec)
        out_tok = extract_preserved_tokens(joined, spec)
        for group in ("citations", "dates", "numbers"):
            kept = {normalize_preserved_token(group, v) for v in out_tok[group]}
            for val in src_tok[group]:
                if normalize_preserved_token(group, val) not in kept:
                    dropped_facts.append(val)
                    issues.append(
                        NoticeLintIssue(
                            rule_id=f"dropped_fact:{val}",
                            severity="error",
                            message=f"Notice rendering dropped '{val}' ({group}) from reference facts.",
                        )
                    )

    # 6. Readability gate (English FK <= 6.0; Spanish Fernandez-Huerta >= 60.0; ASL <= 20.0)
    read_res = compute_readability_v3(masked, language, spec)
    asl = float(read_res["avg_sentence_words"])
    fk_grade = float(read_res["flesch_kincaid_grade"])
    fh_score = read_res["fernandez_huerta_score"]

    if asl > 20.0:
        issues.append(
            NoticeLintIssue(
                rule_id="max_avg_sentence_words",
                severity="error",
                message=f"Average sentence length {asl:.2f} exceeds 20.0 words.",
            )
        )
    if is_es:
        if fh_score is not None and float(fh_score) < 60.0:
            issues.append(
                NoticeLintIssue(
                    rule_id="fernandez_huerta_score",
                    severity="error",
                    message=f"Spanish Fernandez-Huerta score {fh_score:.2f} is below 60.0 minimum.",
                )
            )
    else:
        if fk_grade > 6.0:
            issues.append(
                NoticeLintIssue(
                    rule_id="flesch_kincaid_grade",
                    severity="error",
                    message=f"Flesch-Kincaid grade {fk_grade:.2f} exceeds 6.0 target.",
                )
            )

    errors = [i for i in issues if i.severity == "error"]
    return NoticeLintReport(
        passed=(len(errors) == 0),
        schema_version="4.0.0",
        language="es" if is_es else "en",
        flesch_kincaid_grade=fk_grade,
        fernandez_huerta_score=float(fh_score) if fh_score is not None else None,
        avg_sentence_words=asl,
        upstream_glossary_bundle_sha256=str(subset["upstream_bundle_sha256"]),
        subset_sha256_verified=True,
        dropped_facts=dropped_facts,
        issues=issues,
    )
