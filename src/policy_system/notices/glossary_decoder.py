#!/usr/bin/env python3
"""Plain Language Public Benefits Glossary v4: engine, validator, and CLI.

Reads the normalized v4 tables in schema/ (jurisdictions, entries, bindings,
parameters) and the shared checker rules in lint_spec.json. Eliminates bespoke
jurisdiction override tables and prose-baked parameter numbers, and adds
jurisdiction-aware and effective-date-aware text checking plus multi-source
staleness verification.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from policy_system.notices.glossary_linter import (
    _ADVERSE_SIGNAL_RX,
    _ALERT_SIGNAL_RX,
    _AMBIGUOUS_PORTAL_TOKENS,
    _DEADLINE_PREFIX_RX,
    _EFFECTIVE_PREFIX_RX,
    _GENERIC_PORTAL_ALIASES,
    _INLINE_GLOSS_TERMS,
    _OVERVIEW_SHORT_TOKENS,
    _RENEWAL_SIGNAL_RX,
    _VERIFY_SIGNAL_RX,
    _WORD_RX,
    CROSS_STATE_ALLOWED_BY_JURISDICTION,
    CROSS_STATE_SHARED_SYSTEM_TOKENS,
    _blank_quotes,
    _terms_of_art_rx,
    apply_inflected_rewrites,
    audit_draft_parameter_figures,
    build_escaped_pattern,
    detect_program_contexts,
    extract_preserved_tokens,
    find_swaps,
    is_case_sensitive_match_token,
    normalize_preserved,
    normalize_text,
    select_citations,
    split_sentence_spans,
)
from policy_system.notices.glossary_repo import (
    GlossaryRepositoryV4,
    format_plain_date,
)


def _portal_tokens_for_entry(entry: dict[str, Any], repo: GlossaryRepositoryV4) -> list[str]:
    j_obj = repo.jurisdictions_by_code.get(entry["jurisdiction_code"], {})
    state_label = str(j_obj.get("select_label", "")).strip().lower()
    out: list[str] = []
    seen: set[str] = set()
    for t in entry.get("match_tokens", []):
        ts = t.strip()
        if len(ts) >= 3 and ts not in seen:
            seen.add(ts)
            out.append(ts)
    for a in entry.get("search_aliases", []):
        al_clean = a.strip()
        al_low = al_clean.lower()
        if not al_clean or al_low in _GENERIC_PORTAL_ALIASES or al_low == state_label:
            continue
        if len(al_clean) < 4 and al_clean != "PAN":
            continue
        if al_clean not in seen:
            seen.add(al_clean)
            out.append(al_clean)
    return out


def _iso_day_diff(target_iso: str, base_iso: str) -> int | None:
    try:
        t_parts = [int(x) for x in target_iso.split("-")]
        b_parts = [int(x) for x in base_iso.split("-")]
        if len(t_parts) != 3 or len(b_parts) != 3:
            return None
        d1 = dt.date(t_parts[0], t_parts[1], t_parts[2])
        d0 = dt.date(b_parts[0], b_parts[1], b_parts[2])
        return (d1 - d0).days
    except ValueError:
        return None


def _resolve_citation_for_decoder(
    raw_cite: str,
    repo: GlossaryRepositoryV4,
    contexts: list[str],
    effective_jur: str,
) -> dict[str, Any]:
    norm = normalize_preserved("citations", raw_cite)
    norm_low = norm.lower()
    cfr_part_m = re.match(r"^(\d+)\s+CFR\s+Part\s+(\d+)$", norm, re.IGNORECASE)
    cfr_sec_m = re.match(r"^(\d+)\s+CFR\s+(\d+)\.(\d+[A-Za-z]?)", norm, re.IGNORECASE)
    usc_m = re.match(r"^(\d+)\s+U\.S\.C\.\s+(\d+[A-Za-z0-9-]*)", norm, re.IGNORECASE)
    pl_m = re.match(r"^P\.L\.\s*(\d+)-(\d+)$", norm, re.IGNORECASE)
    irc_m = re.match(r"^IRC\s+(\d+)$", norm, re.IGNORECASE)

    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for idx, b in enumerate(repo.bindings):
        entry = repo.entries_by_id.get(b["entry_id"])
        if not entry or entry.get("verification_status") != "verified":
            continue
        lbl = normalize_preserved("citations", b["citation_label"])
        lbl_low = lbl.lower()
        matched = False
        if lbl_low == norm_low or lbl_low.startswith(norm_low + " ") or lbl_low.startswith(norm_low + "(") or lbl_low.startswith(norm_low + ","):
            matched = True
        elif cfr_sec_m and b.get("authority_type") == "cfr":
            sec_Target = f"{cfr_sec_m.group(2)}.{cfr_sec_m.group(3)}"
            b_sec = str(b.get("cfr_section") or "")
            if str(b.get("cfr_title") or "") == cfr_sec_m.group(1) and (b_sec == sec_Target or b_sec.startswith(sec_Target + "(")):
                matched = True
        elif cfr_part_m and b.get("authority_type") == "cfr":
            if str(b.get("cfr_title") or "") == cfr_part_m.group(1) and str(b.get("cfr_part") or "") == cfr_part_m.group(2) and not b.get("cfr_section"):
                matched = True
        elif usc_m and b.get("authority_type") == "usc":
            if str(b.get("usc_title") or "") == usc_m.group(1) and str(b.get("usc_section") or "") == usc_m.group(2):
                matched = True
        elif norm_low.startswith("form ") or irc_m:
            probe = "7216" if (irc_m and irc_m.group(1) == "7216") else norm_low
            if probe in lbl_low or probe in str(b.get("staff_qc_operational_note", "")).lower():
                matched = True
        if matched:
            jur_score = 0 if entry["jurisdiction_code"] == effective_jur else (1 if entry["jurisdiction_code"] == "US" else 2)
            ctx_score = 0 if b.get("program_context") in contexts else 1
            overview_score = 1 if entry.get("program_overview") else 0
            candidates.append((jur_score * 100 + ctx_score * 10 + overview_score, idx, b))

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]))
        best_b = candidates[0][2]
        best_e = repo.entries_by_id[best_b["entry_id"]]
        return {
            "label": best_b["citation_label"],
            "url": best_b["authority_url"],
            "entry_id": best_e["entry_id"],
            "plain": f"{best_e['term']}: {best_e['resident_plain_term']}",
            "detail": best_e["resident_definition"],
        }

    if cfr_part_m:
        t_num, p_num = cfr_part_m.group(1), cfr_part_m.group(2)
        return {
            "label": f"{t_num} CFR Part {p_num}",
            "url": f"https://www.ecfr.gov/current/title-{t_num}/part-{p_num}",
            "entry_id": None,
            "plain": f"Federal program regulation ({t_num} CFR Part {p_num})",
            "detail": "Official federal rule in the Code of Federal Regulations cited in this letter.",
        }
    if cfr_sec_m:
        t_num, p_num, s_num = cfr_sec_m.group(1), cfr_sec_m.group(2), cfr_sec_m.group(3)
        return {
            "label": norm,
            "url": f"https://www.ecfr.gov/current/title-{t_num}/part-{p_num}/section-{p_num}.{s_num}",
            "entry_id": None,
            "plain": f"Federal regulation section ({norm})",
            "detail": "Official section in the Code of Federal Regulations that sets the rule cited in this letter.",
        }
    if usc_m:
        t_num, s_num = usc_m.group(1), usc_m.group(2)
        return {
            "label": norm,
            "url": f"https://www.law.cornell.edu/uscode/text/{t_num}/{s_num}",
            "entry_id": None,
            "plain": f"Federal statute ({norm})",
            "detail": "Federal statute in the United States Code cited in this letter.",
        }
    if irc_m:
        sec_n = irc_m.group(1)
        return {
            "label": f"26 U.S.C. {sec_n}",
            "url": f"https://www.law.cornell.edu/uscode/text/26/{sec_n}",
            "entry_id": None,
            "plain": f"Federal tax statute (26 U.S.C. {sec_n})",
            "detail": "Internal Revenue Code section cited in this message.",
        }
    if pl_m:
        cong, law_n = pl_m.group(1), pl_m.group(2)
        return {
            "label": f"P.L. {cong}-{law_n}",
            "url": f"https://www.govinfo.gov/app/details/PLAW-{cong}publ{law_n}",
            "entry_id": None,
            "plain": f"Federal public law (P.L. {cong}-{law_n})",
            "detail": "Act of Congress cited in this letter.",
        }
    return {
        "label": norm,
        "url": "https://www.irs.gov/forms-instructions",
        "entry_id": None,
        "plain": f"Official form ({norm})",
        "detail": "Official form named in this message. Read what it authorizes before signing.",
    }


def _build_plain_reading_text(text: str, spec: dict[str, Any], language: str) -> str:
    rewritten = str(apply_inflected_rewrites(text, spec, language)["rewritten_text"])
    if language == "es":
        return rewritten
    lower_rw = rewritten.lower()
    for phrase, gloss in _INLINE_GLOSS_TERMS:
        if gloss.lower() in lower_rw:
            continue
        rx = build_escaped_pattern(phrase, case_sensitive=False)
        m = rx.search(rewritten)
        if m:
            # Do not insert a duplicate parenthetical if immediately followed by '('
            tail = rewritten[m.end():].lstrip()
            if tail.startswith("("):
                continue
            rewritten = rewritten[:m.end()] + f" ({gloss})" + rewritten[m.end():]
            lower_rw = rewritten.lower()
    return rewritten


def decode_received_text_v4(
    text: str,
    repo: GlossaryRepositoryV4,
    language: str = "en",
    jurisdiction_code: str = "ALL",
    as_of_date: str = "2026-12-01",
) -> dict[str, Any]:
    """Translates a received benefits notice, portal screen, or alert into a plain-language guide
    with inline annotations, deadlines, appeal rights, active rule values, and state self-service portals.
    """
    spec = repo.lint_spec
    s = normalize_text(text)
    is_es = str(language or "en").lower().startswith("es")
    lang_out = "es" if is_es else "en"
    jur = jurisdiction_code or "ALL"
    as_of = as_of_date or "2026-12-01"
    words = _WORD_RX.findall(s)
    contexts = detect_program_contexts(s, spec)
    sent_spans = split_sentence_spans(s, spec)

    if not words:
        return {
            "language": lang_out,
            "jurisdiction_code": jur,
            "effective_jurisdiction_code": "US" if jur == "ALL" else jur,
            "detected_jurisdiction_code": None,
            "as_of_date": as_of,
            "word_count": 0,
            "program_contexts": [],
            "letter_signals": [],
            "plain_reading_text": "",
            "preserved_all_facts": True,
            "spans": [],
            "key_facts": {"deadlines_and_dates": [], "amounts": [], "phones": [], "citations": []},
            "decoded_terms": [],
            "appeal_rights": [],
            "state_portal": None,
            "active_rule_values": [],
            "parameter_alerts": [],
        }

    def _sentence_before(pos: int) -> str:
        for sp_start, sp_end in sent_spans:
            if sp_start <= pos <= sp_end:
                return s[sp_start:pos]
        return s[max(0, pos - 80):pos]

    # Step 1: Detect jurisdiction from unique state benefit system or portal tokens if jur in ("ALL", "US")
    detected_jurs: list[str] = []
    for entry in repo.entries:
        if entry.get("verification_status") != "verified":
            continue
        is_sys = entry.get("canonical_domain") == "State Benefit Systems"
        is_pr_food = entry["entry_id"] in ("pr-pan-benefit", "snap-puerto-rico-nap")
        if not (is_sys or is_pr_food):
            continue
        target_jur = "US-PR" if is_pr_food else entry["jurisdiction_code"]
        if target_jur == "US":
            continue
        for tok in _portal_tokens_for_entry(entry, repo):
            if tok in _AMBIGUOUS_PORTAL_TOKENS:
                continue
            rx = build_escaped_pattern(tok, case_sensitive=(True if is_sys else is_case_sensitive_match_token(tok, entry)))
            if rx.search(s):
                if target_jur not in detected_jurs:
                    detected_jurs.append(target_jur)
                break

    detected_jur = detected_jurs[0] if len(detected_jurs) == 1 else None
    if jur not in ("ALL", "US"):
        effective_jur = jur
    elif detected_jur:
        effective_jur = detected_jur
    else:
        effective_jur = "US"

    # Step 2: Collect candidate inline annotations with priority tiers
    candidates: list[dict[str, Any]] = []
    order = 0

    def _add_cand(
        priority: int,
        start: int,
        end: int,
        badge: str,
        plain: str,
        detail: str,
        dedup_key: str,
        entry_id: str | None = None,
        citation: str | None = None,
        url: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        nonlocal order
        item: dict[str, Any] = {
            "priority": priority,
            "start": start,
            "end": end,
            "order": order,
            "matched": s[start:end],
            "badge": badge,
            "plain": plain,
            "detail": detail,
            "dedup_key": dedup_key,
            "entry_id": entry_id,
            "citation": citation,
            "url": url,
        }
        if extra:
            item.update(extra)
        candidates.append(item)
        order += 1

    # Masking copy for citation -> date -> number extraction
    masked_for_facts = s
    cite_rx = re.compile(spec["preservation_patterns"]["citation"])
    citations_out: list[dict[str, Any]] = []
    seen_cite_norms: set[str] = set()
    for m in cite_rx.finditer(masked_for_facts):
        resolved = _resolve_citation_for_decoder(m.group(0), repo, contexts, effective_jur)
        c_norm = normalize_preserved("citations", m.group(0))
        _add_cand(
            1,
            m.start(),
            m.end(),
            "law",
            resolved["plain"],
            resolved["detail"],
            "law:" + c_norm.lower(),
            entry_id=resolved["entry_id"],
            citation=resolved["label"],
            url=resolved["url"],
        )
        if c_norm not in seen_cite_norms:
            seen_cite_norms.add(c_norm)
            citations_out.append({
                "matched": m.group(0),
                "label": resolved["label"],
                "url": resolved["url"],
                "plain": resolved["plain"],
            })
    masked_for_facts = cite_rx.sub(lambda m: " " * len(m.group(0)), masked_for_facts)

    date_rx = re.compile(spec["preservation_patterns"]["date"])
    dates_out: list[dict[str, Any]] = []
    seen_dates: set[str] = set()
    for m in date_rx.finditer(masked_for_facts):
        raw_d = m.group(0)
        prefix = _sentence_before(m.start())
        if _DEADLINE_PREFIX_RX.search(prefix):
            role = "deadline"
            role_label = "Deadline to act or send proof"
        elif _EFFECTIVE_PREFIX_RX.search(prefix):
            role = "effective_date"
            role_label = "Date benefits change or end"
        else:
            role = "reference_date"
            role_label = "Date named in letter"
        norm_d = normalize_preserved("dates", raw_d)
        iso_d = norm_d if re.match(r"^\d{4}-\d{2}-\d{2}$", norm_d) else None
        rel_text = ""
        if iso_d:
            diff = _iso_day_diff(iso_d, as_of)
            if diff is not None:
                if diff == 0:
                    rel_text = f"Same day as {format_plain_date(as_of)}"
                elif diff > 0:
                    rel_text = f"{diff} {'day' if diff == 1 else 'days'} after {format_plain_date(as_of)}"
                else:
                    abs_d = abs(diff)
                    rel_text = f"{abs_d} {'day' if abs_d == 1 else 'days'} before {format_plain_date(as_of)}"
        disp_d = format_plain_date(iso_d) if iso_d else raw_d
        detail_parts = [rel_text] if rel_text else []
        if role == "deadline":
            detail_parts.append("Send required proof or forms before this date and save a copy or upload receipt.")
        elif role == "effective_date":
            detail_parts.append("Ask for a fair hearing before a benefit cut or end date if you want to keep your current benefits during the appeal.")
        else:
            detail_parts.append("Date referenced in this letter.")
        _add_cand(
            2,
            m.start(),
            m.end(),
            "date",
            f"{role_label} ({disp_d})",
            " ".join(detail_parts),
            "date:" + norm_d,
            extra={"date_role": role},
        )
        d_key = f"{role}:{norm_d}"
        if d_key not in seen_dates:
            seen_dates.add(d_key)
            dates_out.append({
                "matched": raw_d,
                "role": role,
                "label": role_label,
                "iso_date": iso_d,
                "relative_to_as_of": rel_text,
            })
    masked_for_facts = date_rx.sub(lambda m: " " * len(m.group(0)), masked_for_facts)

    num_rx = re.compile(spec["preservation_patterns"]["number"])
    amounts_out: list[str] = []
    phones_out: list[str] = []
    for m in num_rx.finditer(masked_for_facts):
        raw_n = m.group(0)
        digits_only = re.sub(r"\D", "", raw_n)
        if raw_n.startswith("$"):
            _add_cand(
                3,
                m.start(),
                m.end(),
                "amount",
                f"Dollar amount ({raw_n})",
                "Dollar figure named in this letter. You can ask the agency to show the math behind any benefit or overpayment amount.",
                "amount:" + normalize_preserved("numbers", raw_n),
            )
            if raw_n not in amounts_out:
                amounts_out.append(raw_n)
        elif len(digits_only) >= 10 and re.search(r"[-() .]", raw_n):
            _add_cand(
                3,
                m.start(),
                m.end(),
                "phone",
                f"Agency or helpline phone ({raw_n})",
                "Write down the date, time, and worker name whenever you call about your case.",
                "phone:" + digits_only,
            )
            if raw_n not in phones_out:
                phones_out.append(raw_n)

    # Priority 4: State portals & benefit systems
    for entry in repo.entries:
        if entry.get("verification_status") != "verified":
            continue
        if entry.get("canonical_domain") != "State Benefit Systems":
            continue
        ejur = entry["jurisdiction_code"]
        cites = select_citations(repo, entry["entry_id"], contexts, ejur)
        c_lbl = cites[0]["label"] if cites else None
        c_url = cites[0]["url"] if cites else None
        for tok in _portal_tokens_for_entry(entry, repo):
            if jur in ("ALL", "US") and tok in _AMBIGUOUS_PORTAL_TOKENS:
                continue
            if jur not in ("ALL", "US") and ejur != jur and (tok in CROSS_STATE_SHARED_SYSTEM_TOKENS or tok in CROSS_STATE_ALLOWED_BY_JURISDICTION.get(jur, frozenset())):
                continue
            rx = build_escaped_pattern(tok, case_sensitive=True)
            for m in rx.finditer(s):
                if jur not in ("ALL", "US") and ejur != jur:
                    other_lbl = repo.jurisdictions_by_code.get(ejur, {}).get("select_label", ejur)
                    cur_lbl = repo.jurisdictions_by_code.get(jur, {}).get("select_label", jur)
                    plain_p = f"{entry['resident_plain_term']} (Note: {other_lbl} system, not {cur_lbl})"
                else:
                    plain_p = entry["resident_plain_term"]
                _add_cand(
                    4,
                    m.start(),
                    m.end(),
                    "portal",
                    plain_p,
                    entry["resident_definition"],
                    "portal:" + entry["entry_id"],
                    entry_id=entry["entry_id"],
                    citation=c_lbl,
                    url=c_url,
                )

    # Priority 5: Glossary program terms, rights, and bare acronyms
    unprotected_terms = _terms_of_art_rx(spec).sub(lambda m: " " * len(m.group(0)), s)
    token_exceptions = {
        item["from"].lower(): item["negative_lookahead"]
        for item in spec["inflected_substitutions"]
        if item.get("negative_lookahead")
    }
    matched_param_entries: list[dict[str, Any]] = []
    seen_param_entry_ids: set[str] = set()

    for entry in repo.entries:
        if entry.get("verification_status") != "verified":
            continue
        if entry.get("canonical_domain") == "State Benefit Systems":
            continue
        if entry.get("primary_layer") == "Plain Writing Substitution":
            continue
        eid = entry["entry_id"]
        ejur = entry["jurisdiction_code"]
        if ejur != "US" and ejur != effective_jur:
            continue

        # Determine display entry (handle US-PR or state replacement entries cleanly)
        not_used_here = effective_jur not in ("ALL", "US") and effective_jur in entry.get("not_used_in", [])
        reps = [
            r for r in repo.replacements_index.get((eid, effective_jur), [])
            if r.get("verification_status") == "verified"
        ] if effective_jur not in ("ALL", "US") else []
        if not reps and eid == "snap-program" and effective_jur == "US-PR" and "pr-pan-benefit" in repo.entries_by_id:
            reps = [repo.entries_by_id["pr-pan-benefit"]]
        target_entry = reps[0] if reps else entry
        cites = select_citations(repo, target_entry["entry_id"], contexts, effective_jur)
        c_lbl = cites[0]["label"] if cites else None
        c_url = cites[0]["url"] if cites else None

        tok_list: list[str] = []
        for t in list(entry.get("match_tokens", [])) + list(entry.get("jurisdiction_mismatch_tokens", [])) + _OVERVIEW_SHORT_TOKENS.get(eid, []):
            if len(t) >= 3 and t not in tok_list:
                tok_list.append(t)
        if eid == "pr-pan-benefit" and "PAN" not in tok_list:
            tok_list.append("PAN")

        hit_entry = False
        for tok in tok_list:
            rx = build_escaped_pattern(tok, case_sensitive=is_case_sensitive_match_token(tok, entry))
            if tok.lower() in token_exceptions:
                rx = re.compile(rx.pattern + f"(?!{token_exceptions[tok.lower()]})", rx.flags)
            for m in rx.finditer(unprotected_terms):
                hit_entry = True
                if not_used_here:
                    j_lbl = repo.jurisdictions_by_code.get(effective_jur, {}).get("select_label", effective_jur)
                    if reps:
                        plain_t = f"{target_entry['resident_plain_term']} ({j_lbl} uses {target_entry['term']} instead of {m.group(0)})"
                    else:
                        plain_t = f"{entry['resident_plain_term']} (Note: this mainland rule does not apply in {j_lbl})"
                else:
                    plain_t = target_entry["resident_plain_term"]
                _add_cand(
                    5,
                    m.start(),
                    m.end(),
                    "term",
                    plain_t,
                    target_entry["resident_definition"],
                    "term:" + target_entry["entry_id"],
                    entry_id=target_entry["entry_id"],
                    citation=c_lbl,
                    url=c_url,
                )
        if hit_entry:
            for p_carrier in (target_entry, entry):
                if p_carrier.get("parameter_refs") and p_carrier["entry_id"] not in seen_param_entry_ids:
                    seen_param_entry_ids.add(p_carrier["entry_id"])
                    matched_param_entries.append(p_carrier)

    for acr, meta in spec["bare_acronyms"].items():
        rx = build_escaped_pattern(acr, case_sensitive=True)
        for m in rx.finditer(s):
            _add_cand(
                5,
                m.start(),
                m.end(),
                "term",
                meta["plain"],
                f"Stands for {meta['expansion']}.",
                "acr:" + acr,
            )

    # Priority 6: Plain-writing substitutions, legalese terms, and safe word swaps
    sources = spec.get("finding_sources", {})
    leg_cite = sources.get("legalese", {})
    if not is_es:
        for entry in repo.entries:
            if entry.get("verification_status") != "verified" or entry.get("primary_layer") != "Plain Writing Substitution":
                continue
            cites = select_citations(repo, entry["entry_id"], contexts, effective_jur)
            c_lbl = cites[0]["label"] if cites else leg_cite.get("label")
            c_url = cites[0]["url"] if cites else leg_cite.get("url")
            plain_word = entry.get("checker_suggestion") or entry["resident_plain_term"]
            for tok in entry.get("match_tokens", []):
                if len(tok) < 3:
                    continue
                rx = build_escaped_pattern(tok, case_sensitive=is_case_sensitive_match_token(tok, entry))
                if tok.lower() in token_exceptions:
                    rx = re.compile(rx.pattern + f"(?!{token_exceptions[tok.lower()]})", rx.flags)
                for m in rx.finditer(unprotected_terms):
                    _add_cand(
                        6,
                        m.start(),
                        m.end(),
                        "jargon",
                        f'Plain word: "{plain_word}"',
                        entry["resident_definition"],
                        "jargon:" + plain_word.lower(),
                        entry_id=entry["entry_id"],
                        citation=c_lbl,
                        url=c_url,
                    )

    for item in spec["legalese_terms_es"] if is_es else spec["legalese_terms"]:
        rx = re.compile(item["pattern"], re.IGNORECASE | (0 if item.get("pattern") else 0)) if item.get("pattern") else build_escaped_pattern(item["term"])
        if item.get("negative_lookahead"):
            rx = re.compile(rx.pattern + f"(?!{item['negative_lookahead']})", rx.flags)
        for m in rx.finditer(unprotected_terms):
            _add_cand(
                6,
                m.start(),
                m.end(),
                "jargon",
                f'Plain word: "{item["suggestion"]}"',
                "Formal wording often used in agency notices.",
                "jargon:" + item["term"].lower(),
                citation=leg_cite.get("label"),
                url=leg_cite.get("url"),
            )

    for sw in find_swaps(s, spec, lang_out):
        _add_cand(
            6,
            sw["start"],
            sw["end"],
            "jargon",
            f'Plain word: "{sw["replacement"]}"',
            "Formal notice wording translated into everyday language.",
            "jargon:" + sw["replacement"].lower(),
            citation=leg_cite.get("label"),
            url=leg_cite.get("url"),
        )

    # Resolve non-overlapping inline spans
    candidates.sort(key=lambda c: (c["priority"], -(c["end"] - c["start"]), c["start"], c["order"]))
    accepted: list[dict[str, Any]] = []
    for c in candidates:
        if any(c["start"] < a["end"] and a["start"] < c["end"] for a in accepted):
            continue
        accepted.append(c)
    accepted.sort(key=lambda c: c["start"])

    spans: list[dict[str, Any]] = []
    cursor = 0
    for a in accepted:
        if a["start"] > cursor:
            spans.append({"kind": "text", "text": s[cursor:a["start"]]})
        span_obj: dict[str, Any] = {
            "kind": "highlight",
            "start": a["start"],
            "end": a["end"],
            "matched": a["matched"],
            "badge": a["badge"],
            "plain": a["plain"],
            "detail": a["detail"],
        }
        if a.get("date_role"):
            span_obj["date_role"] = a["date_role"]
        if a.get("entry_id"):
            span_obj["entry_id"] = a["entry_id"]
        if a.get("citation") and a.get("url"):
            span_obj["citation"] = a["citation"]
            span_obj["url"] = a["url"]
        spans.append(span_obj)
        cursor = a["end"]
    if cursor < len(s):
        spans.append({"kind": "text", "text": s[cursor:]})

    # Deduplicated glossary/law explanation cards (laws, portals, terms, jargon)
    decoded_terms: list[dict[str, Any]] = []
    seen_term_keys: set[str] = set()
    for a in accepted:
        if a["badge"] not in ("law", "portal", "term", "jargon"):
            continue
        if a["dedup_key"] in seen_term_keys:
            continue
        seen_term_keys.add(a["dedup_key"])
        card: dict[str, Any] = {
            "matched": a["matched"],
            "badge": a["badge"],
            "plain": a["plain"],
            "detail": a["detail"],
        }
        if a.get("entry_id"):
            card["entry_id"] = a["entry_id"]
        if a.get("citation") and a.get("url"):
            card["citation"] = a["citation"]
            card["url"] = a["url"]
        decoded_terms.append(card)

    # Step 3: Plain reading text + fact-preservation check
    plain_reading = _build_plain_reading_text(s, spec, lang_out)
    orig_facts = extract_preserved_tokens(s, spec)
    plain_facts = extract_preserved_tokens(plain_reading, spec)
    preserved_ok = True
    for grp in ("citations", "dates", "numbers"):
        kept_set = {normalize_preserved(grp, v) for v in plain_facts[grp]}
        if any(normalize_preserved(grp, v) not in kept_set for v in orig_facts[grp]):
            preserved_ok = False
            break

    # Step 4: Detect letter signals and assemble grounded appeal rights & next steps
    signals: list[str] = []
    if _ALERT_SIGNAL_RX.search(s):
        signals.append("alert_vs_notice")
    if _ADVERSE_SIGNAL_RX.search(s):
        signals.append("adverse_or_denial")
    if _VERIFY_SIGNAL_RX.search(s):
        signals.append("verification_request")
    if _RENEWAL_SIGNAL_RX.search(s):
        signals.append("renewal")

    # Also check consent bundling / text-as-notice sentence rules from lint_spec
    for sp_s, sp_e in sent_spans:
        sent_txt = s[sp_s:sp_e]
        for rule in spec["sentence_rules"]:
            if all(re.search(p, sent_txt, re.IGNORECASE) for p in rule["all_of"]):
                if not any(re.search(p, sent_txt, re.IGNORECASE) for p in rule.get("none_of_in_sentence", [])):
                    sig_name = rule["category"]
                    if sig_name not in signals:
                        signals.append(sig_name)

    def _right_from_entry(eid: str, title_override: str | None = None, summary_override: str | None = None) -> dict[str, Any]:
        ent = repo.entries_by_id[eid]
        cites = select_citations(repo, eid, contexts, effective_jur)
        out_r: dict[str, Any] = {
            "entry_id": eid,
            "title": title_override or f"{ent['term']}: {ent['resident_plain_term']}",
            "summary": summary_override or f"{ent['resident_definition']} {ent['resident_example']}",
        }
        if cites:
            out_r["citation"] = cites[0]["label"]
            out_r["url"] = cites[0]["url"]
        return out_r

    appeal_rights: list[dict[str, Any]] = []
    if "alert_vs_notice" in signals or "legal_conflation" in signals:
        appeal_rights.append(_right_from_entry(
            "fh-notification-alert",
            "Text or email alerts are not your full official notice",
            "An automated text or email alert does not replace the written letter that starts or explains your appeal rights. Sign in to your benefits account or check your mail for the full written notice and deadlines.",
        ))
    if "consent_bundling" in signals and "vita-7216-consent" in repo.entries_by_id:
        appeal_rights.append(_right_from_entry(
            "vita-7216-consent",
            "Filing your tax return and sharing tax data are separate choices",
            "Form 8879 lets a preparer e-file your tax return. A section 7216 consent to use or share your tax data for anything else is optional, and you cannot be forced to sign both together.",
        ))
    if "adverse_or_denial" in signals:
        appeal_rights.append(_right_from_entry("fh-fair-hearing"))
        appeal_rights.append(_right_from_entry("fh-continued-benefits"))
    if "verification_request" in signals and "snap-verification" in repo.entries_by_id:
        appeal_rights.append(_right_from_entry(
            "snap-verification",
            "Sending proof (verification): save a receipt and ask for help if stuck",
            "Send only the proof asked for before the due date, keep a copy or portal upload confirmation, and tell your worker right away if an employer or landlord will not give you a paper so the agency can help verify another way.",
        ))
    if "renewal" in signals:
        ren_id = "med-renewal" if "MEDICAID_CHIP" in contexts and "med-renewal" in repo.entries_by_id else "snap-recertification"
        if ren_id in repo.entries_by_id:
            appeal_rights.append(_right_from_entry(ren_id))
    # Always include language access & disability accommodations on decoded letters
    appeal_rights.append(_right_from_entry("fh-reasonable-accommodation"))

    # Step 5: State portal & agency guidance
    state_portal: dict[str, Any] | None = None
    if effective_jur != "US":
        j_meta = repo.jurisdictions_by_code.get(effective_jur, {})
        if effective_jur == "US-PR" and "pr-pan-benefit" in repo.entries_by_id:
            pr_e = repo.entries_by_id["pr-pan-benefit"]
            pr_cites = select_citations(repo, "pr-pan-benefit", contexts, "US-PR")
            state_portal = {
                "jurisdiction_code": "US-PR",
                "jurisdiction_name": j_meta.get("name", "Puerto Rico (US-PR)"),
                "auto_detected": jur in ("ALL", "US") and detected_jur == "US-PR",
                "system_term": pr_e["term"],
                "summary": pr_e["resident_definition"],
                "citations": pr_cites,
            }
        else:
            sys_e = next(
                (
                    e for e in repo.entries
                    if e.get("canonical_domain") == "State Benefit Systems"
                    and e.get("jurisdiction_code") == effective_jur
                    and e.get("verification_status") == "verified"
                ),
                None,
            )
            if sys_e:
                sys_cites = [
                    {"label": b["citation_label"], "url": b["authority_url"]}
                    for b in repo.bindings_by_entry.get(sys_e["entry_id"], [])
                    if b["binding_role"] == "jurisdiction_agency"
                ] or select_citations(repo, sys_e["entry_id"], contexts, effective_jur)
                state_portal = {
                    "jurisdiction_code": effective_jur,
                    "jurisdiction_name": j_meta.get("name", effective_jur),
                    "auto_detected": jur in ("ALL", "US") and detected_jur == effective_jur,
                    "system_term": sys_e["term"],
                    "summary": sys_e["resident_definition"],
                    "citations": sys_cites,
                }

    # Step 6: Active rule values as of as_of_date for matched concepts
    active_rule_values: list[dict[str, Any]] = []
    seen_param_keys: set[str] = set()
    for p_entry in matched_param_entries:
        for p_key in p_entry.get("parameter_refs", []):
            if p_key in seen_param_keys:
                continue
            slot = repo.params_by_key.get(p_key)
            if not slot or not slot.get("show_on_card"):
                continue
            seen_param_keys.add(p_key)
            p_res = repo.resolve_parameter(p_key, effective_jur, as_of, 1)
            if p_res["status"] == "verified":
                active_rule_values.append({
                    "param_key": p_key,
                    "label": slot["label"],
                    "rendered_text": p_res["rendered_text"],
                    "effective_from_plain": p_res["effective_from_plain"],
                    "date_label": p_res["date_label"],
                    "citation": p_res["authority_citation"],
                    "url": p_res["authority_url"],
                })

    return {
        "language": lang_out,
        "jurisdiction_code": jur,
        "effective_jurisdiction_code": effective_jur,
        "detected_jurisdiction_code": detected_jur,
        "as_of_date": as_of,
        "word_count": len(words),
        "program_contexts": contexts,
        "letter_signals": signals,
        "plain_reading_text": plain_reading,
        "preserved_all_facts": preserved_ok,
        "spans": spans,
        "key_facts": {
            "deadlines_and_dates": dates_out,
            "amounts": amounts_out,
            "phones": phones_out,
            "citations": citations_out,
        },
        "decoded_terms": decoded_terms,
        "appeal_rights": appeal_rights,
        "state_portal": state_portal,
        "active_rule_values": active_rule_values,
        "parameter_alerts": audit_draft_parameter_figures(
            _terms_of_art_rx(spec).sub(lambda m: " " * len(m.group(0)), _blank_quotes(s)),
            sent_spans,
            repo,
            effective_jur if (jur == "ALL" and detected_jur) else jur,
            as_of,
        ),
    }
