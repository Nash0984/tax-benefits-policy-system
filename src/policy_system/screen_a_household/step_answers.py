"""Turn the answers given on the screening steps into the household the rules read.

A blank answer stays unknown. Citizenship is not asked, and the result page says what is assumed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact

STEPS: tuple[str, ...] = ("where", "who", "income", "costs")
MAX_PEOPLE = 8
RELATIONS: dict[str, str] = {
    "you": "You",
    "spouse": "Your husband or wife",
    "child": "Your child",
    "parent": "Your parent",
    "other": "Someone else",
}
HEATING: dict[str, str] = {
    "yes": "Yes",
    "no": "No",
    "assistance_only": "Only through energy assistance",
}
PERSON_FIELDS = ("age", "relation", "food", "disabled", "pregnant", "pay", "other_income")
# Commas are accepted only between groups of three digits, so "1,50" is not read as 150.
_GROUPED = re.compile(r"\d{1,3}(,\d{3})+(\.\d*)?")
_MAX_DOLLARS = Decimal(10_000_000)


class AnswerError(ValueError):
    """An answer that cannot be used, with the words shown beside its field."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(frozen=True)
class ScreeningAnswers:
    """The form text as sent. It is read into values only when a step or the household needs it."""

    values: Mapping[str, str]

    def get(self, name: str) -> str:
        return self.values.get(name, "").strip()

    @property
    def people(self) -> int:
        text = self.get("people")
        return int(text) if text in {str(n) for n in range(1, MAX_PEOPLE + 1)} else 1


def field_names() -> list[str]:
    """Every form field the steps use."""
    people = [f"p{n}_{part}" for n in range(1, MAX_PEOPLE + 1) for part in PERSON_FIELDS]
    return ["jurisdiction", "as_of", "people", *people, "rent", "heating"]


def parse_answers(form: Mapping[str, str]) -> ScreeningAnswers:
    """Keep the known fields. Unknown fields are dropped, so they are never echoed back."""
    return ScreeningAnswers({name: str(form[name]) for name in field_names() if name in form})


def _cents(answers: ScreeningAnswers, name: str) -> int | None:
    text = answers.get(name).removeprefix("$")
    if not text:
        return None
    if "," in text:
        if not _GROUPED.fullmatch(text):
            raise AnswerError(name, "Check the comma. Enter an amount such as 1200 or 1,200.")
        text = text.replace(",", "")
    try:
        dollars = Decimal(text)
    except InvalidOperation as exc:
        raise AnswerError(name, "Enter an amount in dollars, such as 1200.") from exc
    if not dollars.is_finite() or not 0 <= dollars <= _MAX_DOLLARS:
        raise AnswerError(name, "Enter an amount from 0 to 10,000,000 dollars.")
    return int((dollars * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _age(answers: ScreeningAnswers, number: int) -> int:
    name = f"p{number}_age"
    text = answers.get(name)
    if not (text.isascii() and text.isdigit() and len(text) <= 3 and int(text) <= 125):
        raise AnswerError(name, "Enter an age in whole years, from 0 to 125.")
    return int(text)


def errors_for_step(answers: ScreeningAnswers, step: str) -> list[AnswerError]:
    errors: list[AnswerError] = []

    def check(reader: object, *args: object) -> None:
        try:
            reader(*args)  # type: ignore[operator]
        except AnswerError as error:
            errors.append(error)

    if step == "where":
        try:
            date.fromisoformat(answers.get("as_of"))
        except ValueError:
            errors.append(AnswerError("as_of", "Enter a date, such as 2026-12-30."))
    elif step == "who":
        if answers.get("people") != str(answers.people):
            errors.append(AnswerError("people", f"Choose from 1 to {MAX_PEOPLE} people."))
        spouses = parents = 0
        for number in range(1, answers.people + 1):
            check(_age, answers, number)
            if number == 1:
                continue
            name = f"p{number}_relation"
            relation = answers.get(name)
            spouses += relation == "spouse"
            parents += relation == "parent"
            if relation not in ("spouse", "child", "parent", "other"):
                errors.append(AnswerError(name, "Choose who this person is to you."))
            elif relation == "spouse" and spouses > 1:
                errors.append(AnswerError(name, "Only one person can be your husband or wife."))
            elif relation == "parent" and parents > 2:
                errors.append(AnswerError(name, "Only two people can be your parents."))
    elif step == "income":
        for number in range(1, answers.people + 1):
            check(_cents, answers, f"p{number}_pay")
            check(_cents, answers, f"p{number}_other_income")
    elif step == "costs":
        check(_cents, answers, "rent")
    return errors


def household(answers: ScreeningAnswers) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    """The household for answers that passed every step's checks."""
    numbers = range(1, answers.people + 1)
    relation = {n: "you" if n == 1 else answers.get(f"p{n}_relation") or "other" for n in numbers}
    spouse = next((f"p{n}" for n in numbers if relation[n] == "spouse"), None)
    my_parents = [f"p{n}" for n in numbers if relation[n] == "parent"]
    # Someone under 22 living with a parent is counted with them, whatever they cook.
    with_parents = _age(answers, 1) < 22
    members = []
    for n in numbers:
        child = relation[n] == "child"
        members.append(
            PersonFact(
                person_id=f"p{n}",
                age=_age(answers, n),
                is_primary_applicant=n == 1,
                spouse_id=spouse if n == 1 else "p1" if f"p{n}" == spouse else None,
                parent_ids=["p1", *([spouse] if spouse else [])]
                if child
                else my_parents
                if n == 1
                else [],
                claimed_as_dependent_by="p1" if child else None,
                is_elderly_or_disabled=bool(answers.get(f"p{n}_disabled")),
                is_permanently_totally_disabled=bool(answers.get(f"p{n}_disabled")),
                is_pregnant=bool(answers.get(f"p{n}_pregnant")),
                # A husband, wife or child under 22 is counted together. Anyone else is asked.
                purchases_and_prepares_together={"yes": True, "no": False}.get(
                    answers.get(f"p{n}_food")
                )
                if relation[n] == "other"
                or (child and _age(answers, n) >= 22)
                or (relation[n] == "parent" and not with_parents)
                else True,
                monthly_wages_cents=_cents(answers, f"p{n}_pay"),
                monthly_unearned_income_cents=_cents(answers, f"p{n}_other_income"),
            )
        )
    heating = answers.get("heating")
    case = DwellingAndCaseFacts(
        jurisdiction=answers.get("jurisdiction"),
        as_of_date=date.fromisoformat(answers.get("as_of")),
        monthly_rent_or_mortgage_cents=_cents(answers, "rent"),
        has_heating_cooling_or_liheap_gt_20=heating != "no" if heating in HEATING else None,
        heating_cooling_only_from_energy_assistance=heating == "assistance_only",
    )
    return members, case
