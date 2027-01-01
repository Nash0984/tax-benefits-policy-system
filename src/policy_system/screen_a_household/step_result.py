"""Arrange one rules answer for the result page, in plain words.

The rules text can name internal checks and field names. Those sentences are left off the page.
"""

from __future__ import annotations

import re
from typing import Any

from policy_system.connect_software.api_models import (
    _TAX_CREDIT_PROGRAMS,
    HumanCenteredEvaluationResponse,
    ProgramViewCard,
)

_INTERNAL = re.compile(r"QF_LIA|None !=|\b[A-Za-z]+_[A-Za-z0-9_]+\b")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_MISSING = re.compile(r"^p(\d+)\.(\w+)$")
_FIELD_WORDS = {
    "monthly_wages_cents": "Pay from work each month",
    "monthly_unearned_income_cents": "Other money each month",
    "purchases_and_prepares_together": "Whether you buy and cook food together",
}
_HOME_WORDS = {
    "has_heating_cooling_or_liheap_gt_20": "Whether you pay for heating or cooling",
    "monthly_rent_or_mortgage_cents": "Rent or mortgage each month",
}
# A note about tax refunds that applies across programs. It is not a program a person can get.
_NOT_A_PROGRAM = "Cross Program"
_NO_AMOUNT = ("$0.00", "")
# Money that arrives by the year. The rules also give a twelfth of it as a monthly figure.
_YEARLY_PROGRAMS = frozenset(_TAX_CREDIT_PROGRAMS) | {
    "Summer EBT",
    "LIHEAP",
    "State Child Tax Credit",
    "Child and Dependent Care Tax Credit",
    "Saver's Credit and Saver's Match",
    "Pennsylvania Property Tax Rent Rebate Program",
    "Philadelphia Homestead Exemption",
    "Philadelphia Longtime Owner Occupants Program",
    "NYC School Tax Credit",
}
_MAIN_PROGRAMS = frozenset({"SNAP", "Medicaid", "Medicaid for adults"})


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


def _amount(card: ProgramViewCard) -> str:
    """The card's money with the period it is paid for. Tax credits are paid by the year."""
    # With no monthly figure, a yearly one must still be shown.
    yearly = card.program in _YEARLY_PROGRAMS or card.monthly_display.split("/")[0] in _NO_AMOUNT
    figure = (card.annual_display if yearly else card.monthly_display).split("/")[0]
    if figure in _NO_AMOUNT:
        return ""
    return f"{figure} {'a year' if yearly else 'a month'}"


def _entry(card: ProgramViewCard) -> dict[str, Any]:
    explanation = plain_text(card.explanation)
    # A "likely not" must keep a reason even when the engine's own one names internal checks.
    if card.status == "INELIGIBLE" and explanation != card.explanation.strip():
        explanation = f"Your answers do not meet this program's rules. {explanation}".strip()
    return {
        "program": card.program,
        "amount": _amount(card),
        "reason": _SENTENCE_END.split(explanation)[0],
        "explanation": explanation,
        "sources": card.authority_drawers,
    }


def _children_on_medicaid(cards: list[ProgramViewCard]) -> list[dict[str, Any]]:
    """The Medicaid card answers for adults. The CHIP card says when the children have Medicaid."""
    for card in cards:
        if card.program == "CHIP" and "qualify for Medicaid" in card.explanation:
            entry = _entry(card)
            reason = next(
                part
                for part in _SENTENCE_END.split(card.explanation)
                if "qualify for Medicaid" in part
            )
            return [
                entry
                | {
                    "program": "Medicaid for the children",
                    "amount": "",
                    "reason": reason,
                    "explanation": reason,
                }
            ]
    return []


def _totals(response: HumanCenteredEvaluationResponse) -> list[dict[str, str]]:
    amounts = (
        (response.combined_monthly_support_cents, "estimated a month on average, outside tax credits"),
        (response.combined_annual_tax_credits_cents, "estimated each year in tax credits"),
    )
    if not any(cents for cents, _ in amounts):
        return []
    return [
        {"amount": f"${cents // 100:,}.{cents % 100:02d}", "label": label}
        for cents, label in amounts
    ]


def result_view(
    response: HumanCenteredEvaluationResponse, *, has_children: bool = False
) -> dict[str, Any]:
    cards = [card for card in response.program_cards if card.program != _NOT_A_PROGRAM]
    # The Medicaid card answers for adults. Say so when there are children it does not cover.
    if has_children:
        cards = [
            card.model_copy(update={"program": "Medicaid for adults"})
            if card.program == "Medicaid"
            else card
            for card in cards
        ]
    missing = list(dict.fromkeys(_needed(field) for field in response.missing_fields_summary))
    likely = [_entry(c) for c in cards if c.status == "ELIGIBLE"] + _children_on_medicaid(cards)
    unsure = [_entry(c) for c in cards if c.status not in ("ELIGIBLE", "INELIGIBLE")]
    total = response.combined_monthly_support_cents + response.combined_annual_tax_credits_cents
    # With no money found and a main program undecided, "nothing" would be a guess.
    cannot_estimate = total == 0 and bool(
        missing or {entry["program"] for entry in unsure} & _MAIN_PROGRAMS
    )
    return {
        "summary": "We cannot estimate an amount yet."
        if cannot_estimate
        else response.headline_summary,
        "cannot_estimate": cannot_estimate,
        "totals": _totals(response),
        "likely": likely,
        "unsure": unsure,
        "unlikely": [_entry(c) for c in cards if c.status == "INELIGIBLE"],
        "missing": missing,
    }
