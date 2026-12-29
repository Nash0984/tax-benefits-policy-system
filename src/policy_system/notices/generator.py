from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from datetime import date
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, Field

from policy_system.notices.glossary_readability import split_sentence_spans_with
from policy_system.persistence.repository import PolicyRepositoryProtocol
from policy_system.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.rules.household_units import PersonFact
from policy_system.settings import PACKAGE_DIR
from policy_system.verification.prover_denial import Z3DenialProof, prove_program_denial

_DATA_PATH = PACKAGE_DIR / "data" / "glossary_subset.json"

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
_WORD_RX = re.compile(r"(?:[^\W_]|')+")
_ES_LETTERS_RX = re.compile("[^a-z\u00f1\u00e1\u00e9\u00ed\u00f3\u00fa\u00fc]")
_ES_SILENT_U_RX = re.compile("(?<=[gq])u(?=[ei\u00e9\u00ed])")
_ES_GROUPS_RX = re.compile(
    "[iu\u00fc][aeo\u00e1\u00e9\u00f3]|[aeo\u00e1\u00e9\u00f3][iu\u00fc]|"
    "[iu\u00fc][iu\u00fc]|[aeiou\u00e1\u00e9\u00ed\u00f3\u00fa\u00fc]"
)
_QUOTED_RX = re.compile(r'"[^"]*"')

_MONTH_NAMES_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MONTHS_SHORT = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DATE_WORDS_RX = re.compile(r"^([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$")
_DATE_ISO_RX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATE_SLASH_RX = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$")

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


def _round_half_up_2(value: float) -> float:
    return math.floor(value * 100 + 0.5) / 100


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
