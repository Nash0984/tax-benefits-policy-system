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
