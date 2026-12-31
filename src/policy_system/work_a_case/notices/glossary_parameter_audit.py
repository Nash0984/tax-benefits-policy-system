from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from policy_system.work_a_case.notices.glossary_repo import GlossaryRepositoryV4

from policy_system.work_a_case.notices.glossary_readability import (
    _ADP_PRIOR_RX,
    _AGE_RANGE_RX,
    _CE_RESP_CUE_RX,
    _CE_RESP_VERB_RX,
    _CHILD_AGE_RX,
    _DAYS_TOKEN_RX,
    _DOLLAR_TOKEN_RX,
    _EITC_WORD_RX,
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
    _NET_INC_RX,
    _PA_WPTC_RX,
    _PCT_TOKEN_RX,
    _RENEW_MONTHS_RX,
    _RENEW_WORD_RX,
    _SCHEDULE_CUE_RX,
    _SGA_NON_BLIND_SENT_RX,
    _SGA_WORD_RX,
    _SINGLE_AUDIT_RX,
    _SNAP_ABAWD_SENT_RX,
    _SNAP_CUE_RX,
    _SSI_FBR_SENT_RX,
    _WORD_RX,
    _citation_rx,
    _cite_fields,
    _extract_record_pairs,
    _fmt_plain_number,
    extract_preserved_tokens,
    normalize_text,
    select_citations,
)
from policy_system.work_a_case.notices.glossary_repo import (
    GlossaryRepositoryV4,
    format_currency,
    format_plain_date,
)


def audit_draft_parameter_figures(
    unquoted_text: str,
    sentence_spans: list[tuple[int, int]],
    repo: GlossaryRepositoryV4,
    jurisdiction_code: str = "ALL",
    as_of_date: str = "2026-12-01",
) -> list[dict[str, Any]]:
    """Audits dollar amounts, percentages, hours, calendar days, age ranges, child-age cutoffs,
    and renewal month intervals inside unquoted draft sentences against repo.parameters.
    Contains zero hardcoded policy numbers.
    """
    spec = repo.lint_spec
    jur = jurisdiction_code or "ALL"
    eff_jur = "US" if jur == "ALL" else jur
    as_of = as_of_date or "2026-12-01"
    jur_meta = repo.jurisdictions_by_code.get(eff_jur, {})
    jur_label = jur_meta.get("select_label", eff_jur)
    cite_blank_rx = _citation_rx(spec)
    has_doc_snap = bool(_SNAP_CUE_RX.search(unquoted_text))
    has_doc_eitc = bool(_EITC_WORD_RX.search(unquoted_text))

    findings: list[dict[str, Any]] = []
    emitted: set[str] = set()

    def _emit(slot: dict[str, Any], matched: str, message: str, suggestion: str) -> None:
        key = f"{slot['param_key']}::{matched.lower()}"
        if key in emitted:
            return
        emitted.add(key)
        cites = [{"label": slot["authority_citation"], "url": slot["authority_url"]}]
        findings.append({
            "severity": "error",
            "category": "parameter_value_mismatch",
            "param_key": slot["param_key"],
            "matched": matched,
            **_cite_fields(cites),
            "message": message,
            "suggestion": suggestion,
        })

    def _audit_schedule_dollar(slot_key: str, raw_dollar: str, amt: float) -> None:
        slot = repo.params_by_key.get(slot_key)
        if not slot:
            return
        active_here: list[dict[str, Any]] = []
        active_elsewhere: list[dict[str, Any]] = []
        inactive_here: list[dict[str, Any]] = []
        inactive_other: list[dict[str, Any]] = []
        for rec in slot.get("records", []):
            if rec.get("verification_status") != "verified" or "fail_closed_reason" in rec:
                continue
            in_date = rec["effective_from"] <= as_of <= rec["effective_to"]
            in_jur = (jur == "ALL") or (eff_jur in rec["jurisdiction_group"])
            if in_date and in_jur:
                active_here.append(rec)
            elif in_date and not in_jur:
                active_elsewhere.append(rec)
            elif not in_date and (eff_jur in rec["jurisdiction_group"]):
                inactive_here.append(rec)
            else:
                inactive_other.append(rec)

        active_vals: list[float] = []
        active_by_sub: dict[str, tuple[float, dict[str, Any]]] = {}
        for rec in active_here:
            for sub_k, _, n_val in _extract_record_pairs(slot, rec):
                active_vals.append(n_val)
                if sub_k not in active_by_sub:
                    active_by_sub[sub_k] = (n_val, rec)

        if any(abs(amt - v) < 1e-6 for v in active_vals):
            return

        # 1. Cross-jurisdiction / wrong-region match active on as_of
        for o_rec in active_elsewhere:
            for sub_k, sub_lbl, n_val in _extract_record_pairs(slot, o_rec):
                if abs(amt - n_val) < 1e-6:
                    o_scope = o_rec.get("scope_name") or ", ".join(o_rec["jurisdiction_group"][:2])
                    act_pair = active_by_sub.get(sub_k)
                    if act_pair:
                        act_v, act_r = act_pair
                        msg = f"'{raw_dollar}' is the '{slot['label']}' figure for {o_scope} ({sub_lbl}), not {jur_label}."
                        sug = f"For {jur_label} on {format_plain_date(as_of)}, use {format_currency(act_v)} ({act_r.get('date_label', 'in effect since')} {format_plain_date(act_r['effective_from'])})."
                    else:
                        p_res = repo.resolve_parameter(slot_key, eff_jur, as_of)
                        msg = f"'{raw_dollar}' is the '{slot['label']}' figure for {o_scope} ({sub_lbl}) and does not apply in {jur_label}."
                        sug = p_res.get("error") or f"Check the governing rule for {jur_label}."
                    _emit(slot, raw_dollar, msg, sug)
                    return

        # 2. Out-of-window (expired prior-year or premature future-year) record match
        for old_rec in inactive_here + inactive_other:
            for sub_k, sub_lbl, n_val in _extract_record_pairs(slot, old_rec):
                if abs(amt - n_val) < 1e-6:
                    period = f"{format_plain_date(old_rec['effective_from'])} through {format_plain_date(old_rec['effective_to'])}"
                    state_word = "expired" if old_rec["effective_to"] < as_of else "not-yet-effective"
                    act_pair = active_by_sub.get(sub_k)
                    msg = f"'{raw_dollar}' matches an {state_word} value for '{slot['label']}' ({sub_lbl}, effective {period})."
                    if act_pair:
                        act_v, act_r = act_pair
                        sug = f"For {jur_label} on {format_plain_date(as_of)}, use {format_currency(act_v)} ({act_r.get('date_label', 'in effect since')} {format_plain_date(act_r['effective_from'])})."
                    else:
                        sug = f"Verify the active value for {jur_label} on {format_plain_date(as_of)} from the linked primary source."
                    _emit(slot, raw_dollar, msg, sug)
                    return

    def _audit_scalar_dollar(slot_key: str, raw_dollar: str, amt: float) -> None:
        slot = repo.params_by_key.get(slot_key)
        if not slot:
            return
        p_res = repo.resolve_parameter(slot_key, eff_jur, as_of)
        if p_res["status"] != "verified":
            if eff_jur == "US-PR" and p_res.get("error") and not str(p_res["error"]).startswith("Fail-closed"):
                _emit(
                    slot,
                    raw_dollar,
                    f"'{raw_dollar}' cites '{slot['label']}', which does not apply in {jur_label}.",
                    str(p_res["error"]),
                )
            return
        exp_val = float(p_res["value"])
        if abs(amt - exp_val) < 1e-6:
            return
        # Check if amt matches an expired or future record in the same slot for richer message
        for old_rec in slot.get("records", []):
            if old_rec.get("verification_status") != "verified" or "fail_closed_reason" in old_rec:
                continue
            if not (old_rec["effective_from"] <= as_of <= old_rec["effective_to"]) and abs(amt - float(old_rec["value"])) < 1e-6:
                period = f"{format_plain_date(old_rec['effective_from'])} through {format_plain_date(old_rec['effective_to'])}"
                state_word = "expired" if old_rec["effective_to"] < as_of else "not-yet-effective"
                _emit(
                    slot,
                    raw_dollar,
                    f"'{raw_dollar}' matches an {state_word} value for '{slot['label']}' (effective {period}).",
                    f"For {jur_label} on {format_plain_date(as_of)}, use {format_currency(exp_val)} ({p_res['date_label']} {p_res['effective_from_plain']}).",
                )
                return
        _emit(
            slot,
            raw_dollar,
            f"'{raw_dollar}' does not match the verified '{slot['label']}' for {jur_label} on {format_plain_date(as_of)}.",
            f"Use {format_currency(exp_val)} ({p_res['date_label']} {p_res['effective_from_plain']}).",
        )

    for s_start, s_end in sentence_spans:
        raw_sent = unquoted_text[s_start:s_end]
        sent = cite_blank_rx.sub(lambda m: " " * len(m.group(0)), raw_sent)
        has_sched_cue = bool(_SCHEDULE_CUE_RX.search(sent))
        is_snap_sent = has_doc_snap or bool(_SNAP_CUE_RX.search(sent))

        # A. Dollar figures in this sentence
        for dm in _DOLLAR_TOKEN_RX.finditer(sent):
            raw_d = dm.group(0)
            amt = float(raw_d[1:].replace(",", ""))
            tail = sent[dm.end():dm.end() + 28]

            if _SINGLE_AUDIT_RX.search(raw_sent):
                _audit_scalar_dollar("grants.single_audit_threshold", raw_d, amt)
            elif _ADP_PRIOR_RX.search(raw_sent):
                _audit_scalar_dollar("adp.prior_approval_regular_ffp_threshold", raw_d, amt)
            elif _FLSA_MIN_WAGE_RX.search(sent) or (_MED_CE_SENT_RX.search(sent) and "minimum wage" in sent.lower()):
                if _MONTHLY_UNIT_TAIL_RX.search(tail) and _MED_CE_SENT_RX.search(sent):
                    ce_res = repo.resolve_parameter("medicaid.community_engagement_hours", eff_jur, as_of)
                    ce_slot = repo.params_by_key.get("medicaid.community_engagement_hours")
                    if ce_slot and ce_res["status"] == "verified":
                        exp_floor = float(ce_res["value"]["monthly_wage_floor"])
                        if abs(amt - exp_floor) >= 1e-6:
                            _emit(
                                ce_slot,
                                raw_d,
                                f"'{raw_d}' does not match the computed monthly minimum-wage floor for Medicaid community engagement on {format_plain_date(as_of)}.",
                                f"Use {format_currency(exp_floor)} a month ({ce_res['value']['hours']} hours times {format_currency(ce_res['value']['federal_minimum_wage_hourly'])} an hour).",
                            )
                elif _HOURLY_UNIT_TAIL_RX.search(tail) or not _MONTHLY_UNIT_TAIL_RX.search(tail):
                    _audit_scalar_dollar("flsa.minimum_wage_hourly", raw_d, amt)
            elif _SGA_NON_BLIND_SENT_RX.search(sent) and ("non-blind" in sent.lower() or "blind" not in sent.lower()):
                _audit_scalar_dollar("ssi.sga_non_blind_monthly", raw_d, amt)
            elif _INVEST_INC_RX.search(sent) and (has_doc_eitc or _EITC_WORD_RX.search(sent)):
                _audit_scalar_dollar("tax.eitc_investment_income_limit", raw_d, amt)
            elif _FPL_SENT_RX.search(sent) and has_sched_cue:
                _audit_schedule_dollar("hhs.poverty_guideline_annual", raw_d, amt)
            elif is_snap_sent and _GROSS_INC_RX.search(sent) and has_sched_cue:
                _audit_schedule_dollar("snap.gross_monthly_income_limit", raw_d, amt)
            elif is_snap_sent and _NET_INC_RX.search(sent) and has_sched_cue:
                _audit_schedule_dollar("snap.net_monthly_income_limit", raw_d, amt)
            elif is_snap_sent and _MAX_ALLOT_SENT_RX.search(sent) and not _GROSS_INC_RX.search(sent) and not _NET_INC_RX.search(sent):
                _audit_schedule_dollar("snap.maximum_monthly_allotment", raw_d, amt)
            elif _SSI_FBR_SENT_RX.search(sent) and not _SGA_WORD_RX.search(sent) and has_sched_cue:
                _audit_schedule_dollar("ssi.federal_benefit_rate_monthly", raw_d, amt)
            elif _EITC_WORD_RX.search(sent) and not _INVEST_INC_RX.search(sent) and not _PA_WPTC_RX.search(sent) and has_sched_cue:
                _audit_schedule_dollar("tax.eitc_max_credit", raw_d, amt)

        # B. Percentage credit share (Pennsylvania Working Pennsylvanians Tax Credit)
        if _PA_WPTC_RX.search(sent):
            pa_slot = repo.params_by_key.get("pa.working_pennsylvanians_credit_share")
            if pa_slot:
                for pm in _PCT_TOKEN_RX.finditer(sent):
                    if jur not in ("ALL", "US", "US-PA"):
                        _emit(
                            pa_slot,
                            pm.group(0),
                            f"Working Pennsylvanians Tax Credit percentage '{pm.group(0)}' applies only to Pennsylvania (US-PA), not {jur_label}.",
                            "Remove the Pennsylvania credit reference or switch jurisdiction to Pennsylvania.",
                        )
                    else:
                        pa_res = repo.resolve_parameter("pa.working_pennsylvanians_credit_share", "US-PA", as_of)
                        if pa_res["status"] == "verified" and abs(float(pm.group(1)) - float(pa_res["value"])) >= 1e-6:
                            exp_pct = _fmt_plain_number(pa_res["value"])
                            _emit(
                                pa_slot,
                                pm.group(0),
                                f"'{pm.group(0)}' does not match the verified '{pa_slot['label']}' for Pennsylvania on {format_plain_date(as_of)}.",
                                f"Use {exp_pct} percent ({pa_res['date_label']} {pa_res['effective_from_plain']}).",
                            )

        # C. Medicaid community engagement monthly hours
        is_med_ce = bool(_MED_CE_SENT_RX.search(sent))
        is_snap_abawd = bool(_SNAP_ABAWD_SENT_RX.search(sent))
        if is_med_ce:
            hrs_slot = repo.params_by_key.get("medicaid.community_engagement_hours")
            hrs_res = repo.resolve_parameter("medicaid.community_engagement_hours", eff_jur, as_of)
            if hrs_slot and hrs_res["status"] == "verified":
                exp_hrs = int(hrs_res["value"]["hours"])
                for hm in _HOURS_MONTH_RX.finditer(sent):
                    if int(hm.group(1)) != exp_hrs:
                        _emit(
                            hrs_slot,
                            hm.group(0),
                            f"'{hm.group(0)}' does not match the verified '{hrs_slot['label']}' for Medicaid community engagement on {format_plain_date(as_of)}.",
                            f"Use {exp_hrs} hours a month ({hrs_res['date_label']} {hrs_res['effective_from_plain']}).",
                        )

        # D. Medicaid community engagement notice-of-noncompliance response days
        if _CE_RESP_CUE_RX.search(sent) and _CE_RESP_VERB_RX.search(sent):
            resp_slot = repo.params_by_key.get("medicaid.community_engagement_response_days")
            resp_res = repo.resolve_parameter("medicaid.community_engagement_response_days", eff_jur, as_of)
            if resp_slot and resp_res["status"] == "verified":
                exp_days = int(resp_res["value"]["calendar_days"])
                presumed_days = int(resp_res["value"]["presumed_received_after_days"])
                for dm in _DAYS_TOKEN_RX.finditer(sent):
                    got_days = int(dm.group(1))
                    qual = (dm.group(2) or "").strip().lower()
                    if got_days == presumed_days and _MAIL_PRESUMED_RX.search(sent):
                        continue
                    if got_days != exp_days or qual == "business":
                        _emit(
                            resp_slot,
                            dm.group(0),
                            f"'{dm.group(0)}' does not match the verified '{resp_slot['label']}' for Medicaid community engagement on {format_plain_date(as_of)}.",
                            f"Use {exp_days} calendar days ({resp_res['date_label']} {resp_res['effective_from_plain']}).",
                        )

        # E. Adult age ranges (Medicaid community engagement vs. SNAP ABAWD)
        if is_med_ce or is_snap_abawd:
            age_key = "medicaid.community_engagement_ages" if is_med_ce else "snap.abawd_time_limit_ages"
            age_slot = repo.params_by_key.get(age_key)
            age_res = repo.resolve_parameter(age_key, eff_jur, as_of)
            if age_slot and age_res["status"] == "verified":
                exp_min = int(age_res["value"]["min_age"])
                exp_max = int(age_res["value"]["max_age"])
                for am in _AGE_RANGE_RX.finditer(sent):
                    if int(am.group(1)) != exp_min or int(am.group(2)) != exp_max:
                        _emit(
                            age_slot,
                            am.group(0),
                            f"'{am.group(0)}' does not match the verified '{age_slot['label']}' on {format_plain_date(as_of)}.",
                            f"Use ages {exp_min} through {exp_max} ({age_res['date_label']} {age_res['effective_from_plain']}).",
                        )

            # F. Child-age caregiver exception cutoffs
            child_key = "medicaid.community_engagement_caregiver_child_age" if is_med_ce else "snap.abawd_dependent_child_age_limit"
            child_slot = repo.params_by_key.get(child_key)
            child_res = repo.resolve_parameter(child_key, eff_jur, as_of)
            if child_slot and child_res["status"] == "verified":
                c_val = int(child_res["value"])
                is_inclusive = child_slot.get("unit") == "age_years_and_under"
                for cm in _CHILD_AGE_RX.finditer(sent):
                    under_n = int(cm.group(1)) if cm.group(1) else None
                    or_under_n = int(cm.group(2)) if cm.group(2) else None
                    if is_inclusive:
                        ok = (or_under_n == c_val) if or_under_n is not None else (under_n == c_val + 1)
                        canon_phrase = f"child {c_val} or under"
                    else:
                        ok = (under_n == c_val) if under_n is not None else (or_under_n == c_val - 1)
                        canon_phrase = f"child under {c_val}"
                    if not ok:
                        _emit(
                            child_slot,
                            cm.group(0),
                            f"'{cm.group(0)}' does not match the verified '{child_slot['label']}' on {format_plain_date(as_of)}.",
                            f"Use {canon_phrase} ({child_res['date_label']} {child_res['effective_from_plain']}).",
                        )

        # G. Medicaid expansion renewal month frequency
        if _MED_EXP_RENEW_RX.search(sent) and _EXPANSION_WORD_RX.search(sent) and _RENEW_WORD_RX.search(sent):
            ren_slot = repo.params_by_key.get("medicaid.renewal_frequency")
            ren_res = repo.resolve_parameter("medicaid.renewal_frequency", eff_jur, as_of)
            if ren_slot and ren_res["status"] == "verified":
                exp_m = int(ren_res["value"]["expansion_adults_months"])
                for rm in _RENEW_MONTHS_RX.finditer(sent):
                    got_m = 12 if rm.group(2) else int(rm.group(1))
                    if got_m != exp_m:
                        _emit(
                            ren_slot,
                            rm.group(0),
                            f"'{rm.group(0)}' does not match the verified Medicaid expansion renewal schedule on {format_plain_date(as_of)}.",
                            f"Use every {exp_m} months ({ren_res['date_label']} {ren_res['effective_from_plain']}).",
                        )

    return findings



def audit_caper_completeness(
    text: str,
    repo: GlossaryRepositoryV4,
    contexts: list[str],
    jurisdiction_code: str = "ALL",
    check_enabled: bool = False,
) -> dict[str, Any]:
    """Evaluates a draft notice against the 7 adverse-action CAPER / due-process elements
    defined in lint_spec.json (7 CFR 273.13, 7 CFR Part 275 Subpart C, 42 CFR 431.210,
    42 CFR 431.230, Goldberg v. Kelly, and 45 CFR Part 92).
    """
    spec = repo.lint_spec
    s = normalize_text(text)
    jur = jurisdiction_code or "ALL"
    elements_cfg = spec.get("caper_notice_elements", [])
    words = _WORD_RX.findall(s)
    preserved = extract_preserved_tokens(s, spec) if words else {"citations": [], "dates": [], "numbers": []}
    phones = [
        n for n in preserved["numbers"]
        if len(re.sub(r"\D", "", n)) >= 10 and re.search(r"[-() .]", n) and not n.startswith("$")
    ]

    elements_out: list[dict[str, Any]] = []
    present_count = 0
    action_present = False

    for cfg in elements_cfg:
        det = cfg["detector"]
        matched_val: str | None = None
        if words:
            if det == "pattern":
                m = re.search(cfg["pattern"], s, re.IGNORECASE)
                if m:
                    matched_val = m.group(0)
            elif det == "date_or_pattern":
                if preserved["dates"]:
                    matched_val = preserved["dates"][0]
                else:
                    m = re.search(cfg["pattern"], s, re.IGNORECASE)
                    if m:
                        matched_val = m.group(0)
            elif det == "citation_or_pattern":
                if preserved["citations"]:
                    matched_val = preserved["citations"][0]
                else:
                    m = re.search(cfg["pattern"], s, re.IGNORECASE)
                    if m:
                        matched_val = m.group(0)
            elif det == "contact_and_access":
                c_hit = phones[0] if phones else None
                if not c_hit:
                    cm = re.search(cfg["contact_pattern"], s, re.IGNORECASE)
                    if cm:
                        c_hit = cm.group(0)
                am = re.search(cfg["access_pattern"], s, re.IGNORECASE)
                if c_hit and am:
                    matched_val = f"{c_hit} + {am.group(0)}"

        is_present = matched_val is not None
        if is_present:
            present_count += 1
            if cfg["element_id"] == "proposed_action":
                action_present = True
        cites = select_citations(repo, cfg["entry_id"], contexts, jur)
        elem_row: dict[str, Any] = {
            "element_id": cfg["element_id"],
            "label": cfg["label"],
            "present": is_present,
            "matched": matched_val,
            "entry_id": cfg["entry_id"],
            "guidance": cfg["guidance"],
            **_cite_fields(cites),
        }
        elements_out.append(elem_row)

    req_count = len(elements_out)
    missing_count = req_count - present_count
    return {
        "checked": bool(check_enabled),
        "looks_like_adverse_notice": bool(action_present),
        "present_count": present_count,
        "required_count": req_count,
        "missing_count": missing_count,
        "complete": bool(words) and missing_count == 0,
        "elements": elements_out,
    }


