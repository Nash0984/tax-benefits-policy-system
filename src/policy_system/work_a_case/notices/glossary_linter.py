from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from policy_system.work_a_case.notices.glossary_repo import GlossaryRepositoryV4

from policy_system.work_a_case.notices.glossary_parameter_audit import (
    audit_caper_completeness,
    audit_draft_parameter_figures,
)
from policy_system.work_a_case.notices.glossary_readability import (
    _ABBR_PREV_RX,
    _ADP_PRIOR_RX,
    _AGE_RANGE_RX,
    _CE_RESP_CUE_RX,
    _CE_RESP_VERB_RX,
    _CHILD_AGE_RX,
    _DATE_ISO_RX,
    _DATE_SLASH_RX,
    _DATE_WORDS_RX,
    _DAYS_TOKEN_RX,
    _DOLLAR_TOKEN_RX,
    _EITC_WORD_RX,
    _ES_GROUPS_RX,
    _ES_LETTERS_RX,
    _ES_SILENT_U_RX,
    _EXPANSION_WORD_RX,
    _FLSA_MIN_WAGE_RX,
    _FPL_SENT_RX,
    _GROSS_INC_RX,
    _HOURLY_UNIT_TAIL_RX,
    _HOURS_MONTH_RX,
    _INVEST_INC_RX,
    _MAIL_PRESUMED_RX,
    _MAX_ALLOT_SENT_RX,
    _MED_CE_SENT_RX,
    _MED_EXP_RENEW_RX,
    _MONTHLY_UNIT_TAIL_RX,
    _MONTHS,
    _NET_INC_RX,
    _PA_WPTC_RX,
    _PCT_TOKEN_RX,
    _QUOTED_RX,
    _RENEW_MONTHS_RX,
    _RENEW_WORD_RX,
    _SCHEDULE_CUE_RX,
    _SENTENCE_END_RX,
    _SEVERITY_RANK,
    _SGA_NON_BLIND_SENT_RX,
    _SGA_WORD_RX,
    _SINGLE_AUDIT_RX,
    _SNAP_ABAWD_SENT_RX,
    _SNAP_CUE_RX,
    _SSI_FBR_SENT_RX,
    _WORD_RX,
    CROSS_STATE_ALLOWED_BY_JURISDICTION,
    CROSS_STATE_SHARED_SYSTEM_TOKENS,
    _blank_quotes,
    _check_prose_hygiene,
    _citation_rx,
    _cite_fields,
    _extract_record_pairs,
    _fmt_plain_number,
    _protected_blanked,
    _substitution_rx,
    _terms_of_art_rx,
    apply_inflected_rewrites,
    banned_words_in,
    build_escaped_pattern,
    compute_readability_v4,
    count_syllables_en,
    count_syllables_es,
    detect_program_contexts,
    extract_preserved_tokens,
    find_swaps,
    is_case_sensitive_match_token,
    normalize_preserved,
    normalize_text,
    public_text_problems,
    round_half_up_2,
    select_citations,
    split_sentence_spans,
)
from policy_system.work_a_case.notices.glossary_repo import (
    GlossaryRepositoryV4,
    format_plain_date,
)


def lint_text_v4(
    text: str,
    repo: GlossaryRepositoryV4,
    mode: str = "resident",
    language: str = "en",
    reference_source_text: str | None = None,
    jurisdiction_code: str = "ALL",
    as_of_date: str = "2026-12-01",
    check_caper: bool = False,
) -> dict[str, Any]:
    spec = repo.lint_spec
    text = normalize_text(text)
    is_es = language.lower().startswith("es")
    jur = jurisdiction_code or "ALL"
    as_of = as_of_date or "2026-12-01"
    lower = text.lower()
    unquoted = _terms_of_art_rx(spec).sub(lambda m: " " * len(m.group(0)), _blank_quotes(text))
    sources = spec.get("finding_sources", {})
    contexts = detect_program_contexts(text, spec)
    order = 0
    tier_a: list[dict[str, Any]] = []
    tier_b: list[dict[str, Any]] = []
    matched_entries_for_params: list[dict[str, Any]] = []

    def _cand(bucket: list[dict[str, Any]], start: int, end: int, finding: dict[str, Any], group: str) -> None:
        nonlocal order
        bucket.append({"start": start, "end": end, "order": order, "group": group, "finding": finding})
        order += 1

    # 1. Jurisdiction-excluded program/term check (runs in both EN and ES when a concrete jurisdiction is picked)
    excluded_entry_ids: set[str] = set()
    if jur not in ("ALL", "US"):
        j_name = repo.jurisdictions_by_code.get(jur, {}).get("select_label", jur)
        for entry in repo.entries:
            if entry["jurisdiction_code"] != "US" or jur not in entry.get("not_used_in", []):
                continue
            excluded_entry_ids.add(entry["entry_id"])
            tokens = list(entry.get("jurisdiction_mismatch_tokens", [])) + list(entry.get("match_tokens", []))
            if not tokens:
                continue
            reps = [r for r in repo.replacements_index.get((entry["entry_id"], jur), []) if r["verification_status"] == "verified"]
            # Special fallback for SNAP overview in US-PR -> point to pr-pan-benefit
            if not reps and entry["entry_id"] == "snap-program" and jur == "US-PR" and "pr-pan-benefit" in repo.entries_by_id:
                reps = [repo.entries_by_id["pr-pan-benefit"]]
            rep_entry = reps[0] if reps else None
            cites = (
                select_citations(repo, rep_entry["entry_id"], contexts, jur)
                if rep_entry
                else select_citations(repo, entry["entry_id"], contexts, jur)
            )
            for tok in tokens:
                if len(tok) < 3:
                    continue
                rx = build_escaped_pattern(tok, case_sensitive=is_case_sensitive_match_token(tok, entry))
                for m in rx.finditer(unquoted):
                    msg = f"'{m.group(0)}' does not apply in {j_name}."
                    sug = (
                        f"Use '{rep_entry['term']}' ('{rep_entry['resident_plain_term']}')."
                        if rep_entry
                        else f"Remove '{m.group(0)}' for {j_name}; check the linked source."
                    )
                    _cand(tier_a, m.start(), m.end(), {
                        "severity": "error",
                        "category": "jurisdiction_mismatch",
                        "matched": m.group(0),
                        "entry_id": rep_entry["entry_id"] if rep_entry else entry["entry_id"],
                        **_cite_fields(cites),
                        "message": msg,
                        "suggestion": sug,
                    }, "jur_mismatch:" + entry["entry_id"])

        local_sys = next(
            (
                e for e in repo.entries
                if e.get("canonical_domain") == "State Benefit Systems"
                and e.get("jurisdiction_code") == jur
                and e.get("verification_status") == "verified"
            ),
            None,
        )
        allowed_here = CROSS_STATE_ALLOWED_BY_JURISDICTION.get(jur, frozenset())
        for entry in repo.entries:
            if entry.get("canonical_domain") != "State Benefit Systems":
                continue
            other_jur = entry["jurisdiction_code"]
            if other_jur in ("US", jur):
                continue
            other_name = repo.jurisdictions_by_code.get(other_jur, {}).get("select_label", other_jur)
            cites = (
                select_citations(repo, local_sys["entry_id"], contexts, jur)
                if local_sys
                else select_citations(repo, entry["entry_id"], contexts, jur)
            )
            for tok in entry["match_tokens"]:
                if len(tok) < 3 or tok in CROSS_STATE_SHARED_SYSTEM_TOKENS or tok in allowed_here:
                    continue
                rx = build_escaped_pattern(tok, case_sensitive=is_case_sensitive_match_token(tok, entry))
                for m in rx.finditer(unquoted):
                    msg = f"'{m.group(0)}' belongs to {other_name} and does not apply in {j_name}."
                    sug = (
                        f"Use '{local_sys['term']}' ('{local_sys['resident_plain_term']}'), or remove '{m.group(0)}'."
                        if local_sys
                        else f"Remove '{m.group(0)}' for {j_name}; check the linked source."
                    )
                    _cand(tier_a, m.start(), m.end(), {
                        "severity": "error",
                        "category": "jurisdiction_mismatch",
                        "matched": m.group(0),
                        "entry_id": local_sys["entry_id"] if local_sys else entry["entry_id"],
                        **_cite_fields(cites),
                        "message": msg,
                        "suggestion": sug,
                    }, "jur_mismatch:" + entry["entry_id"])

    # 2. Bare acronyms
    for acr, meta in spec["bare_acronyms"].items():
        # Skip SNAP bare-acronym check in US-PR if already caught as jurisdiction_mismatch
        if jur == "US-PR" and acr == "SNAP":
            continue
        m_acr = build_escaped_pattern(acr, case_sensitive=True).search(text)
        if not m_acr:
            continue
        if meta["plain"].lower() in lower or meta["expansion"].lower() in lower:
            continue
        _cand(tier_a, m_acr.start(), m_acr.end(), {
            "severity": meta["severity"],
            "category": "bare_acronym",
            "matched": acr,
            "message": f"Acronym '{acr}' appears without its full name or a plain explanation.",
            "suggestion": (
                f"Spell it out: {meta['expansion']}"
                if meta["plain"].lower() == meta["expansion"].lower()
                else f"Spell it out ({meta['expansion']}) or say: {meta['plain']}"
            ),
        }, "acr:" + acr)

    token_exceptions = {
        item["from"].lower(): item["negative_lookahead"]
        for item in spec["inflected_substitutions"]
        if item.get("negative_lookahead")
    }

    # 3. Glossary entries (federal entries + active local entries when jurisdiction matches)
    for entry in repo.entries:
        eid = entry["entry_id"]
        if eid in excluded_entry_ids:
            continue
        ejur = entry["jurisdiction_code"]
        if ejur != "US":
            # Local entry is checked in Checker only when its concrete jurisdiction is selected
            if jur != ejur:
                continue
        if mode == "staff" and entry["primary_layer"] == "Resident & Notice Copy":
            continue
        if build_escaped_pattern(entry["resident_plain_term"]).search(unquoted):
            continue
        cites = select_citations(repo, eid, contexts, jur)
        keep = entry["checker_action"] == "keep_and_explain"
        reps = repo.replacements_index.get((eid, jur), []) if jur not in ("ALL", "US") else []
        local_rep = reps[0] if reps and reps[0]["verification_status"] == "verified" else None
        suggestion = (
            local_rep["resident_plain_term"]
            if local_rep and not entry.get("checker_advice")
            else entry.get("checker_advice") or entry.get("checker_suggestion") or entry["resident_plain_term"]
        )
        matched_any = False
        for tok in entry["match_tokens"]:
            if len(tok) < 3:
                continue
            rx = build_escaped_pattern(tok, case_sensitive=is_case_sensitive_match_token(tok, entry))
            if tok.lower() in token_exceptions:
                rx = re.compile(rx.pattern + f"(?!{token_exceptions[tok.lower()]})", rx.flags)
            for m in rx.finditer(unquoted):
                matched_any = True
                if keep:
                    finding = {
                        "severity": "info",
                        "category": "keep_and_explain",
                        "matched": m.group(0),
                        "entry_id": eid,
                        "concept_id": eid,
                        **_cite_fields(cites),
                        "message": f"Keep '{m.group(0)}'. It is a legal or program term that readers expect. Explain it the first time you use it.",
                        "suggestion": suggestion,
                    }
                else:
                    finding = {
                        "severity": "warning",
                        "category": entry["primary_layer"],
                        "matched": m.group(0),
                        "entry_id": eid,
                        "concept_id": eid,
                        **_cite_fields(cites),
                        "message": f"Replace or explain '{m.group(0)}'.",
                        "suggestion": suggestion,
                    }
                _cand(tier_a, m.start(), m.end(), finding, "entry:" + eid)
        if matched_any and entry.get("parameter_refs"):
            matched_entries_for_params.append(entry)

    # 4. Formal words & legalese
    for item in spec["legalese_terms_es"] if is_es else spec["legalese_terms"]:
        rx = re.compile(item["pattern"], re.IGNORECASE) if item.get("pattern") else build_escaped_pattern(item["term"])
        if item.get("negative_lookahead"):
            rx = re.compile(rx.pattern + f"(?!{item['negative_lookahead']})", rx.flags)
        m_leg = rx.search(unquoted)
        if m_leg:
            finding = {
                "severity": "warning",
                "category": "legalese",
                "matched": m_leg.group(0),
                **_cite_fields([sources["legalese"]] if "legalese" in sources else []),
                "message": (
                    f"'{m_leg.group(0)}' is formal wording. Plain Spanish is easier to read."
                    if is_es
                    else f"'{m_leg.group(0)}' is a formal word. A plainer word is easier to read."
                    if item.get("kind") == "formal"
                    else f"'{m_leg.group(0)}' is legal jargon that plain language guidelines say to avoid."
                ),
                "suggestion": item["suggestion"],
            }
            if item.get("suggestion_lang"):
                finding["suggestion_lang"] = item["suggestion_lang"]
            _cand(tier_a, m_leg.start(), m_leg.end(), finding, "legalese:" + item["term"])

    if not is_es:
        for item in spec["nominalization_patterns"]:
            m_nom = re.compile(item["pattern"], re.IGNORECASE).search(unquoted)
            if m_nom:
                _cand(tier_b, m_nom.start(), m_nom.end(), {
                    "severity": "warning",
                    "category": "hidden_verb",
                    "matched": m_nom.group(0),
                    "message": "Hidden verb. A noun is doing the work of a verb.",
                    "suggestion": item["suggestion"],
                }, "nominal:" + item["pattern"])

    passive_rx = spec["passive_voice_pattern_es"] if is_es else spec["passive_voice_pattern"]
    for m in re.compile(passive_rx, re.IGNORECASE).finditer(unquoted):
        _cand(tier_b, m.start(), m.end(), {
            "severity": "warning",
            "category": "passive_voice",
            "matched": m.group(0),
            **_cite_fields([sources["passive_voice"]] if "passive_voice" in sources else []),
            "message": "Possible passive voice. The reader may not know who acts.",
            "suggestion": (
                "Name who does the action, for example 'suspenderemos' instead of 'ser\u00e1n suspendidos'."
                if is_es
                else "Name who does the action, for example 'We denied' instead of 'was denied'."
            ),
        }, "passive")

    def _rank(c: dict[str, Any]) -> tuple[int, int, int]:
        return (-(c["end"] - c["start"]), _SEVERITY_RANK[c["finding"]["severity"]], c["order"])

    accepted: list[dict[str, Any]] = []
    used_groups: set[str] = set()

    def _overlaps(c: dict[str, Any], pool: list[dict[str, Any]]) -> bool:
        return any(c["start"] < a["end"] and a["start"] < c["end"] for a in pool)

    for c in sorted(tier_a, key=_rank):
        if c["group"] in used_groups or _overlaps(c, accepted):
            continue
        used_groups.add(c["group"])
        accepted.append(c)
    accepted_a = list(accepted)
    for c in sorted(tier_b, key=_rank):
        pool = [a for a in accepted if a not in accepted_a] if c["group"] == "passive" else accepted
        if (c["group"] != "passive" and c["group"] in used_groups) or _overlaps(c, pool):
            continue
        used_groups.add(c["group"])
        accepted.append(c)

    for sw in find_swaps(text, spec, language):
        if any(sw["start"] < a["end"] and a["start"] < sw["end"] for a in accepted_a):
            continue
        finding = {
            "severity": "warning",
            "category": "formal_word",
            "matched": sw["matched"],
            **_cite_fields([sources["legalese"]] if "legalese" in sources else []),
            "message": (
                f"'{sw['matched']}' is formal wording. The fix button changes it to '{sw['replacement']}'."
                if is_es
                else f"'{sw['matched']}' is a formal word. The fix button changes it to '{sw['replacement']}'."
            ),
            "suggestion": sw["replacement"],
        }
        if is_es:
            finding["suggestion_lang"] = "es"
        accepted.append({"start": sw["start"], "end": sw["end"], "order": order, "group": "swap", "finding": finding})
        order += 1

    accepted.sort(key=lambda c: (c["start"], c["order"]))
    findings = [c["finding"] for c in accepted]

    # 5. Sentence-level rules
    emitted: set[str] = set()
    spans = split_sentence_spans(text, spec)
    for idx, (s_start, s_end) in enumerate(spans):
        sent = text[s_start:s_end]
        prev = text[spans[idx - 1][0]:spans[idx - 1][1]] if idx else ""
        for rule in spec["sentence_rules"]:
            group = rule.get("group", rule["rule_id"])
            if group in emitted:
                continue
            if not all(re.search(p, sent, re.IGNORECASE) for p in rule["all_of"]):
                continue
            if rule.get("previous_any_of") and not any(re.search(p, prev, re.IGNORECASE) for p in rule["previous_any_of"]):
                continue
            if any(re.search(p, sent, re.IGNORECASE) or re.search(p, prev, re.IGNORECASE) for p in rule.get("none_of", [])):
                continue
            if any(re.search(p, sent, re.IGNORECASE) for p in rule.get("none_of_in_sentence", [])):
                continue
            emitted.add(group)
            rule_eid = rule.get("entry_id") or rule.get("concept_id")
            findings.append({
                "severity": rule["severity"],
                "category": rule["category"],
                "matched": rule["matched_label"],
                "entry_id": rule_eid,
                "concept_id": rule_eid,
                **_cite_fields(select_citations(repo, rule_eid, contexts, jur)),
                "message": rule["message"],
                "suggestion": rule["suggestion"],
            })

    # 6. Effective-date parameter window check for matched entries
    eff_jur = "US" if jur == "ALL" else jur
    seen_stale_params: set[str] = set()
    for m_entry in matched_entries_for_params:
        for pref in m_entry.get("parameter_refs", []):
            if pref in seen_stale_params:
                continue
            p_res = repo.resolve_parameter(pref, eff_jur, as_of)
            if p_res["status"] != "verified" and p_res.get("out_of_window"):
                seen_stale_params.add(pref)
                slot = repo.params_by_key[pref]
                findings.append({
                    "severity": "warning",
                    "category": "stale_parameter_window",
                    "matched": slot["label"],
                    "entry_id": m_entry["entry_id"],
                    **_cite_fields([{"label": slot["authority_citation"], "url": slot["authority_url"]}]),
                    "message": f"No verified rule value covers {format_plain_date(as_of)} for '{slot['label']}'.",
                    "suggestion": "Verify whether a newer Federal Register or agency update is in effect for that date before sending.",
                })

    # 6b. Audit draft numeric literals (dollars, %, hours, days, ages, renewal months) against parameters.json
    findings.extend(audit_draft_parameter_figures(unquoted, spans, repo, jur, as_of))

    # 7. Fact preservation check
    preservation: dict[str, list[str]] = {"missing_citations": [], "missing_dates": [], "missing_numbers": []}
    if reference_source_text:
        src_tok = extract_preserved_tokens(reference_source_text, spec)
        out_tok = extract_preserved_tokens(text, spec)
        for group in ("citations", "dates", "numbers"):
            kept = {normalize_preserved(group, v) for v in out_tok[group]}
            missing = [v for v in src_tok[group] if normalize_preserved(group, v) not in kept]
            preservation["missing_" + group] = missing
            for val in missing:
                findings.append({
                    "severity": "error",
                    "category": "dropped_fact",
                    "matched": val,
                    "message": f"Rewrite dropped '{val}' ({group}) from the original text.",
                    "suggestion": f"Restore '{val}' exactly.",
                })

    caper = audit_caper_completeness(text, repo, contexts, jur, check_enabled=check_caper)
    if check_caper and _WORD_RX.search(text):
        for elem in caper["elements"]:
            if not elem["present"]:
                c_list = elem.get("citations", [])
                findings.append({
                    "severity": "error",
                    "category": "missing_caper_element",
                    "element_id": elem["element_id"],
                    "matched": f"Missing: {elem['label']}",
                    "entry_id": elem["entry_id"],
                    **_cite_fields(c_list),
                    "message": f"Adverse-action notice checklist: missing '{elem['label']}'.",
                    "suggestion": elem["guidance"],
                })

    readability = compute_readability_v4(text, language, spec)
    if mode == "staff":
        readability["target_applies"] = False
        readability["meets_plain_target"] = True

    return {
        "mode": mode,
        "language": "es" if is_es else "en",
        "jurisdiction_code": jur,
        "as_of_date": as_of,
        "program_contexts": contexts,
        "readability": readability,
        "finding_count": len(findings),
        "error_count": sum(1 for f in findings if f["severity"] == "error"),
        "warning_count": sum(1 for f in findings if f["severity"] == "warning"),
        "info_count": sum(1 for f in findings if f["severity"] == "info"),
        "findings": findings,
        "preservation": preservation,
        "caper_completeness": caper,
    }



_GENERIC_PORTAL_ALIASES = frozenset({
    "eligibility system",
    "case system",
    "benefits portal",
    "state portal",
    "online application",
    "food stamps",
    "cupones",
    "family card",
})

_AMBIGUOUS_PORTAL_TOKENS = frozenset({"IES", "BEACON", "ACES", "FAMIS"})

_DEADLINE_PREFIX_RX = re.compile(
    r"\b(?:before|prior\s+to|by|no\s+later\s+than|until|due|within|furnish|send|submit|return|upload|provide|respond|appeal|request|antes\s+de|previo\s+a|a\s+m\u00e1s\s+tardar)\b",
    re.IGNORECASE,
)
_EFFECTIVE_PREFIX_RX = re.compile(
    r"\b(?:terminate\w*|end\w*|stop\w*|close\w*|cut\w*|reduc\w*|discontinu\w*|expir\w*|effective|starting|beginning|after|subsequent\s+to|terminar\w*|suspender\w*|despu\u00e9s\s+de)\b",
    re.IGNORECASE,
)
_ADVERSE_SIGNAL_RX = re.compile(
    r"\b(?:adverse\s+action|terminat\w*|discontinu\w*|denied|denial|reduc\w*|cut|stop\w*|clos\w*|sanction\w*|disqualif\w*|over-?issuance|overpayment|noncompliance|appeal|fair\s+hearing|terminar\w*|suspender\w*|deneg\w*|apelaci\u00f3n|vista\s+imparcial)\b",
    re.IGNORECASE,
)
_VERIFY_SIGNAL_RX = re.compile(
    r"\b(?:verif\w*|documentation|proof|furnish|pay\s+stubs?|documents?|upload|submit\s+proof|comprobante|documentos|verificaci\u00f3n)\b",
    re.IGNORECASE,
)
_RENEWAL_SIGNAL_RX = re.compile(
    r"\b(?:recertif\w*|redetermin\w*|renewal|renew|ex\s+parte|renovaci\u00f3n|recertificaci\u00f3n)\b",
    re.IGNORECASE,
)
_ALERT_SIGNAL_RX = re.compile(
    r"\b(?:text\s+message|sms|push\s+alert|automated\s+alert|do\s+not\s+reply|mensaje\s+de\s+texto)\b",
    re.IGNORECASE,
)
_OVERVIEW_SHORT_TOKENS: dict[str, list[str]] = {
    "snap-program": ["SNAP", "Supplemental Nutrition Assistance Program"],
    "med-program": ["Medicaid", "CHIP"],
    "tanf-program": ["TANF", "Temporary Assistance for Needy Families"],
    "wic-program": ["WIC"],
    "liheap-program": ["LIHEAP"],
    "ssi-program": ["SSI", "Supplemental Security Income"],
    "tax-eitc": ["EITC", "Earned Income Tax Credit"],
    "tax-ctc": ["CTC", "Child Tax Credit"],
    "vita-program": ["VITA", "Volunteer Income Tax Assistance"],
    "ccdf-program": ["CCDF"],
    "hcv-program": ["Section 8", "Housing Choice Voucher"],
}
_INLINE_GLOSS_TERMS: tuple[tuple[str, str], ...] = (
    ("Notice of Adverse Action", "letter before benefits are cut or stopped"),
    ("assistance unit", "people counted together on your case"),
    ("allotment", "monthly food benefit dollars"),
    ("recertification", "benefit renewal"),
    ("redetermination", "eligibility renewal check"),
    ("over-issuance", "extra benefits the agency says must be paid back"),
    ("overissuance", "extra benefits the agency says must be paid back"),
    ("adjudication", "official decision on your case"),
    ("ex parte renewal", "automatic renewal using records on file"),
)




__all__ = [
    "CROSS_STATE_ALLOWED_BY_JURISDICTION",
    "CROSS_STATE_SHARED_SYSTEM_TOKENS",
    "_ABBR_PREV_RX",
    "_ADP_PRIOR_RX",
    "_ADVERSE_SIGNAL_RX",
    "_AGE_RANGE_RX",
    "_ALERT_SIGNAL_RX",
    "_AMBIGUOUS_PORTAL_TOKENS",
    "_CE_RESP_CUE_RX",
    "_CE_RESP_VERB_RX",
    "_CHILD_AGE_RX",
    "_DATE_ISO_RX",
    "_DATE_SLASH_RX",
    "_DATE_WORDS_RX",
    "_DAYS_TOKEN_RX",
    "_DEADLINE_PREFIX_RX",
    "_DOLLAR_TOKEN_RX",
    "_EFFECTIVE_PREFIX_RX",
    "_EITC_WORD_RX",
    "_ES_GROUPS_RX",
    "_ES_LETTERS_RX",
    "_ES_SILENT_U_RX",
    "_EXPANSION_WORD_RX",
    "_FLSA_MIN_WAGE_RX",
    "_FPL_SENT_RX",
    "_GENERIC_PORTAL_ALIASES",
    "_GROSS_INC_RX",
    "_HOURLY_UNIT_TAIL_RX",
    "_HOURS_MONTH_RX",
    "_INLINE_GLOSS_TERMS",
    "_INVEST_INC_RX",
    "_MAIL_PRESUMED_RX",
    "_MAX_ALLOT_SENT_RX",
    "_MED_CE_SENT_RX",
    "_MED_EXP_RENEW_RX",
    "_MONTHLY_UNIT_TAIL_RX",
    "_MONTHS",
    "_NET_INC_RX",
    "_OVERVIEW_SHORT_TOKENS",
    "_PA_WPTC_RX",
    "_PCT_TOKEN_RX",
    "_QUOTED_RX",
    "_RENEWAL_SIGNAL_RX",
    "_RENEW_MONTHS_RX",
    "_RENEW_WORD_RX",
    "_SCHEDULE_CUE_RX",
    "_SENTENCE_END_RX",
    "_SEVERITY_RANK",
    "_SGA_NON_BLIND_SENT_RX",
    "_SGA_WORD_RX",
    "_SINGLE_AUDIT_RX",
    "_SNAP_ABAWD_SENT_RX",
    "_SNAP_CUE_RX",
    "_SSI_FBR_SENT_RX",
    "_VERIFY_SIGNAL_RX",
    "_WORD_RX",
    "_blank_quotes",
    "_check_prose_hygiene",
    "_citation_rx",
    "_cite_fields",
    "_extract_record_pairs",
    "_fmt_plain_number",
    "_protected_blanked",
    "_substitution_rx",
    "_terms_of_art_rx",
    "apply_inflected_rewrites",
    "audit_caper_completeness",
    "audit_draft_parameter_figures",
    "banned_words_in",
    "build_escaped_pattern",
    "compute_readability_v4",
    "count_syllables_en",
    "count_syllables_es",
    "detect_program_contexts",
    "extract_preserved_tokens",
    "find_swaps",
    "is_case_sensitive_match_token",
    "lint_text_v4",
    "normalize_preserved",
    "normalize_text",
    "public_text_problems",
    "round_half_up_2",
    "select_citations",
    "split_sentence_spans",
]
