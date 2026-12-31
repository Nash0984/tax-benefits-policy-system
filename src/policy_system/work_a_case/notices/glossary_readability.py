from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from policy_system.work_a_case.notices.glossary_repo import GlossaryRepositoryV4

from policy_system.work_a_case.notices.glossary_repo import (
    BANNED_PUBLIC_WORD_HASHES,
    PRIVATE_HOST_RX,
    PROSE_THRESHOLD_PATTERNS,
    GlossaryRepositoryV4,
)


def banned_words_in(raw: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", raw.lower())
    found: list[str] = []
    for i, word in enumerate(words):
        for phrase in (word, f"{word} {words[i + 1]}" if i + 1 < len(words) else None):
            if phrase and phrase not in found and hashlib.sha256(phrase.encode()).hexdigest() in BANNED_PUBLIC_WORD_HASHES:
                found.append(phrase)
    return found


def public_text_problems(name: str, raw: str) -> list[str]:
    errs = [f"{name}: contains a banned word or name ('{w}')" for w in banned_words_in(raw)]
    m = PRIVATE_HOST_RX.search(raw)
    if m:
        errs.append(f"{name}: contains private link host '{m.group(0)}'")
    if "\u2014" in raw or "\u2013" in raw:
        errs.append(f"{name}: contains an em or en dash")
    if any(ord(ch) >= 128 for ch in raw):
        errs.append(f"{name}: contains a non-ASCII character")
    return errs


def _check_prose_hygiene(label: str, text: str) -> list[str]:
    errs: list[str] = []
    if "\u2014" in text or "\u2013" in text:
        errs.append(f"{label}: contains forbidden em or en dash")
    if any(ord(ch) >= 128 for ch in text):
        errs.append(f"{label}: contains non-ASCII character")
    for rx, reason in PROSE_THRESHOLD_PATTERNS:
        m = rx.search(text)
        if m:
            errs.append(f"{label}: contains {reason} ('{m.group(0)}')")
    return errs


# ---------------------------------------------------------------------------
# Isomorphic Text Engine (kept in strict lockstep with lint_engine.js)
# ---------------------------------------------------------------------------

_WORD_RX = re.compile(r"(?:[^\W_]|')+")
_SENTENCE_END_RX = re.compile(r"[.!?]+[\"')\]]*(?=[ \t\r\n\f\v]|\Z)|\n")
_ABBR_PREV_RX = re.compile(r"[A-Za-z0-9.]")
_ES_LETTERS_RX = re.compile("[^a-z\u00f1\u00e1\u00e9\u00ed\u00f3\u00fa\u00fc]")
_ES_SILENT_U_RX = re.compile("(?<=[gq])u(?=[ei\u00e9\u00ed])")
_ES_GROUPS_RX = re.compile(
    "[iu\u00fc][aeo\u00e1\u00e9\u00f3]|[aeo\u00e1\u00e9\u00f3][iu\u00fc]|[iu\u00fc][iu\u00fc]|[aeiou\u00e1\u00e9\u00ed\u00f3\u00fa\u00fc]"
)
_QUOTED_RX = re.compile(r'"[^"]*"')
_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}


def round_half_up_2(value: float) -> float:
    return math.floor(value * 100 + 0.5) / 100


CROSS_STATE_SHARED_SYSTEM_TOKENS = frozenset({"IES"})
CROSS_STATE_ALLOWED_BY_JURISDICTION: dict[str, frozenset[str]] = {
    "US-VA": frozenset({"FAMIS"}),
    "US-NJ": frozenset({"FAMIS"}),
    "US-MA": frozenset({"BEACON"}),
    "US-VT": frozenset({"BEACON"}),
    "US-ME": frozenset({"ACES"}),
    "US-WA": frozenset({"ACES"}),
}


def is_case_sensitive_match_token(tok: str, entry: dict[str, Any] | None = None) -> bool:
    if entry and entry.get("canonical_domain") == "State Benefit Systems":
        return True
    if tok.isupper() and any(ch.isalpha() for ch in tok):
        return True
    # camelCase, or two capitals then a lowercase letter ("SNAPed"). Two capitals are enough:
    # any longer run of capitals before a lowercase letter ends in two capitals as well.
    if re.search(r"[a-z][A-Z]|[A-Z]{2}[a-z]", tok):
        return True
    return False


def build_escaped_pattern(term_text: str, case_sensitive: bool = False) -> re.Pattern[str]:
    escaped = re.escape(term_text.strip())
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", flags)


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def split_sentence_spans(text: str, spec: dict[str, Any]) -> list[tuple[int, int]]:
    """Splits text into sentence spans without breaking on listed abbreviations or decimals."""
    return split_sentence_spans_with(text, spec["sentence_abbreviations"])


def split_sentence_spans_with(text: str, abbreviations: list[str]) -> list[tuple[int, int]]:
    """Sentence spans for a given abbreviation list; shared by the notice and glossary checks."""
    cuts: list[int] = []
    for m in _SENTENCE_END_RX.finditer(text):
        if m.group(0) == ".":
            prefix = text[: m.end()]
            is_abbr = False
            for abbr in abbreviations:
                if prefix.endswith(abbr):
                    start = m.end() - len(abbr)
                    if start == 0 or not _ABBR_PREV_RX.match(text[start - 1]):
                        is_abbr = True
                        break
            if is_abbr:
                continue
        cuts.append(m.end())
    spans: list[tuple[int, int]] = []
    start = 0
    for cut in cuts + [len(text)]:
        seg = text[start:cut]
        lead = len(seg) - len(seg.lstrip())
        trail = len(seg.rstrip())
        if trail > lead and _WORD_RX.search(seg):
            spans.append((start + lead, start + trail))
        start = cut
    return spans


def count_syllables_en(word: str, overrides: dict[str, int]) -> int:
    cleaned = re.sub(r"[^a-z]", "", word.lower())
    if not cleaned:
        return 0
    if cleaned in overrides:
        return overrides[cleaned]
    if len(cleaned) <= 3:
        return 1
    stem = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", cleaned)
    stem = re.sub(r"^y", "", stem)
    groups = re.findall(r"[aeiouy]{1,2}", stem)
    return max(1, len(groups))


def count_syllables_es(word: str) -> int:
    """Counts Spanish syllables. Accented i and u break a diphthong; n with tilde is a consonant;
    the u in que, qui, gue, and gui is silent."""
    cleaned = _ES_SILENT_U_RX.sub("", _ES_LETTERS_RX.sub("", word.lower()))
    if not cleaned:
        return 0
    return max(1, len(_ES_GROUPS_RX.findall(cleaned)))


def compute_readability_v4(text: str, lang: str, spec: dict[str, Any]) -> dict[str, Any]:
    text = normalize_text(text)
    is_es = lang.lower().startswith("es")
    words = _WORD_RX.findall(text)
    sentences = split_sentence_spans(text, spec)
    base = {"language": "es" if is_es else "en", "target_applies": True}
    if not words:
        return {
            **base,
            "words": 0,
            "sentences": 0,
            "syllables": 0,
            "avg_sentence_words": 0.0,
            "score": 100.0 if is_es else 0.0,
            "meets_plain_target": True,
        }
    n_sent = max(1, len(sentences))
    n_words = len(words)
    overrides = spec["syllable_overrides_en"]
    syllables = sum(count_syllables_es(w) if is_es else count_syllables_en(w, overrides) for w in words)
    asl = n_words / n_sent
    asw = syllables / n_words
    if is_es:
        cfg = spec["readability_targets"]["es"]
        score = round_half_up_2(cfg["intercept"] - cfg["asw_weight"] * asw - cfg["asl_weight"] * asl)
        meets = score >= cfg["min_score"] and asl <= cfg["max_avg_sentence_words"]
    else:
        cfg = spec["readability_targets"]["en"]
        raw = cfg["asl_weight"] * asl + cfg["asw_weight"] * asw + cfg["intercept"]
        score = round_half_up_2(max(0.0, raw))
        meets = score <= cfg["max_grade"] and asl <= cfg["max_avg_sentence_words"]
    return {
        **base,
        "words": n_words,
        "sentences": n_sent,
        "syllables": syllables,
        "avg_sentence_words": round_half_up_2(asl),
        "score": score,
        "meets_plain_target": meets,
    }


def _citation_rx(spec: dict[str, Any]) -> re.Pattern[str]:
    return re.compile(spec["preservation_patterns"]["citation"])


def _terms_of_art_rx(spec: dict[str, Any]) -> re.Pattern[str]:
    """Matches the legal terms of art in lint_spec.json, such as 'termination of parental rights'.
    The checker does not flag words inside them, and the fix button does not change them."""
    terms = spec.get("terms_of_art", [])
    if not terms:
        return re.compile(r"(?!)")
    alts = "|".join(re.escape(t) for t in terms)
    return re.compile(rf"(?<![A-Za-z0-9_])(?:{alts})(?![A-Za-z0-9_])", re.IGNORECASE)


def _substitution_rx(item: dict[str, Any]) -> re.Pattern[str]:
    """Builds the pattern for one safe word swap.

    Group 1 holds the words before the match: a required phrase from only_after (such as 'benefits will'
    before 'be terminated'), or an optional word from skip_after that turns the swap off. Group 2 holds the
    matched words. only_before is what must follow (such as a benefit as the object of 'terminate', so
    'terminated you' is never changed). negative_lookahead (a different sense, such as 'furnished apartment')
    and skip_before (a swap that would break the grammar, such as 'furnish you with') turn the swap off by
    what follows.
    """
    esc = re.escape(item["from"])
    neg = "".join(f"(?!{item[k]})" for k in ("negative_lookahead", "skip_before") if item.get(k))
    need = f"(?={item['only_before']})" if item.get("only_before") else ""
    if item.get("only_after"):
        before = f"((?:{item['only_after']})\\s+)"
    elif item.get("skip_after"):
        before = f"((?:{item['skip_after']})\\s+)?"
    else:
        before = "()"
    return re.compile(rf"(?<![A-Za-z0-9_]){before}({esc})(?![A-Za-z0-9_]){neg}{need}", re.IGNORECASE)


def _protected_blanked(text: str, spec: dict[str, Any]) -> str:
    """Blanks quoted text, citations, and legal terms of art with spaces, so offsets stay the same."""
    blank = lambda m: " " * len(m.group(0))  # noqa: E731
    working = _QUOTED_RX.sub(blank, text)
    working = _citation_rx(spec).sub(blank, working)
    return _terms_of_art_rx(spec).sub(blank, working)


def find_swaps(text: str, spec: dict[str, Any], language: str = "en") -> list[dict[str, Any]]:
    """Lists the safe word swaps the fix button will make, in text order.

    Each swap has start and end offsets in the normalized text, the words matched, and the replacement.
    Swaps run in lint_spec.json order, and a later swap never overlaps an earlier one.
    """
    working = normalize_text(text)
    masked = _protected_blanked(working, spec)
    is_es = str(language or "en").lower().startswith("es")
    taken: list[dict[str, Any]] = []
    for item in spec["inflected_substitutions_es"] if is_es else spec["inflected_substitutions"]:
        skip_prefix = not item.get("only_after")
        for m in _substitution_rx(item).finditer(masked):
            # A word in skip_after just before the match means the swap would change the meaning or break the grammar.
            if skip_prefix and m.group(1):
                continue
            start, end = m.start(2), m.end(2)
            if any(start < t["end"] and t["start"] < end for t in taken):
                continue
            orig = working[start:end]
            target = item["to"]
            if orig.isupper() and any(ch.isalpha() for ch in orig):
                out = target.upper()
            elif orig[0].isupper():
                out = target[0].upper() + target[1:]
            else:
                out = target
            taken.append({"start": start, "end": end, "matched": orig, "replacement": out})
    return sorted(taken, key=lambda t: t["start"])


def apply_inflected_rewrites(text: str, spec: dict[str, Any], language: str = "en") -> dict[str, Any]:
    """Applies the safe word swaps in lint_spec.json for the language. Quoted text, citations, and terms of art stay."""
    working = normalize_text(text)
    swaps = find_swaps(working, spec, language)
    for sw in reversed(swaps):
        working = working[:sw["start"]] + sw["replacement"] + working[sw["end"]:]
    return {"rewritten_text": working, "replacement_count": len(swaps)}


def extract_preserved_tokens(text: str, spec: dict[str, Any]) -> dict[str, list[str]]:
    """Finds citations, then dates, then numbers. Each found item is masked before the next search."""
    pats = spec["preservation_patterns"]
    working = normalize_text(text)
    out: dict[str, list[str]] = {}
    for group in ("citations", "dates", "numbers"):
        rx = re.compile(pats[group[:-1]])
        found = [m.group(0) for m in rx.finditer(working)]
        out[group] = sorted(set(found))
        working = rx.sub(lambda m: " " * len(m.group(0)), working)
    return out


_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DATE_WORDS_RX = re.compile(r"^([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$")
_DATE_ISO_RX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATE_SLASH_RX = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$")


def normalize_preserved(group: str, value: str) -> str:
    """Puts a citation, date, or number in one form, so a change of format alone is not reported as a dropped fact."""
    v = re.sub(r"\s+", " ", value.strip())
    if group == "citations":
        return re.sub(r"C\.F\.R\.", "CFR", v).replace("Section ", "")
    if group == "numbers":
        if re.search(r"[-() .]", v.replace(".", "", 1) if v.startswith("$") else v) and len(re.sub(r"\D", "", v)) >= 10:
            return re.sub(r"\D", "", v)
        return v.replace(",", "")
    if group == "dates":
        year = month = day = None
        m = _DATE_WORDS_RX.match(v)
        if m and m.group(1)[:3].lower() in _MONTHS:
            month, day, year = _MONTHS[m.group(1)[:3].lower()], int(m.group(2)), m.group(3)
        if month is None:
            m = _DATE_ISO_RX.match(v)
            if m:
                year, month, day = m.group(1), int(m.group(2)), int(m.group(3))
        if month is None:
            m = _DATE_SLASH_RX.match(v)
            if m:
                month, day, year = int(m.group(1)), int(m.group(2)), m.group(3)
                if year and len(year) == 2:
                    year = "20" + year
        if month is None:
            return v
        md = f"{month:02d}-{day:02d}"
        return f"{int(year):04d}-{md}" if year else md
    return v


def _blank_quotes(text: str) -> str:
    return _QUOTED_RX.sub(lambda m: " " * len(m.group(0)), text)


def detect_program_contexts(text: str, spec: dict[str, Any]) -> list[str]:
    """Names the programs a text is about, from the program words in lint_spec.json."""
    return sorted(k for k, pat in spec.get("program_contexts", {}).items() if re.search(pat, text, re.IGNORECASE))




def select_citations(
    repo: GlossaryRepositoryV4,
    entry_id: str,
    contexts: list[str],
    jurisdiction_code: str = "ALL",
) -> list[dict[str, str]]:
    binds = repo.bindings_by_entry.get(entry_id, [])
    if not binds:
        return []
    entry = repo.entries_by_id.get(entry_id)
    # For a local jurisdiction entry, put the jurisdiction agency binding first, followed by statute/federal.
    if entry and entry["jurisdiction_code"] != "US":
        out_local: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for b in binds:
            if b["authority_url"] not in seen_urls:
                seen_urls.add(b["authority_url"])
                out_local.append({"label": b["citation_label"], "url": b["authority_url"]})
        return out_local

    specific = [b for b in binds if b.get("program_context", "GENERAL") != "GENERAL"]
    prog_groups: list[str] = []
    for b in specific:
        if b["program_context"] not in prog_groups:
            prog_groups.append(b["program_context"])

    chosen_binds: list[dict[str, Any]]
    if len(prog_groups) <= 1:
        chosen_binds = [binds[0]]
    else:
        matched = [p for p in prog_groups if p in contexts]
        wanted = matched or prog_groups
        chosen_binds = []
        seen_p: set[str] = set()
        for b in specific:
            pc = b["program_context"]
            if pc in wanted and pc not in seen_p:
                seen_p.add(pc)
                chosen_binds.append(b)

    out = [{"label": b["citation_label"], "url": b["authority_url"]} for b in chosen_binds]
    # When a concrete jurisdiction is selected and a verified local entry replaces this federal entry, append its agency link.
    if jurisdiction_code not in ("ALL", "US"):
        for rep in repo.replacements_index.get((entry_id, jurisdiction_code), []):
            if rep["verification_status"] == "verified":
                for rb in repo.bindings_by_entry.get(rep["entry_id"], []):
                    if rb["binding_role"] == "jurisdiction_agency" and all(c["url"] != rb["authority_url"] for c in out):
                        out.append({"label": rb["citation_label"], "url": rb["authority_url"]})
    return out


def _cite_fields(cites: list[dict[str, str]]) -> dict[str, Any]:
    if not cites:
        return {}
    return {"citation": cites[0]["label"], "url": cites[0]["url"], "citations": cites}



_SCHEDULE_CUE_RX = re.compile(
    r"\b(?:max(?:imum)?|up\s+to|limit|ceiling|threshold|guideline|standard|rate|credit|table|schedule|person|people|individual|couple|child(?:ren)?|household\s+of|family\s+of|added\s+person|additional\s+person)\b",
    re.IGNORECASE,
)
_DOLLAR_TOKEN_RX = re.compile(r"\$\d[\d,]*(?:\.\d+)?")
_SNAP_CUE_RX = re.compile(r"\b(?:SNAP|Supplemental\s+Nutrition\s+Assistance\s+Program|food\s+(?:help|stamps?|benefits?)|allotment)\b", re.IGNORECASE)
_FPL_SENT_RX = re.compile(r"\b(?:poverty|FPL)\b", re.IGNORECASE)
_GROSS_INC_RX = re.compile(r"\bgross\s+(?:monthly\s+)?income\b", re.IGNORECASE)
_NET_INC_RX = re.compile(r"\bnet\s+(?:monthly\s+)?income\b", re.IGNORECASE)
_MAX_ALLOT_SENT_RX = re.compile(
    r"\b(?:max(?:imum)?[^.?!]*\b(?:SNAP|allotment|food\s+benefit|monthly\s+benefit)|(?:SNAP|allotment)\s+(?:max(?:imum)?|limit|schedule|table)|each\s+added\s+person)\b",
    re.IGNORECASE,
)
_SSI_FBR_SENT_RX = re.compile(r"\b(?:SSI|Supplemental\s+Security\s+Income|Federal\s+Benefit\s+Rate|FBR)\b", re.IGNORECASE)
_SGA_WORD_RX = re.compile(r"\b(?:SGA|substantial\s+gainful\s+activity)\b", re.IGNORECASE)
_SGA_NON_BLIND_SENT_RX = re.compile(
    r"\b(?:non-blind[^.?!]*\b(?:SGA|substantial\s+gainful\s+activity)|(?:SGA|substantial\s+gainful\s+activity)\s+(?:limit|threshold|monthly\s+limit|amount))\b",
    re.IGNORECASE,
)
_EITC_WORD_RX = re.compile(r"\b(?:EITC|Earned\s+Income\s+Tax\s+Credit)\b", re.IGNORECASE)
_INVEST_INC_RX = re.compile(r"\binvestment\s+income\b", re.IGNORECASE)
_FLSA_MIN_WAGE_RX = re.compile(r"\bfederal\s+minimum\s+wage\b", re.IGNORECASE)
_HOURLY_UNIT_TAIL_RX = re.compile(r"^\s*(?:an?\s+hour|per\s+hour|/hr\b|/hour\b)", re.IGNORECASE)
_MONTHLY_UNIT_TAIL_RX = re.compile(r"^\s*(?:a\s+month|per\s+month|each\s+month|monthly\b|/mo\b)", re.IGNORECASE)
_SINGLE_AUDIT_RX = re.compile(r"\b(?:Single\s+Audit|200\.501)\b", re.IGNORECASE)
_ADP_PRIOR_RX = re.compile(r"\b(?:95\.611|(?:APD|Advance\s+Planning\s+Document)[^.?!]*\bprior[- ]approval)\b", re.IGNORECASE)
_PA_WPTC_RX = re.compile(r"\b(?:Working\s+Pennsylvanians\s+Tax\s+Credit|Pennsylvania\s+(?:Earned\s+Income\s+Tax\s+Credit|EITC))\b", re.IGNORECASE)
_PCT_TOKEN_RX = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)
_MED_CE_SENT_RX = re.compile(r"\b(?:community\s+engagement|Medicaid[^.?!]*\bwork(?:\s+requirement|\s+rule|\s+hours?)?)\b", re.IGNORECASE)
_SNAP_ABAWD_SENT_RX = re.compile(r"\b(?:ABAWD|able-bodied|SNAP[^.?!]*\b(?:time\s+limit|work\s+rule|work\s+requirement|work-hour))\b", re.IGNORECASE)
_HOURS_MONTH_RX = re.compile(r"\b(\d+)\s+hours?\s+(?:a|per|each)\s+month\b", re.IGNORECASE)
_CE_RESP_CUE_RX = re.compile(r"\b(?:notice\s+of\s+noncompliance|community\s+engagement)\b", re.IGNORECASE)
_CE_RESP_VERB_RX = re.compile(r"\b(?:respond|answer|reply|prove|show|noncompliance)\b", re.IGNORECASE)
_DAYS_TOKEN_RX = re.compile(r"\b(\d+)\s+(calendar\s+|business\s+)?days?\b", re.IGNORECASE)
_MAIL_PRESUMED_RX = re.compile(r"\b(?:mail|receiv\w*|presum\w*)\b", re.IGNORECASE)
_AGE_RANGE_RX = re.compile(r"\bages?\s+(\d{1,2})\s*(?:to|through|-)\s*(\d{1,2})\b", re.IGNORECASE)
_CHILD_AGE_RX = re.compile(
    r"\b(?:child|children|kid|kids)\s+(?:under(?:\s+age)?\s+(\d{1,2})|(?:age\s+)?(\d{1,2})\s+(?:or|and)\s+under)\b",
    re.IGNORECASE,
)
_MED_EXP_RENEW_RX = re.compile(r"\bMedicaid\b", re.IGNORECASE)
_EXPANSION_WORD_RX = re.compile(r"\bexpansion\b", re.IGNORECASE)
_RENEW_WORD_RX = re.compile(r"\b(?:renew\w*|redetermin\w*)\b", re.IGNORECASE)
_RENEW_MONTHS_RX = re.compile(r"\bevery\s+(\d+)\s+months?\b|\b(once\s+a\s+year|annually)\b", re.IGNORECASE)


def _fmt_plain_number(val: float | int) -> str:
    fval = float(val)
    return str(int(fval)) if fval.is_integer() else str(fval)


def _extract_record_pairs(slot: dict[str, Any], rec: dict[str, Any]) -> list[tuple[str, str, float]]:
    vk = slot.get("value_kind")
    out: list[tuple[str, str, float]] = []
    if vk == "household_schedule":
        sched = rec.get("values_by_household_size") or {}
        for k in ("1", "2", "3", "4", "5", "6", "7", "8"):
            if k in sched:
                lbl = "1-person household" if k == "1" else f"{k}-person household"
                out.append((f"hh_{k}", lbl, float(sched[k])))
        if "per_added_person" in rec:
            out.append(("per_added_person", "each added person", float(rec["per_added_person"])))
    elif vk == "individual_and_couple_currency":
        vobj = rec.get("value") or {}
        if "individual" in vobj:
            out.append(("individual", "individual", float(vobj["individual"])))
        if "couple" in vobj:
            out.append(("couple", "couple", float(vobj["couple"])))
    elif vk == "eitc_child_schedule":
        vobj = rec.get("value") or {}
        tiers = (
            ("no_children", "no qualifying children"),
            ("one_child", "1 qualifying child"),
            ("two_children", "2 qualifying children"),
            ("three_or_more_children", "3 or more qualifying children"),
        )
        for t_key, t_lbl in tiers:
            if t_key in vobj:
                out.append((t_key, t_lbl, float(vobj[t_key])))
    elif vk == "currency_cents_or_dollars":
        if "value" in rec and isinstance(rec["value"], (int, float)):
            out.append(("value", slot["label"], float(rec["value"])))
    return out


