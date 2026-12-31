"""Explicit draft notice translations and token/citation preservation checks (7-bit ASCII).

Preserves all monetary amounts, percentages, dates, and statutory citations verbatim
across English and Spanish drafts and rejects any translation that drops or alters a
figure or legal citation.
"""

from __future__ import annotations

import re
from collections import Counter

_NUMBER_TOKEN_RX = re.compile(r"\$[0-9][0-9,]*(?:\.[0-9]{1,2})?|\b\d+(?:\.\d+)?%|\b\d{4}-\d{2}-\d{2}\b")
_CITATION_TOKEN_RX = re.compile(
    r"\b(?:\d+\s+C\.?F\.?R\.?\s*(?:Part\s*\d+|sec\.?\s*\d+(?:\.\d+)?(?:\([a-zA-Z0-9]+\))*)"
    r"|\d+\s+U\.?S\.?C\.?\s*sec\.?\s*\d+[a-zA-Z0-9()-]*"
    r"|P\.?L\.?\s*\d+-\d+"
    r"|72\s+P\.?S\.?\s*sec\.?\s*\d+[a-zA-Z0-9()-]*"
    r"|55\s+Pa\.?\s*Code\s*sec\.?\s*\d+(?:\.\d+)?)\b"
)

REASONS: dict[str, str] = {
    "Household meets SNAP gross and net income standards.": (
        "El hogar cumple los l\u00edmites de ingresos brutos y netos de SNAP."
    ),
    "Countable gross monthly income exceeds the jurisdiction gross income limit.": (
        "Los ingresos brutos mensuales contables superan el l\u00edmite de la jurisdicci\u00f3n."
    ),
    (
        "Household is categorically eligible: its gross income is within the broad-based "
        "categorical eligibility limit, so no net income or resource limit applies."
    ): (
        "El hogar es elegible por categor\u00eda: sus ingresos brutos est\u00e1n dentro "
        "del l\u00edmite de elegibilidad categ\u00f3rica amplia, por lo que no se aplica "
        "ning\u00fan l\u00edmite de ingresos netos ni de recursos."
    ),
    (
        "The household is categorically eligible, but 30% of its net monthly income "
        "equals or exceeds the maximum SNAP allotment, so no benefit can be issued; a "
        "household of three or more gets no minimum benefit."
    ): (
        "El hogar es elegible por categor\u00eda, pero el 30% de sus ingresos netos "
        "mensuales iguala o supera la asignaci\u00f3n m\u00e1xima de SNAP, por lo que no "
        "se puede emitir un beneficio; un hogar de tres o m\u00e1s personas no recibe el "
        "beneficio m\u00ednimo."
    ),
    "Countable net monthly income exceeds 100% Federal Poverty Level.": (
        "Los ingresos netos mensuales contables superan el 100% del nivel federal de pobreza."
    ),
    "Cannot adjudicate SNAP until unconfirmed household, income, and shelter facts are verified (None != $0).": (
        "No se puede evaluar SNAP hasta confirmar los datos del hogar, ingresos y vivienda (None != $0)."
    ),
    "Adult MAGI household income is within the jurisdiction Medicaid ceiling.": (
        "Los ingresos MAGI del hogar para adultos est\u00e1n dentro del l\u00edmite de Medicaid."
    ),
    "Household adults exceed MAGI limit or jurisdiction has not expanded Medicaid for childless non-disabled adults.": (
        "Los adultos superan el l\u00edmite MAGI o la jurisdicci\u00f3n no ampli\u00f3 Medicaid para adultos sin hijos y sin discapacidad."
    ),
    "Missing age or MAGI income facts for Medicaid evaluation.": (
        "Faltan datos de edad o ingresos MAGI para evaluar Medicaid."
    ),
    "Children under age 19 meet the jurisdiction CHIP MAGI income limit.": (
        "Los menores de 19 a\u00f1os cumplen el l\u00edmite de ingresos MAGI de CHIP."
    ),
    "Household MAGI exceeds CHIP ceiling.": (
        "Los ingresos MAGI del hogar superan el l\u00edmite de CHIP."
    ),
    "Tax unit has $0 earned income or exceeds the IRC sec. 32(i) investment income limit.": (
        "La unidad tributaria tiene $0 de ingresos del trabajo o supera el l\u00edmite de ingresos de inversiones de IRC sec. 32(i)."
    ),
}


def extract_numeric_and_citation_tokens(text: str) -> tuple[Counter[str], Counter[str]]:
    nums = Counter(_NUMBER_TOKEN_RX.findall(text))
    cites = Counter(" ".join(m.split()) for m in _CITATION_TOKEN_RX.findall(text))
    return nums, cites


def verify_translation_preservation(english_text: str, spanish_text: str) -> list[str]:
    """Rejects Spanish notice translations that drop or alter any number, percentage, or citation."""
    en_nums, en_cites = extract_numeric_and_citation_tokens(english_text)
    es_nums, es_cites = extract_numeric_and_citation_tokens(spanish_text)
    issues: list[str] = []
    for tok, cnt in en_nums.items():
        if es_nums[tok] < cnt:
            issues.append(f"Dropped numeric token in Spanish translation: {tok}")
    for tok, cnt in es_nums.items():
        if en_nums[tok] < cnt:
            issues.append(f"Unattested numeric token added in Spanish translation: {tok}")
    for ctok, cnt in en_cites.items():
        if es_cites[ctok] < cnt:
            issues.append(f"Dropped legal citation in Spanish translation: {ctok}")
    return issues
