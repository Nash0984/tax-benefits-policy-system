"""Arrange one rules answer for the result page, in plain words.

The rules text can name internal checks and field names. Those sentences are left off the page.
"""

from __future__ import annotations

import re
from typing import Any

from policy_system.connect_software.api_models import (
    HumanCenteredEvaluationResponse,
    ProgramViewCard,
)

_INTERNAL = re.compile(r"QF_LIA|None !=|\b[A-Za-z]+_[A-Za-z0-9_]+\b")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_MISSING = re.compile(r"^p(\d+)\.(\w+)$")
_FIELD_WORDS = {
    "monthly_wages_cents": "Pay from work each month",
    "monthly_unearned_income_cents": "Other money each month",
}
_HOME_WORDS = {
    "has_heating_cooling_or_liheap_gt_20": "Whether you pay for heating or cooling",
    "monthly_rent_or_mortgage_cents": "Rent or mortgage each month",
}
# A note about tax refunds that applies across programs. It is not a program a person can get.
_NOT_A_PROGRAM = "Cross Program"
_NO_AMOUNT = ("$0.00", "")


def plain_text(text: str) -> str:
    """The sentences of `text` that name no internal check or field."""
    return " ".join(part for part in _SENTENCE_END.split(text) if not _INTERNAL.search(part))


def _needed(field: str) -> str:
    match = _MISSING.match(field)
    if not match:
        return _HOME_WORDS.get(field, "Another detail about your home")
    number, name = int(match.group(1)), match.group(2)
    who = "you" if number == 1 else f"person {number}"
    return f"{_FIELD_WORDS.get(name, 'Another detail')}, for {who}"


def _entry(card: ProgramViewCard) -> dict[str, Any]:
    amount = ""
    if card.monthly_display.split("/")[0] not in _NO_AMOUNT:
        amount = card.monthly_display
    elif card.annual_display.split("/")[0] not in _NO_AMOUNT:
        amount = card.annual_display
    return {
        "program": card.program,
        "amount": amount,
        "explanation": plain_text(card.explanation),
        "sources": card.authority_drawers,
    }


def result_view(response: HumanCenteredEvaluationResponse) -> dict[str, Any]:
    cards = [card for card in response.program_cards if card.program != _NOT_A_PROGRAM]
    missing = list(dict.fromkeys(_needed(field) for field in response.missing_fields_summary))
    total = response.combined_monthly_support_cents + response.combined_annual_tax_credits_cents
    return {
        "summary": "We cannot estimate an amount yet."
        if missing and total == 0
        else response.headline_summary,
        "likely": [_entry(c) for c in cards if c.status == "ELIGIBLE"],
        "unsure": [_entry(c) for c in cards if c.status not in ("ELIGIBLE", "INELIGIBLE")],
        "unlikely": [_entry(c) for c in cards if c.status == "INELIGIBLE"],
        "missing": missing,
    }
