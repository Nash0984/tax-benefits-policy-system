from __future__ import annotations

import pytest

from policy_system.screen_a_household.step_answers import errors_for_step, household, parse_answers

BASE = {
    "jurisdiction": "pa", "as_of": "2026-12-30", "people": "3",
    "p1_age": "34", "p1_relation": "you", "p1_pay": "2600",
    "p2_age": "33", "p2_relation": "spouse", "p3_age": "6", "p3_relation": "child",
    "rent": "1100", "heating": "yes",
}


def test_builds_the_family() -> None:
    members, case = household(parse_answers(BASE))
    assert [m.person_id for m in members] == ["p1", "p2", "p3"]
    assert (members[0].spouse_id, members[1].spouse_id) == ("p2", "p1")
    assert members[2].parent_ids == ["p1", "p2"] and members[2].claimed_as_dependent_by == "p1"
    assert members[0].monthly_wages_cents == 260000
    assert case.monthly_rent_or_mortgage_cents == 110000
    assert case.has_heating_cooling_or_liheap_gt_20 is True


def test_blank_answers_stay_unknown() -> None:
    members, case = household(parse_answers(BASE | {"p1_pay": "", "rent": "", "heating": ""}))
    assert members[0].monthly_wages_cents is None
    assert case.monthly_rent_or_mortgage_cents is None
    assert case.has_heating_cooling_or_liheap_gt_20 is None
    assert case.federal_tax_refund_cents is None and case.irc_7216_consent_signed is False


@pytest.mark.parametrize(
    "field,value,step",
    [
        ("p1_pay", "-1", "income"),
        ("p1_pay", "abc", "income"),
        ("p1_pay", "nan", "income"),
        ("p1_pay", "1e30", "income"),
        ("p1_age", "", "who"),
        ("p1_age", "200", "who"),
        ("people", "10000", "who"),
        ("as_of", "soon", "where"),
    ],
)
def test_bad_answers_are_named(field: str, value: str, step: str) -> None:
    assert field in [e.field for e in errors_for_step(parse_answers(BASE | {field: value}), step)]


def test_good_answers_have_no_errors() -> None:
    answers = parse_answers(BASE)
    assert [errors_for_step(answers, step) for step in ("where", "who", "income", "costs")] == [[]] * 4


def test_cents_round_half_up() -> None:
    case = household(parse_answers(BASE | {"rent": "0.005"}))[1]
    assert case.monthly_rent_or_mortgage_cents == 1


@pytest.mark.parametrize("relation", ["", "boss"])
def test_an_added_person_needs_a_chosen_relation(relation: str) -> None:
    answers = parse_answers(BASE | {"p3_relation": relation})
    assert "p3_relation" in [e.field for e in errors_for_step(answers, "who")]


def test_a_second_spouse_is_refused() -> None:
    answers = parse_answers(BASE | {"p3_relation": "spouse"})
    assert "p3_relation" in [e.field for e in errors_for_step(answers, "who")]


@pytest.mark.parametrize("answer,expected", [("yes", True), ("no", False), ("", None)])
def test_food_sharing_is_asked_not_assumed(answer: str, expected: bool | None) -> None:
    members, _ = household(parse_answers(BASE | {"p3_relation": "other", "p3_food": answer}))
    assert members[2].purchases_and_prepares_together is expected
    assert members[1].purchases_and_prepares_together is True


@pytest.mark.parametrize("text", ["1,50", "12,00.5", ",5", "1,0000"])
def test_a_misplaced_comma_is_not_read_as_a_bigger_amount(text: str) -> None:
    answers = parse_answers(BASE | {"p1_pay": text})
    assert "p1_pay" in [e.field for e in errors_for_step(answers, "income")]


def test_grouped_thousands_are_read() -> None:
    members, _ = household(parse_answers(BASE | {"p1_pay": "$12,000.50"}))
    assert members[0].monthly_wages_cents == 1_200_050


@pytest.mark.parametrize("age,food,expected", [("24", "no", False), ("24", "", None),
                                               ("22", "yes", True), ("21", "no", True)])
def test_a_child_of_22_or_older_is_asked_about_food(age: str, food: str, expected: bool | None) -> None:
    members, _ = household(parse_answers(BASE | {"p3_age": age, "p3_food": food}))
    assert members[2].purchases_and_prepares_together is expected


def test_a_third_parent_is_refused() -> None:
    answers = parse_answers(BASE | {"people": "4", "p2_relation": "parent", "p3_relation": "parent",
                                    "p4_relation": "parent", "p4_age": "60"})
    assert "p4_relation" in [e.field for e in errors_for_step(answers, "who")]


@pytest.mark.parametrize("age,food,expected", [("20", "no", True), ("30", "no", False),
                                               ("30", "", None)])
def test_a_parent_shares_food_by_rule_only_when_you_are_under_22(
    age: str, food: str, expected: bool | None
) -> None:
    members, _ = household(parse_answers(
        BASE | {"p1_age": age, "p2_relation": "parent", "p2_age": "55", "p2_food": food}))
    assert members[0].parent_ids == ["p2"]
    assert members[1].purchases_and_prepares_together is expected
