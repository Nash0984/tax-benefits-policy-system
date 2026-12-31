from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

import jinja2
from fastapi import Request
from fastapi.encoders import jsonable_encoder

from policy_system.check_documents.documents import (
    DOCTYPE_CROSS_PROGRAM_MAP,
    DocumentSubmissionEvaluationResponse,
    PreClassifiedDocument,
    inspect_upload_bytes_zero_ocr,
    mask_tin_to_last4,
)
from policy_system.connect_software.http_api import (
    AudienceLens,
    PolicyService,
)
from policy_system.decide_eligibility.rules.conformance import (
    ConformanceVector,
    load_conformance_vectors,
)
from policy_system.decide_eligibility.rules.evaluator import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.figure_years import figure_year_note
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.decide_eligibility.verification.prover_denial import clone_case_with_updates
from policy_system.decide_eligibility.verification.prover_sufficiency import (
    prove_document_sufficiency,
)
from policy_system.read_and_change_rules.chapter_addresses import DEFAULT_JURISDICTION, chapter_path
from policy_system.settings import PACKAGE_DIR, REPO_ROOT_DIR
from policy_system.stored_records.repository import (
    PolicyChapterRecord,
    verify_parameter_against_quote,
)
from policy_system.web_app.site_pages import PAGE_PATHS, build_site_shell

_TEMPLATES_DIR = PACKAGE_DIR / "templates"
_REPO_ROOT = REPO_ROOT_DIR
_VECTORS_PATH = _REPO_ROOT / "conformance" / "real_world_vectors.yaml"

_VALID_AUDIENCES: set[str] = {"caseworker", "vita_preparer", "public", "policy_editor"}

# Dates that find a chapter's earlier versions; the page's own date and today are added to them.
_CANDIDATE_PROBE_DATES: tuple[date, ...] = (
    date(2025, 6, 15),
    date(2025, 11, 15),
    date(2026, 6, 15),
)


def _fmt_cents_usd(cents: int | None) -> str:
    if cents is None:
        return "Not provided yet"
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def _fmt_param_value(value_int: int, unit: str) -> str:
    if unit == "cents":
        return _fmt_cents_usd(value_int)
    if unit == "bps":
        pct = value_int / 100.0
        return f"{int(pct)}%" if pct == int(pct) else f"{pct:.2f}%"
    if unit == "ppm":
        return f"{value_int / 10_000.0:.4f}%"
    if unit == "dollars":
        return f"${value_int:,}"
    return f"{value_int:,} ({unit})"


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _to_json_script(value: Any) -> str:
    encoded = jsonable_encoder(value)
    raw = json.dumps(encoded)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _build_jinja_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
        undefined=jinja2.StrictUndefined,
    )
    env.filters["fmt_cents"] = _fmt_cents_usd
    env.filters["fmt_param"] = _fmt_param_value
    env.filters["sha256"] = _sha256_hex
    env.filters["json_script"] = _to_json_script
    env.globals["chapter_href"] = chapter_path
    return env


def _normalize_audience(raw: str) -> AudienceLens:
    if raw == "vita_preparer":
        return "vita_preparer"
    if raw == "public":
        return "public"
    if raw == "policy_editor":
        return "policy_editor"
    return "caseworker"


def _load_vectors_safe() -> list[ConformanceVector]:
    if _VECTORS_PATH.is_file():
        return load_conformance_vectors(_VECTORS_PATH)
    return []


def _default_roster_and_case(
    jurisdiction: str, as_of: date
) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    """The one-adult example household that pages use when no conformance vector is available."""
    members = [
        PersonFact(
            person_id="p1",
            age=34,
            is_primary_applicant=True,
            purchases_and_prepares_together=True,
            monthly_wages_cents=260000,
            monthly_unearned_income_cents=0,
        )
    ]
    case = DwellingAndCaseFacts(
        jurisdiction=jurisdiction,
        as_of_date=as_of,
        monthly_rent_or_mortgage_cents=110000,
        has_heating_cooling_or_liheap_gt_20=True,
        irc_7216_consent_signed=True,
    )
    return members, case


def _select_vector(vectors: list[ConformanceVector], preset: str) -> ConformanceVector | None:
    """The vector named by the preset, else the first vector, else none."""
    return next((v for v in vectors if v.id == preset), vectors[0] if vectors else None)


def _roster_and_case_for_preset(
    chosen_vec: ConformanceVector | None, jurisdiction: str, as_of: date
) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    """The preset's household moved to this jurisdiction and date, or the example household."""
    if chosen_vec is None:
        return _default_roster_and_case(jurisdiction, as_of)
    members, case = _vector_to_roster_and_case(chosen_vec)
    return members, clone_case_with_updates(case, jurisdiction=jurisdiction, as_of_date=as_of)


def _vector_to_roster_and_case(
    vec: ConformanceVector,
) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    inp = vec.inputs
    if isinstance(inp.get("members"), list) and isinstance(inp.get("case"), dict):
        members = [PersonFact(**m_dict) for m_dict in inp["members"]]
        case_dict = dict(inp["case"])
        case_dict.setdefault("jurisdiction", vec.jurisdiction)
        case_dict.setdefault("as_of_date", vec.as_of_date)
        case_dict.setdefault("irc_7216_consent_signed", True)
        return members, DwellingAndCaseFacts(**case_dict)

    if vec.program == "SNAP":
        hh_size = int(inp.get("household_size", 1))
        raw_wages = inp.get("monthly_wages_cents")
        wages_val = None if raw_wages is None else int(raw_wages)
        unearned_val = int(inp.get("monthly_unearned_income_cents", 0))
        is_ed = bool(inp.get("has_elderly_or_disabled_member", False))
        members = [
            PersonFact(
                person_id="p1",
                age=67 if is_ed else 34,
                is_primary_applicant=True,
                is_elderly_or_disabled=is_ed,
                purchases_and_prepares_together=True,
                monthly_wages_cents=wages_val,
                monthly_unearned_income_cents=unearned_val,
                annual_investment_income_cents=0,
                monthly_medical_expenses_cents=int(inp.get("monthly_medical_expenses_cents", 0)),
                monthly_dependent_care_cents=int(inp.get("monthly_dependent_care_cents", 0)),
                monthly_child_support_paid_cents=int(
                    inp.get("monthly_child_support_paid_cents", 0)
                ),
            )
        ]
        for idx in range(2, hh_size + 1):
            members.append(
                PersonFact(
                    person_id=f"p{idx}",
                    age=max(2, 12 - idx),
                    parent_ids=["p1"],
                    claimed_as_dependent_by="p1",
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                )
            )
        case = DwellingAndCaseFacts(
            jurisdiction=vec.jurisdiction,
            as_of_date=vec.as_of_date,
            monthly_rent_or_mortgage_cents=int(inp.get("monthly_rent_or_mortgage_cents", 90000)),
            has_heating_cooling_or_liheap_gt_20=bool(
                inp.get("has_heating_cooling_or_liheap_gt_20", True)
            ),
            utility_allowance_tier=inp.get("utility_allowance_tier"),
            is_homeless_with_shelter_costs=bool(
                inp.get("is_homeless_with_shelter_costs", False)
            ),
            irc_7216_consent_signed=True,
        )
        return members, case

    if vec.program == "Medicaid":
        hh_size = int(inp.get("magi_household_size", 2))
        magi_cents = int(inp.get("monthly_magi_cents", 0))
        members = [
            PersonFact(
                person_id="p1",
                age=32,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=magi_cents,
                monthly_unearned_income_cents=0,
            )
        ]
        for idx in range(2, hh_size + 1):
            members.append(
                PersonFact(
                    person_id=f"c{idx - 1}",
                    age=7,
                    parent_ids=["p1"],
                    claimed_as_dependent_by="p1",
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                )
            )
        case = DwellingAndCaseFacts(
            jurisdiction=vec.jurisdiction,
            as_of_date=vec.as_of_date,
            monthly_rent_or_mortgage_cents=95000,
            has_heating_cooling_or_liheap_gt_20=True,
            irc_7216_consent_signed=True,
        )
        return members, case

    if vec.program == "VITA":
        net_loss = bool(inp.get("schedule_c_net_loss", False))
        members = [
            PersonFact(
                person_id="p1",
                age=38,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=180000,
                monthly_unearned_income_cents=0,
                schedule_c_net_profit_cents=-50000 if net_loss else 400000,
                schedule_c_expenses_cents=int(inp.get("schedule_c_expenses_cents", 0)),
                has_schedule_c_inventory_or_employees=bool(
                    inp.get("has_inventory_or_employees", False)
                ),
            )
        ]
        case = DwellingAndCaseFacts(
            jurisdiction=vec.jurisdiction,
            as_of_date=vec.as_of_date,
            monthly_rent_or_mortgage_cents=100000,
            has_heating_cooling_or_liheap_gt_20=True,
            irc_7216_consent_signed=True,
        )
        return members, case

    if vec.program in ("EITC", "Child Tax Credit"):
        kids = int(inp.get("qualifying_children", 0))
        wages_cents = int(inp.get("monthly_wages_cents", 200000))
        raw_tax_liab = inp.get("federal_income_tax_liability_cents")
        members = [
            PersonFact(
                person_id="p1",
                age=int(inp.get("primary_age", 34)),
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=wages_cents,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
            )
        ]
        for idx in range(1, kids + 1):
            members.append(
                PersonFact(
                    person_id=f"c{idx}",
                    age=max(2, 10 - idx * 2),
                    parent_ids=["p1"],
                    claimed_as_dependent_by="p1",
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                )
            )
        case = DwellingAndCaseFacts(
            jurisdiction=vec.jurisdiction,
            as_of_date=vec.as_of_date,
            monthly_rent_or_mortgage_cents=110000,
            has_heating_cooling_or_liheap_gt_20=True,
            federal_income_tax_liability_cents=(
                None if raw_tax_liab is None else int(raw_tax_liab)
            ),
            irc_7216_consent_signed=True,
        )
        return members, case

    if vec.program in ("PA Schedule SP Tax Forgiveness", "Philadelphia Wage Tax Refund"):
        kids = int(inp.get("qualifying_children", 2))
        wages_cents = int(inp.get("monthly_wages_cents", 180000))
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=wages_cents,
                monthly_unearned_income_cents=0,
            )
        ]
        for idx in range(1, kids + 1):
            members.append(
                PersonFact(
                    person_id=f"c{idx}",
                    age=max(3, 10 - idx * 2),
                    parent_ids=["p1"],
                    claimed_as_dependent_by="p1",
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                )
            )
        case = DwellingAndCaseFacts(
            jurisdiction=vec.jurisdiction,
            as_of_date=vec.as_of_date,
            monthly_rent_or_mortgage_cents=110000,
            has_heating_cooling_or_liheap_gt_20=True,
            is_phl_resident=bool(inp.get("is_phl_resident", True)),
            phl_wage_tax_withheld_cents=(
                int(inp["phl_wage_tax_withheld_cents"])
                if inp.get("phl_wage_tax_withheld_cents") is not None
                else None
            ),
            irc_7216_consent_signed=True,
        )
        return members, case

    if "Longtime Owner" in vec.program:
        members = [
            PersonFact(
                person_id="p1",
                age=58,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=300000,
                monthly_unearned_income_cents=0,
            )
        ]
        case = DwellingAndCaseFacts(
            jurisdiction=vec.jurisdiction,
            as_of_date=vec.as_of_date,
            monthly_rent_or_mortgage_cents=95000,
            has_heating_cooling_or_liheap_gt_20=True,
            is_homeowner_primary_residence=bool(inp.get("is_homeowner_primary_residence", True)),
            years_owned_and_occupied=int(inp.get("years_owned_and_occupied", 14)),
            property_assessed_value_cents=32000000,
            assessment_increase_1yr_bps=int(inp.get("assessment_increase_1yr_bps", 6000)),
            assessment_increase_5yr_bps=int(inp.get("assessment_increase_5yr_bps", 8500)),
            real_estate_taxes_current_or_in_payment_agreement=bool(
                inp.get("real_estate_taxes_current_or_in_payment_agreement", True)
            ),
            irc_7216_consent_signed=True,
        )
        return members, case

    members = [
        PersonFact(
            person_id="p1",
            age=35,
            is_primary_applicant=True,
            purchases_and_prepares_together=True,
            monthly_wages_cents=200000,
            monthly_unearned_income_cents=0,
        )
    ]
    case = DwellingAndCaseFacts(
        jurisdiction=vec.jurisdiction,
        as_of_date=vec.as_of_date,
        monthly_rent_or_mortgage_cents=95000,
        has_heating_cooling_or_liheap_gt_20=True,
        federal_tax_refund_cents=int(inp.get("federal_tax_refund_cents", 650000)),
        months_since_tax_refund_receipt=int(inp.get("months_since_receipt", 4)),
        irc_7216_consent_signed=True,
    )
    return members, case


def _is_https_request(request: Request) -> bool:
    fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or fwd_proto == "https"


def _sanitize_next_path(next_path: str, fallback: str = "/staff") -> str:
    cleaned = next_path.strip()
    if not cleaned.startswith("/") or cleaned.startswith("//"):
        return fallback
    return cleaned


def _base_template_context(
    svc: PolicyService,
    active_page: str,
    jurisdiction: str,
    as_of: date,
    audience: AudienceLens,
    request: Request | None = None,
) -> dict[str, Any]:
    jurs = svc._repo.list_jurisdictions()
    jur_codes = {j.code for j in jurs}
    resolved_jur = jurisdiction if jurisdiction in jur_codes else DEFAULT_JURISDICTION
    prov = svc.provenance_summary(as_of=as_of)
    chat_st = svc.chat_status()
    chain = svc._repo.jurisdiction_chain(resolved_jur)
    today = today_in(resolved_jur)
    # Links within the site leave the date out when it is today, so they keep opening on today.
    date_qs = "" if as_of == today else f"&as_of={as_of.isoformat()}"
    return {
        "site": build_site_shell(
            svc._repo,
            PAGE_PATHS.get(active_page, "/"),
        ),
        "active_page": active_page,
        "jurisdictions": jurs,
        "ctx_jurisdiction": resolved_jur,
        "ctx_chain": chain,
        "ctx_as_of": as_of.isoformat(),
        "ctx_today": today.isoformat(),
        "ctx_audience": audience,
        "ctx_qs": f"jurisdiction={resolved_jur}{date_qs}&audience={audience}",
        "provenance": prov,
        "chat_status": chat_st,
    }


def _enrich_chapter_detail(
    svc: PolicyService,
    chapter: PolicyChapterRecord,
    as_of: date,
    jurisdiction: str,
) -> dict[str, Any]:
    params = svc._repo.list_chapter_parameters(chapter_id=chapter.chapter_id, as_of=as_of)
    param_rows: list[dict[str, Any]] = []
    for p in params:
        ok, reason = verify_parameter_against_quote(p)
        param_rows.append(
            {
                "record": p,
                "formatted_value": _fmt_param_value(p.value_int, p.unit),
                "quote_verified": ok,
                "quote_reason": reason,
                "year_note": figure_year_note(p, as_of),
            }
        )

    sibling_windows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    probes = sorted({*_CANDIDATE_PROBE_DATES, as_of, today_in(jurisdiction)})
    for probe in probes:
        cand = svc._repo.get_chapter_by_slug(
            slug=chapter.slug, as_of=probe, jurisdiction=jurisdiction
        )
        if cand is not None and cand.chapter_id not in seen_ids:
            seen_ids.add(cand.chapter_id)
            sibling_windows.append(
                {
                    "chapter_id": cand.chapter_id,
                    "probe_date": probe.isoformat(),
                    "effective_from": cand.effective_from.isoformat(),
                    "effective_to": cand.effective_to.isoformat() if cand.effective_to else "open",
                    "is_current": cand.chapter_id == chapter.chapter_id,
                }
            )

    return {
        "chapter": chapter,
        "verbatim_sha256": _sha256_hex(chapter.verbatim_authority),
        "param_rows": param_rows,
        "sibling_windows": sibling_windows,
    }



def _build_document_scenario(
    scenario_id: str,
    jurisdiction: str,
    as_of: date,
) -> tuple[list[dict[str, str]], PreClassifiedDocument, list[PersonFact], DwellingAndCaseFacts]:
    scenarios = [
        {"id": "phl_w2_wage_tax_refund", "label": "Phila. W-2 Boxes 18-20 (PA SP + Wage Tax Refund)"},
        {"id": "expired_id_snap_vs_vita", "label": "Expired Driver's License (SNAP SAT vs VITA UNSAT)"},
        {"id": "pr_birth_cert_2008", "label": "Puerto Rico Birth Cert (2008 < July 1, 2010 Cutoff)"},
        {"id": "tx_stale_paystub_74d", "label": "Texas 74-Day Stale Paystub (> 60-Day A-1370 Limit)"},
        {"id": "unverified_utility_internet", "label": "Stale Utility Bill + Internet Strip (7 CFR 273.2(f)(3)(ii))"},
        {"id": "abawd_64_hours_short", "label": "Time-Limited SNAP Work Log (64 vs 80 Hours)"},
    ]
    members = [
        PersonFact(
            person_id="p1",
            age=34,
            is_primary_applicant=True,
            purchases_and_prepares_together=True,
            monthly_wages_cents=180_000,
            monthly_unearned_income_cents=0,
            annual_investment_income_cents=0,
        ),
        PersonFact(
            person_id="c1",
            age=8,
            parent_ids=["p1"],
            claimed_as_dependent_by="p1",
            purchases_and_prepares_together=True,
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        ),
    ]
    case = DwellingAndCaseFacts(
        jurisdiction=jurisdiction,
        as_of_date=as_of,
        monthly_rent_or_mortgage_cents=95_000,
        has_heating_cooling_or_liheap_gt_20=True,
        irc_7216_consent_signed=False,
    )

    if scenario_id == "expired_id_snap_vs_vita":
        doc = PreClassifiedDocument(
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            document_type="drivers_license",
            target_programs=["SNAP", "Medicaid", "VITA"],
            document_effective_date=date(2021, 5, 1),
            expiration_date=date(2025, 5, 1),
            human_confirmed=True,
        )
    elif scenario_id == "pr_birth_cert_2008":
        doc = PreClassifiedDocument(
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            document_type="pr_birth_certificate",
            document_effective_date=date(2008, 5, 14),
            human_confirmed=True,
        )
    elif scenario_id == "tx_stale_paystub_74d":
        eff_jur = "tx"
        case = clone_case_with_updates(case, jurisdiction=eff_jur)
        doc = PreClassifiedDocument(
            jurisdiction=eff_jur,
            as_of_date=as_of,
            document_type="paystub",
            document_effective_date=date(2026, 9, 10),
            gross_pay_cents=95_000,
            pay_frequency="biweekly",
            human_confirmed=True,
        )
    elif scenario_id == "unverified_utility_internet":
        case = clone_case_with_updates(case, shelter_is_questionable=True)
        doc = PreClassifiedDocument(
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            document_type="utility_bill",
            proof_type="shelter_expense",
            document_effective_date=date(2026, 8, 1),
            expense_amount_cents=25_000,
            internet_fee_cents=6_500,
            shelter_is_questionable=True,
            human_confirmed=True,
        )
    elif scenario_id == "abawd_64_hours_short":
        doc = PreClassifiedDocument(
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            document_type="abawd_work_hours_log",
            verified_monthly_hours=64,
            human_confirmed=True,
        )
    else:
        eff_jur = "phl" if jurisdiction not in {"phl"} else jurisdiction
        case = clone_case_with_updates(case, jurisdiction=eff_jur, irc_7216_consent_signed=False)
        doc = PreClassifiedDocument(
            jurisdiction=eff_jur,
            as_of_date=as_of,
            document_type="W-2",
            tax_year=2026,
            tin_or_last4="4821",
            irc_7216_consent_signed=False,
            w2_box1_wages_cents=2_400_000,
            w2_box16_state_wages_cents=2_400_000,
            w2_box17_state_tax_cents=73_680,
            w2_box18_local_wages_cents=2_400_000,
            w2_box19_local_tax_cents=89_640,
            w2_box20_locality="PHL",
            human_confirmed=True,
        )
    return scenarios, doc, members, case


def _preview_document_without_mutating_ledger(
    svc: PolicyService,
    doc: PreClassifiedDocument,
) -> DocumentSubmissionEvaluationResponse:
    from policy_system.check_documents.documents import (
        DOCTYPE_DEFAULT_PROOF_TYPE,
        FTI_FORM_TYPES,
        _build_cure_notice,
    )

    raw_json = json.dumps(jsonable_encoder(doc), sort_keys=True).encode("utf-8")
    q_rep = inspect_upload_bytes_zero_ocr(raw_json, "application/json")
    proof_cat = doc.proof_type or DOCTYPE_DEFAULT_PROOF_TYPE.get(
        doc.document_type, "income_verification"
    )
    counts_for = list(doc.target_programs or DOCTYPE_CROSS_PROGRAM_MAP.get(doc.document_type, ["SNAP"]))
    last4, _ = mask_tin_to_last4(doc.tin_or_last4)
    suff = prove_document_sufficiency(
        repo=svc._repo,
        jurisdiction=doc.jurisdiction,
        as_of_date=doc.as_of_date,
        proof_type=proof_cat,
        document_type=doc.document_type,
        target_programs=counts_for,
        confidence_bps=doc.confidence_bps,
        human_confirmed=doc.human_confirmed,
        quality_passed=q_rep.passed,
        quality_issues=q_rep.issues,
        document_effective_date=doc.document_effective_date,
        expiration_date=doc.expiration_date,
        application_stage=doc.application_stage,
        has_applicant_name=doc.has_applicant_name,
        verified_monthly_hours=doc.verified_monthly_hours,
        has_abawd_exemption_code=doc.has_abawd_exemption_code,
        reported_monthly_income_cents=doc.reported_monthly_income_cents,
        electronic_wage_match_cents=doc.electronic_wage_match_cents,
        shelter_is_questionable=doc.shelter_is_questionable,
        claiming_actual_utilities_above_sua=doc.claiming_actual_utilities_above_sua,
        masked_tin_present=(len(last4) == 4),
    )
    cure = _build_cure_notice(doc.jurisdiction, doc.as_of_date, doc.document_type, suff)
    return DocumentSubmissionEvaluationResponse(
        is_fti_record=(doc.document_type in FTI_FORM_TYPES or doc.document_type == "ssn_card"),
        record_id="preview-readonly",
        counts_for_programs=counts_for,
        quality_report=q_rep,
        sufficiency=suff,
        cure_notice=cure,
    )


