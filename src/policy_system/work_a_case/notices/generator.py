from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_denial import (
    Z3DenialProof,
    prove_program_denial,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol
from policy_system.work_a_case.notices.linting import NoticeLintIssue as NoticeLintIssue
from policy_system.work_a_case.notices.linting import NoticeLintReport as NoticeLintReport
from policy_system.work_a_case.notices.linting import (
    _mask_citations_and_quotes_v3 as _mask_citations_and_quotes_v3,
)
from policy_system.work_a_case.notices.linting import _round_half_up_2 as _round_half_up_2
from policy_system.work_a_case.notices.linting import (
    compute_readability_v3 as compute_readability_v3,
)
from policy_system.work_a_case.notices.linting import count_syllables_en as count_syllables_en
from policy_system.work_a_case.notices.linting import count_syllables_es as count_syllables_es
from policy_system.work_a_case.notices.linting import (
    extract_preserved_tokens as extract_preserved_tokens,
)
from policy_system.work_a_case.notices.linting import lint_notice_text as lint_notice_text
from policy_system.work_a_case.notices.linting import (
    load_verified_glossary_subset as load_verified_glossary_subset,
)
from policy_system.work_a_case.notices.linting import (
    normalize_preserved_token as normalize_preserved_token,
)
from policy_system.work_a_case.notices.linting import (
    validate_spanish_contraction_swaps as validate_spanish_contraction_swaps,
)

ACTIVE_JURISDICTION_CODES = frozenset(
    {'cook', 'nd', 'nm', 'id', 'or', 'ct', 'la', 'mt', 'mo', 'fl', 'ar', 'nh', 'va', 'wa', 'dc', 'ca', 'ny', 'us', 'wi', 'ky', 'as', 'mp', 'vt', 'ga', 'wv', 'nj', 'ma', 'me', 'nv', 'ok', 'pa', 'vi', 'chi', 'ia', 'nyc', 'phl', 'tn', 'gu', 'wy', 'al', 'in', 'ak', 'nc', 'ri', 'oh', 'de', 'il', 'ms', 'sd', 'md', 'ks', 'ut', 'sc', 'tx', 'hi', 'mi', 'mn', 'ne', 'pr', 'az', 'co'}
)

NoticeDecisionType = Literal[
    "APPROVAL",
    "DENIAL",
    "MORE_PROOF_NEEDED",
    "OUT_OF_SCOPE",
    "NO_VERIFIED_AUTHORITY",
]
NoticeLanguageMode = Literal["en", "es", "bilingual"]

_TAX_NOTICE_PROGRAMS = frozenset({
    "EITC",
    "Child Tax Credit",
    "Additional Child Tax Credit",
    "VITA",
    "State Earned Income Tax Credit",
    "PA Schedule SP Tax Forgiveness",
    "Pennsylvania Property Tax Rent Rebate Program",
    "Philadelphia Longtime Owner Occupants Program",
    "Philadelphia Homestead Exemption",
    "Philadelphia Wage Tax Refund",
    "Dependent Care Credit",
    "AOTC",
    "Savers Credit",
    "PTC",
})
_BENEFIT_90_DAY_PROGRAMS = frozenset({"SNAP", "Medicaid", "CHIP"})

_PLACEHOLDER_RX = re.compile(r"\{[a-z0-9_]+\}")

_MONTH_NAMES_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# Dynamic notice templates (zero hardcoded threshold digits outside {placeholder} slots per Glossary v4)
_TEMPLATES_EN: dict[str, str] = {
    "approval_headline": "Draft check: your home may qualify for {program_name} on {as_of_iso}.",
    "approval_monthly": "With your facts, your home may get {monthly_benefit} a month as of {as_of_iso}.",
    "approval_annual": "With your facts, you may get {annual_benefit} for the year as of {as_of_iso}.",
    "approval_general": "With your facts, your home meets the rules for {program_name} on {as_of_iso}.",
    "approval_steps": "This draft is for review and is not an agency notice. See the rule steps below.",
    "missing_headline": "More proof needed to check {program_name}.",
    "missing_lead": "This draft check for {program_name} is not done yet.",
    "missing_items": "Send proof within {cure_days} days for: {missing_fields}.",
    "scope_headline": "Extra step needed for {program_name}.",
    "scope_consent": "Please sign the tax consent form before we check other help.",
    "scope_vita": "Your tax return has items outside free site limits on {as_of_iso}.",
    "scope_general": "This tool does not cover all rules for {program_name} on {as_of_iso}. Check with your local office.",
    "unverified_headline": "No verified rule for {program_name} on {as_of_iso}.",
    "unverified_lead": "This tool has no verified rule for {program_name} on {as_of_iso}. This is not a denial. Check with your state or local agency.",
    "denial_headline": "Draft check: not eligible for {program_name} on {as_of_iso}.",
    "denial_lead_income": "With your facts, your home is not eligible for {program_name} on {as_of_iso} because income is over the limit.",
    "denial_lead_general": "With your facts, your home is not eligible for {program_name} on {as_of_iso} because a program rule is not met.",
    "denial_gross": "Your monthly income is {gross_income}. The limit is {gross_limit}.",
    "denial_net": "Your net income after bills is {net_income}. The limit is {net_limit}.",
    "denial_steps": "This draft is for review and is not an agency notice. See the math steps and rule links below.",
    "hearing_rights_benefit": (
        "This draft is not an agency notice. If an agency sends a notice you disagree with, "
        "you have up to {appeal_days} days to ask for a fair hearing. "
        "Call your local office for free interpreter help, disability help, or free legal aid. "
        "If you ask before the change date, you may keep your current benefits while you appeal."
    ),
    "hearing_rights_tax": (
        "This draft is not a tax agency notice. Check your numbers before you file. "
        "If a tax agency sends a notice you disagree with, follow its review steps or call free legal aid."
    ),
    "hearing_rights_other_benefit": (
        "This draft is not an agency notice. If an agency sends a notice you disagree with, "
        "check that notice for the appeal time limit. "
        "Call your local office for free interpreter help, disability help, or free legal aid."
    ),
}

_TEMPLATES_ES: dict[str, str] = {
    "approval_headline": "Borrador: cumple las reglas de {program_name_es} el {as_of_iso}.",
    "approval_monthly": "Con sus datos, su hogar puede recibir {monthly_benefit} al mes desde el {as_of_iso}.",
    "approval_annual": "Con sus datos, usted puede recibir {annual_benefit} por el a\u00f1o al {as_of_iso}.",
    "approval_general": "Con sus datos, su hogar cumple las reglas de {program_name_es} el {as_of_iso}.",
    "approval_steps": "Este borrador es de revisi\u00f3n y no es un aviso oficial. Vea los pasos de abajo.",
    "missing_headline": "Faltan pruebas para revisar {program_name_es}.",
    "missing_lead": "A\u00fan no se puede terminar esta revisi\u00f3n de {program_name_es}.",
    "missing_items": "Env\u00ede pruebas dentro de {cure_days} d\u00edas para: {missing_fields}.",
    "scope_headline": "Paso extra para {program_name_es}.",
    "scope_consent": "Firme el permiso fiscal antes de revisar otra ayuda.",
    "scope_vita": "Su declaraci\u00f3n tiene datos fuera del sitio gratis el {as_of_iso}.",
    "scope_general": "Esta herramienta no cubre todas las reglas de {program_name_es} el {as_of_iso}. Consulte con su oficina local.",
    "unverified_headline": "Sin regla verificada para {program_name_es} el {as_of_iso}.",
    "unverified_lead": "Esta herramienta no tiene una regla verificada para {program_name_es} el {as_of_iso}. Esto no es una negativa. Consulte con su agencia local.",
    "denial_headline": "Borrador: no cumple las reglas de {program_name_es} el {as_of_iso}.",
    "denial_lead_income": "Con sus datos, su hogar no cumple las reglas de {program_name_es} el {as_of_iso} porque sus ingresos superan el l\u00edmite.",
    "denial_lead_general": "Con sus datos, su hogar no cumple las reglas de {program_name_es} el {as_of_iso} porque falta cumplir una regla.",
    "denial_gross": "Su ingreso mensual es {gross_income}. El l\u00edmite es {gross_limit}.",
    "denial_net": "Su ingreso neto tras gastos es {net_income}. El l\u00edmite es {net_limit}.",
    "denial_steps": "Este borrador es de revisi\u00f3n y no es un aviso oficial. Vea los pasos de c\u00e1lculo y las reglas abajo.",
    "hearing_rights_benefit": (
        "Este borrador no es un aviso oficial. Si la agencia env\u00eda una decisi\u00f3n y usted no est\u00e1 de acuerdo, "
        "tiene hasta {appeal_days} d\u00edas para pedir una vista justa. "
        "Llame a su oficina local para pedir int\u00e9rprete gratis, ayuda por discapacidad o ayuda legal gratis. "
        "Si apela antes de la fecha de cambio, puede mantener sus beneficios mientras apela."
    ),
    "hearing_rights_tax": (
        "Este borrador no es un aviso fiscal oficial. Revise sus datos antes de declarar. "
        "Si la agencia fiscal env\u00eda un aviso y no est\u00e1 de acuerdo, siga sus pasos o llame a ayuda legal gratis."
    ),
    "hearing_rights_other_benefit": (
        "Este borrador no es un aviso oficial. Si la agencia env\u00eda un aviso y no est\u00e1 de acuerdo, "
        "vea el plazo en ese aviso. "
        "Llame a su oficina local para pedir int\u00e9rprete gratis, ayuda por discapacidad o ayuda legal gratis."
    ),
}


class GlossaryTermExplanation(BaseModel):
    entry_id: str
    concept_id: str
    jurisdiction_code: str = "us"
    replaces_entry_id: str | None = None
    term: str
    plain_term: str
    plain_definition: str
    authority_citation: str = ""
    authority_url: str = ""


class StatutoryNotice(BaseModel):
    program: str
    resolved_program_display_name: str = ""
    jurisdiction: str
    as_of_date: date
    language: NoticeLanguageMode = "en"
    notice_type: NoticeDecisionType
    action_headline: str
    plain_reason_paragraphs: list[str]
    spanish_action_headline: str | None = None
    spanish_reason_paragraphs: list[str] = Field(default_factory=list)
    spanish_fair_hearing_and_appeal_rights: str | None = None
    spanish_lint_report: NoticeLintReport | None = None
    glossary_terms_explained: list[GlossaryTermExplanation] = Field(default_factory=list)
    worksheet_lines: list[WorksheetLine] = Field(default_factory=list)
    violated_rule_ids: list[str] = Field(default_factory=list)
    statutory_citations: list[str] = Field(default_factory=list)
    fair_hearing_and_appeal_rights: str
    lint_report: NoticeLintReport


def render_template_placeholders(template: str, ctx: dict[str, Any]) -> str:
    """Renders a zero-digit prose template strictly from verified placeholder slots."""
    stripped = _PLACEHOLDER_RX.sub("VALUE", template)
    if re.search(r"\d", stripped):
        raise ValueError(f"Template contains hardcoded digits outside placeholders: {template!r}")

    def _sub(match: re.Match[str]) -> str:
        key = match.group(0)[1:-1]
        if key not in ctx:
            raise KeyError(f"Missing verified placeholder '{key}'")
        return str(ctx[key])

    return _PLACEHOLDER_RX.sub(_sub, template)


def resolve_peer_entry_v3(entry_id: str, jurisdiction: str) -> dict[str, Any]:
    """
    Resolves a federal ('us') or local peer entry using first-class replaces_entry_id links.
    Fails closed if the target entry is unverified or marked not_used_in without replacement.
    """
    subset = load_verified_glossary_subset()
    entries_by_id = {e["entry_id"]: e for e in subset["entries"]}
    bindings_by_entry: dict[str, list[dict[str, Any]]] = {}
    for b in subset["bindings"]:
        bindings_by_entry.setdefault(b["entry_id"], []).append(b)

    if entry_id not in entries_by_id:
        raise KeyError(f"Unknown Glossary v4 entry_id: {entry_id}")

    base_entry = entries_by_id[entry_id]
    if base_entry.get("verification_status") != "verified":
        raise ValueError(f"BLOCKED_UNVERIFIED_ENTRY: {entry_id}")

    chain_jurs = [jurisdiction]
    if jurisdiction == "phl":
        chain_jurs.append("pa")
    elif jurisdiction == "nyc":
        chain_jurs.append("ny")

    replacements = [
        e
        for j_code in chain_jurs
        for e in subset["entries"]
        if e.get("replaces_entry_id") == entry_id and e.get("jurisdiction_code") == j_code
    ]
    for rep in replacements:
        if rep.get("verification_status") != "verified":
            raise ValueError(f"BLOCKED_UNVERIFIED_REPLACEMENT: {rep['entry_id']}")

    if jurisdiction in base_entry.get("not_used_in", []) and not replacements:
        raise ValueError(f"NOT_USED_IN_JURISDICTION: {entry_id} is excluded in {jurisdiction}")

    chosen = replacements[0] if replacements else base_entry
    binds = bindings_by_entry.get(chosen["entry_id"], [])
    return {
        "entry": chosen,
        "replaced_federal_entry_id": entry_id if replacements else None,
        "bindings": binds,
    }


def _fmt_usd(cents: int) -> str:
    dollars, rem = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}${dollars:,}.{rem:02d}"


def _explain_term(
    ent: dict[str, Any], binds: list[dict[str, Any]], **overrides: Any
) -> GlossaryTermExplanation:
    """Builds the resident-facing explanation of one glossary entry and its first authority."""
    fields: dict[str, Any] = {
        "entry_id": str(ent["entry_id"]),
        "concept_id": str(ent["entry_id"]),
        "jurisdiction_code": str(ent["jurisdiction_code"]),
        "replaces_entry_id": ent.get("replaces_entry_id"),
        "term": str(ent["term"]),
        "plain_term": str(ent["resident_plain_term"]),
        "plain_definition": str(ent["resident_definition"]),
        "authority_citation": str(binds[0]["citation_label"]) if binds else "",
        "authority_url": str(binds[0]["authority_url"]) if binds else "",
    }
    fields.update(overrides)
    return GlossaryTermExplanation(**fields)


def _select_glossary_terms_v3(program: str, jurisdiction: str) -> list[GlossaryTermExplanation]:
    subset = load_verified_glossary_subset()
    bindings_by_entry: dict[str, list[dict[str, Any]]] = {}
    for b in subset["bindings"]:
        bindings_by_entry.setdefault(b["entry_id"], []).append(b)

    candidate_ids: list[str] = []
    if program == "SNAP":
        candidate_ids.extend(["snap-allotment", "snap-gross-income", "snap-excess-shelter"])
    elif program in {"Medicaid", "CHIP"}:
        candidate_ids.extend(["medicaid-magi", "medicaid-household", "appeal-fair-hearing"])
    elif program in {"EITC", "State Earned Income Tax Credit"}:
        candidate_ids.extend(["tax-eitc", "tax-earned-income"])
    elif program == "PA Schedule SP Tax Forgiveness":
        candidate_ids.extend(["pa-tax-forgiveness"])
    elif program == "Philadelphia Homestead Exemption":
        candidate_ids.extend(["phl-homestead-exemption"])
    elif program == "Philadelphia Longtime Owner Occupants Program":
        candidate_ids.extend(["phl-loop-relief"])
    elif program == "Philadelphia Wage Tax Refund":
        candidate_ids.extend(["phl-wage-tax-refund"])
    elif program == "LIHEAP":
        candidate_ids.extend(["liheap-heating-cooling"])

    entries_by_id = {e["entry_id"]: e for e in subset["entries"]}
    matched: list[GlossaryTermExplanation] = []
    seen: set[str] = set()

    for cid in candidate_ids:
        if cid not in entries_by_id:
            continue
        try:
            res = resolve_peer_entry_v3(cid, jurisdiction)
        except ValueError:
            continue
        ent = res["entry"]
        if ent["entry_id"] in seen:
            continue
        seen.add(ent["entry_id"])
        binds = res["bindings"]
        matched.append(_explain_term(ent, binds))

    # Also include additive local peer entries for the active jurisdiction
    chain_jurs = [jurisdiction]
    if jurisdiction == "phl":
        chain_jurs.append("pa")
    elif jurisdiction == "nyc":
        chain_jurs.append("ny")

    for ent in subset["entries"]:
        if len(matched) >= 4:
            break
        if ent["jurisdiction_code"] in chain_jurs and ent["entry_id"] not in seen:
            if program.lower() in str(ent.get("canonical_domain", "")).lower() or program in {"SNAP", "PA Schedule SP Tax Forgiveness"}:
                binds = bindings_by_entry.get(ent["entry_id"], [])
                seen.add(ent["entry_id"])
                matched.append(_explain_term(ent, binds))

    if len(matched) < 3:
        for ent in subset["entries"]:
            if len(matched) >= 3:
                break
            if ent["jurisdiction_code"] == "us" and ent["audience"] == "resident" and ent["entry_id"] not in seen:
                if jurisdiction in ent.get("not_used_in", []):
                    continue
                binds = bindings_by_entry.get(ent["entry_id"], [])
                seen.add(ent["entry_id"])
                matched.append(_explain_term(ent, binds, jurisdiction_code="us", replaces_entry_id=None))
    return matched


def generate_statutory_notice(
    repo: PolicyRepositoryProtocol,
    program: str,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    enforce_lint_gate: bool = True,
    language: NoticeLanguageMode = "en",
) -> StatutoryNotice:
    """
    Generates a deterministic plain-language English, Spanish, or side-by-side bilingual
    approval, denial, or missing-proof notice under 7 CFR 272.4(b), 7 CFR 273.10(g),
    42 CFR 431.210, 42 CFR 435.905(b), and Goldberg v. Kelly, 397 U.S. 254 (1970).
    Resolves dynamic placeholders from the unified SQL parameters table and fails closed
    on out-of-scope jurisdictions, unverified windows, readability violations, or dropped facts.
    """
    if case.jurisdiction not in ACTIVE_JURISDICTION_CODES:
        raise ValueError(
            f"Jurisdiction '{case.jurisdiction}' is outside the {len(ACTIVE_JURISDICTION_CODES)} verified jurisdictions; "
            "notice generation failed closed."
        )

    ev = MultiProgramEvaluator(repo).evaluate_all(members, case)
    det: ProgramDetermination | None = next((r for r in ev.results if r.program == program), None)
    if det is None:
        raise ValueError(
            f"Program '{program}' has no verified determination in '{case.jurisdiction}'."
        )
    if det.status == "RULE_REVIEW_REQUIRED":
        raise ValueError(
            f"A published rule check for '{program}' must be resolved before a notice can "
            "be issued; notice generation failed closed."
        )

    proof: Z3DenialProof | None = None
    if det.status == "INELIGIBLE":
        proof = prove_program_denial(repo, program, members, case)

    # Resolve cure window days directly from unified SQL parameters table (fails closed if out-of-window)
    cure_param_key = (
        "doc_cure_window_renewal_days"
        if getattr(case, "application_stage", "initial") == "renewal" and case.jurisdiction in {"pa", "phl"}
        else "doc_cure_window_initial_days"
    )
    resolved_cure = repo.resolve_parameters(
        jurisdiction=case.jurisdiction,
        as_of=case.as_of_date,
        keys_and_dimensions=[
            (cure_param_key, "default"),
            ("snap_qc_error_tolerance_cents", "default"),
            ("eitc_investment_income_limit_cents", "default"),
        ],
    )
    cure_rec = resolved_cure.get((cure_param_key, "default"))
    if not resolved_cure:
        raise ValueError(
            f"BLOCKED_UNVERIFIED_PARAMETER: No verified parameter window covers "
            f"'{case.jurisdiction}' on {case.as_of_date.isoformat()}."
        )
    cure_days = cure_rec.value_int if cure_rec is not None else 10
    cure_cite = cure_rec.citation if cure_rec is not None else "7 CFR sec. 273.2(f)" 

    # Peer entry resolution for Puerto Rico (PAN replaces mainland SNAP under 7 U.S.C. 2028)
    short_prog_en_map = {
        "SNAP": "Food Help (SNAP)",
        "Medicaid": "Health Coverage (Medicaid)",
        "CHIP": "Child Health Coverage (CHIP)",
        "LIHEAP": "Home Energy Help (LIHEAP)",
        "EITC": "Federal Earned Income Tax Credit",
        "State Earned Income Tax Credit": "State Earned Income Credit",
        "PA Schedule SP Tax Forgiveness": "PA Tax Forgiveness",
        "Pennsylvania Property Tax Rent Rebate Program": "PA Property Tax Rebate",
        "Philadelphia Longtime Owner Occupants Program": "Phila. Homeowner Tax Cap",
        "Philadelphia Homestead Exemption": "Phila. Homestead Cut",
        "Philadelphia Wage Tax Refund": "Phila. Wage Tax Refund",
    }
    short_prog_es_map = {
        "SNAP": "Ayuda de Alimentos",
        "Medicaid": "Salud Medicaid",
        "CHIP": "Salud Infantil",
        "LIHEAP": "Ayuda de Energ\u00eda",
        "EITC": "Cr\u00e9dito por Ingreso del Trabajo",
        "State Earned Income Tax Credit": "Cr\u00e9dito Estatal del Trabajo",
        "PA Schedule SP Tax Forgiveness": "Alivio Fiscal de PA",
        "Pennsylvania Property Tax Rent Rebate Program": "Reembolso de Propiedad de PA",
        "Philadelphia Longtime Owner Occupants Program": "Tope Fiscal de Filadelfia",
        "Philadelphia Homestead Exemption": "Descuento Residencial de Filadelfia",
        "Philadelphia Wage Tax Refund": "Reembolso Salarial de Filadelfia",
    }

    extra_cites: set[str] = set()
    if program == "SNAP" and case.jurisdiction != "pr":
        extra_cites.update({"7 CFR sec. 273.10(g)", cure_cite})
        if language in {"es", "bilingual"}:
            extra_cites.add("7 CFR sec. 272.4(b)")
    elif program in {"Medicaid", "CHIP"}:
        extra_cites.add("42 CFR sec. 431.210")
        if language in {"es", "bilingual"}:
            extra_cites.add("42 CFR sec. 435.905(b)")
    elif program not in _TAX_NOTICE_PROGRAMS and det.status == "MISSING_FACTS":
        extra_cites.add(cure_cite)

    if case.jurisdiction == "pr" and program == "SNAP":
        peer_pr = resolve_peer_entry_v3("snap-allotment", "pr")
        prog_en = "Puerto Rico Nutrition Assistance (PAN)"
        prog_es = "Programa de Asistencia Nutricional (PAN)"
        extra_cites.add("7 U.S.C. 2028")
        for b in peer_pr["bindings"]:
            extra_cites.add(str(b["citation_label"]))
    elif case.jurisdiction in {"pa", "phl"} and program == "State Earned Income Tax Credit":
        peer_pa = resolve_peer_entry_v3("tax-eitc", "pa")
        prog_en = str(peer_pa["entry"]["term"])
        prog_es = "Cr\u00e9dito para Trabajadores de PA"
    else:
        prog_en = short_prog_en_map.get(program, program)
        prog_es = short_prog_es_map.get(program, program)

    ws_map = {w.step: w.amount_cents for w in det.worksheet}
    ctx: dict[str, Any] = {
        "program_name": prog_en,
        "program_name_es": prog_es,
        "as_of_iso": case.as_of_date.isoformat(),
        "monthly_benefit": _fmt_usd(det.monthly_amount_cents),
        "annual_benefit": _fmt_usd(det.annual_amount_cents),
        "cure_days": cure_days,
        "appeal_days": 90,
        "missing_fields": ", ".join(f.replace("_", " ") for f in det.missing_fields[:4]) or "income",
        "gross_income": _fmt_usd(ws_map.get("gross_income", 0)),
        "gross_limit": _fmt_usd(ws_map.get("gross_limit", 0)),
        "net_income": _fmt_usd(ws_map.get("net_income", 0)),
        "net_limit": _fmt_usd(ws_map.get("net_limit", 0)),
    }

    en_paras: list[str] = []
    es_paras: list[str] = []

    if det.status == "ELIGIBLE":
        notice_type: NoticeDecisionType = "APPROVAL"
        en_head = render_template_placeholders(_TEMPLATES_EN["approval_headline"], ctx)
        es_head = render_template_placeholders(_TEMPLATES_ES["approval_headline"], ctx)
        body_key = "approval_monthly" if det.monthly_amount_cents > 0 else ("approval_annual" if det.annual_amount_cents > 0 else "approval_general")
        en_paras.extend([render_template_placeholders(_TEMPLATES_EN[body_key], ctx), render_template_placeholders(_TEMPLATES_EN["approval_steps"], ctx)])
        es_paras.extend([render_template_placeholders(_TEMPLATES_ES[body_key], ctx), render_template_placeholders(_TEMPLATES_ES["approval_steps"], ctx)])
    elif det.status == "MISSING_FACTS":
        notice_type = "MORE_PROOF_NEEDED"
        en_head = render_template_placeholders(_TEMPLATES_EN["missing_headline"], ctx)
        es_head = render_template_placeholders(_TEMPLATES_ES["missing_headline"], ctx)
        en_paras.extend([render_template_placeholders(_TEMPLATES_EN["missing_lead"], ctx), render_template_placeholders(_TEMPLATES_EN["missing_items"], ctx)])
        es_paras.extend([render_template_placeholders(_TEMPLATES_ES["missing_lead"], ctx), render_template_placeholders(_TEMPLATES_ES["missing_items"], ctx)])
    elif det.status in {"OUT_OF_SCOPE", "CONSENT_REQUIRED"}:
        notice_type = "OUT_OF_SCOPE"
        en_head = render_template_placeholders(_TEMPLATES_EN["scope_headline"], ctx)
        es_head = render_template_placeholders(_TEMPLATES_ES["scope_headline"], ctx)
        scope_key = "scope_consent" if det.status == "CONSENT_REQUIRED" else ("scope_vita" if program == "VITA" else "scope_general")
        en_paras.append(render_template_placeholders(_TEMPLATES_EN[scope_key], ctx))
        es_paras.append(render_template_placeholders(_TEMPLATES_ES[scope_key], ctx))
    elif det.status == "NO_VERIFIED_AUTHORITY":
        notice_type = "NO_VERIFIED_AUTHORITY"
        en_head = render_template_placeholders(_TEMPLATES_EN["unverified_headline"], ctx)
        es_head = render_template_placeholders(_TEMPLATES_ES["unverified_headline"], ctx)
        en_paras.append(render_template_placeholders(_TEMPLATES_EN["unverified_lead"], ctx))
        es_paras.append(render_template_placeholders(_TEMPLATES_ES["unverified_lead"], ctx))
    else:
        notice_type = "DENIAL"
        en_head = render_template_placeholders(_TEMPLATES_EN["denial_headline"], ctx)
        es_head = render_template_placeholders(_TEMPLATES_ES["denial_headline"], ctx)
        over_gross = "gross_income" in ws_map and "gross_limit" in ws_map and ws_map["gross_income"] > ws_map["gross_limit"]
        over_net = "net_income" in ws_map and "net_limit" in ws_map and ws_map["net_income"] > ws_map["net_limit"] and "categorical_eligibility" not in ws_map
        lead_key = "denial_lead_income" if (over_gross or over_net) else "denial_lead_general"
        detail_key = "denial_gross" if over_gross else ("denial_net" if over_net else "denial_steps")
        en_paras.extend([render_template_placeholders(_TEMPLATES_EN[lead_key], ctx), render_template_placeholders(_TEMPLATES_EN[detail_key], ctx)])
        es_paras.extend([render_template_placeholders(_TEMPLATES_ES[lead_key], ctx), render_template_placeholders(_TEMPLATES_ES[detail_key], ctx)])

    if program in _TAX_NOTICE_PROGRAMS:
        hearing_key = "hearing_rights_tax"
    elif program in _BENEFIT_90_DAY_PROGRAMS and not (program == "SNAP" and case.jurisdiction == "pr") and det.status != "NO_VERIFIED_AUTHORITY":
        hearing_key = "hearing_rights_benefit"
    else:
        hearing_key = "hearing_rights_other_benefit"
    en_hearing = render_template_placeholders(_TEMPLATES_EN[hearing_key], ctx)
    es_hearing = render_template_placeholders(_TEMPLATES_ES[hearing_key], ctx)

    en_lint = lint_notice_text(
        [en_head, *en_paras, en_hearing],
        language="en",
        jurisdiction=case.jurisdiction,
    )
    en_ref_text = " ".join([en_head, *en_paras, en_hearing])
    es_lint = lint_notice_text(
        [es_head, *es_paras, es_hearing],
        language="es",
        jurisdiction=case.jurisdiction,
        reference_source_text=en_ref_text,
    )

    if enforce_lint_gate:
        if language in {"en", "bilingual"} and not en_lint.passed:
            err_summary = "; ".join(f"{i.rule_id}: {i.message}" for i in en_lint.issues)
            raise ValueError(f"English notice failed Glossary v4 lint gate: {err_summary}")
        if language in {"es", "bilingual"} and not es_lint.passed:
            err_summary = "; ".join(f"{i.rule_id}: {i.message}" for i in es_lint.issues)
            raise ValueError(f"Spanish notice failed Glossary v4 lint gate: {err_summary}")

    cites = sorted(
        set(det.citations)
        | set(proof.violated_citations if proof else [])
        | extra_cites
    )

    if language == "es":
        return StatutoryNotice(
            program=program,
            resolved_program_display_name=prog_es,
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            language="es",
            notice_type=notice_type,
            action_headline=es_head,
            plain_reason_paragraphs=es_paras,
            spanish_action_headline=es_head,
            spanish_reason_paragraphs=es_paras,
            spanish_fair_hearing_and_appeal_rights=es_hearing,
            spanish_lint_report=es_lint,
            glossary_terms_explained=_select_glossary_terms_v3(program, case.jurisdiction),
            worksheet_lines=det.worksheet,
            violated_rule_ids=list(proof.violated_rule_ids) if proof else [],
            statutory_citations=cites,
            fair_hearing_and_appeal_rights=es_hearing,
            lint_report=es_lint,
        )

    return StatutoryNotice(
        program=program,
        resolved_program_display_name=prog_en,
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date,
        language=language,
        notice_type=notice_type,
        action_headline=en_head,
        plain_reason_paragraphs=en_paras,
        spanish_action_headline=es_head if language == "bilingual" else None,
        spanish_reason_paragraphs=es_paras if language == "bilingual" else [],
        spanish_fair_hearing_and_appeal_rights=es_hearing if language == "bilingual" else None,
        spanish_lint_report=es_lint if language == "bilingual" else None,
        glossary_terms_explained=_select_glossary_terms_v3(program, case.jurisdiction),
        worksheet_lines=det.worksheet,
        violated_rule_ids=list(proof.violated_rule_ids) if proof else [],
        statutory_citations=cites,
        fair_hearing_and_appeal_rights=en_hearing,
        lint_report=en_lint,
    )
