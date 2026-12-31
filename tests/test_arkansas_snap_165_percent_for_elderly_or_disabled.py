"""Arkansas's 165% SNAP gross income limit is for households with an elderly or disabled member.

The Arkansas Department of Human Services' SNAP Certification Manual, Appendix AA (appendices
dated October 1, 2026), sets the broad-based categorical eligibility income limits at 130% FPL
for regular households and 165% FPL for aged or disabled households, with a $5,500 resource
limit. The USDA BBCE chart (page updated November 18, 2026) has one Arkansas row for each, and
rules jawn records the same split. The Navigator stored 165% for every household, so it gave
SNAP to Arkansas families between 130% and 165% FPL with no elderly or disabled member.

Texas and Nebraska tie their 165% to an asset limit for every household; that stays as it was.
The rule map's calculation and the denial proof use the same limit as the screener.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.evaluator_params import (
    resolve_scaled_fpl_monthly_cents,
    resolve_snap_bbce_raised_gross_limit,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_programs_core_benefits import build_snap_rule_ir
from policy_system.decide_eligibility.verification.prover_denial import prove_snap_denial_unsat_core
from policy_system.read_and_change_rules.chapter_text_from_figures import chapter_text_updates
from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
ON = date(2026, 12, 5)
RECORDED = datetime(2026, 12, 27, tzinfo=UTC)
ARKANSAS_CHAPTER = "60000000-0000-4000-8000-000000000105"


def _fpl(jurisdiction: str, size: int) -> int:
    fpl, _, _ = resolve_scaled_fpl_monthly_cents(REPO, jurisdiction, ON, size, RECORDED)
    assert fpl is not None
    return fpl


def _household(size: int, wages: int, *, elderly: bool) -> list[PersonFact]:
    members = [
        PersonFact(
            person_id="a", age=68 if elderly else 35, is_primary_applicant=True,
            monthly_wages_cents=wages, monthly_unearned_income_cents=0,
            annual_investment_income_cents=0,
        )
    ]
    members += [
        PersonFact(
            person_id=f"c{i}", age=6, parent_ids=["a"], claimed_as_dependent_by="a",
            monthly_wages_cents=0, monthly_unearned_income_cents=0,
            annual_investment_income_cents=0,
        )
        for i in range(size - 1)
    ]
    return members


def _case(jurisdiction: str, resources: int | None) -> DwellingAndCaseFacts:
    return DwellingAndCaseFacts(
        jurisdiction=jurisdiction, as_of_date=ON, as_of_recorded=RECORDED,
        monthly_rent_or_mortgage_cents=0, has_heating_cooling_or_liheap_gt_20=False,
        countable_resources_cents=resources,
    )


def _snap(members: list[PersonFact], case: DwellingAndCaseFacts):  # type: ignore[no-untyped-def]
    results = MultiProgramEvaluator(REPO).evaluate_all(members, case).results
    return next(r for r in results if r.program == "SNAP")


def test_the_165_percent_figure_is_for_elderly_or_disabled_households_in_the_agencys_words() -> None:
    rows = REPO.resolve_parameters(
        "ar", ON,
        [
            ("snap_bbce_conditional_gross_limit_bps", "default"),
            ("snap_bbce_conditional_gross_limit_bps", "elderly_or_disabled"),
        ],
        RECORDED,
    )
    assert ("snap_bbce_conditional_gross_limit_bps", "default") not in rows
    raised = rows[("snap_bbce_conditional_gross_limit_bps", "elderly_or_disabled")]
    assert raised.value_int == 16500
    assert raised.source_url.startswith("https://humanservices.arkansas.gov/")
    assert "165% FPL for aged/disabled households" in raised.source_quote
    assert verify_parameter_against_quote(raised)[0]


@pytest.mark.parametrize(
    ("jurisdiction", "elderly", "raised"),
    [
        ("ar", False, None),
        ("ar", True, (16500, 550_000)),
        ("tx", False, (16500, 500_000)),
        ("tx", True, (16500, 500_000)),
        ("ne", False, (16500, 2_500_000)),
        ("pa", False, None),
    ],
)
def test_which_households_get_a_raised_limit(
    jurisdiction: str, elderly: bool, raised: tuple[int, int] | None
) -> None:
    found = resolve_snap_bbce_raised_gross_limit(
        REPO, jurisdiction, ON, has_elderly_or_disabled=elderly, has_ipv_or_sanction=False,
        as_of_recorded=RECORDED,
    )
    assert (None if found is None else (found[0].value_int, found[1].value_int)) == raised
    assert resolve_snap_bbce_raised_gross_limit(
        REPO, jurisdiction, ON, has_elderly_or_disabled=elderly, has_ipv_or_sanction=True,
        as_of_recorded=RECORDED,
    ) is None


def _wages_at(jurisdiction: str, size: int, percent: int) -> int:
    return _fpl(jurisdiction, size) * percent // 100


def test_an_arkansas_family_over_130_percent_is_not_eligible_with_few_resources() -> None:
    wages = _wages_at("ar", 3, 145)
    snap = _snap(_household(3, wages, elderly=False), _case("ar", 100_000))
    assert snap.status == "INELIGIBLE"
    assert "gross income limit" in snap.reason
    # The same family's resources do not matter, so none are asked for.
    assert _snap(_household(3, wages, elderly=False), _case("ar", None)).status == "INELIGIBLE"


def test_an_elderly_arkansan_within_165_percent_is_categorically_eligible() -> None:
    # $1,900 a month for one person aged 68: over 130% FPL and over the 100% net limit,
    # within 165%. With $1,000 in resources the household is categorically eligible and gets
    # at least the minimum benefit.
    wages = _wages_at("ar", 1, 150)
    snap = _snap(_household(1, wages, elderly=True), _case("ar", 100_000))
    assert snap.status == "ELIGIBLE"
    assert "categorical_eligibility" in {line.step for line in snap.worksheet}
    assert any("Appendix AA" in cite for cite in snap.citations)
    # Over the $5,500 BBCE limit, the regular rules apply, and net income is over 100% FPL.
    assert _snap(_household(1, wages, elderly=True), _case("ar", 600_000)).status == "INELIGIBLE"
    # With resources unknown, the result depends on them.
    unknown = _snap(_household(1, wages, elderly=True), _case("ar", None))
    assert (unknown.status, unknown.missing_fields) == ("MISSING_FACTS", ["countable_resources_cents"])


@pytest.mark.parametrize(
    ("jurisdiction", "size", "elderly"),
    [("ar", 3, False), ("ar", 1, True), ("ar", 2, True), ("tx", 3, False), ("ne", 2, False)],
)
@pytest.mark.parametrize("percent", [120, 140, 160, 170])
@pytest.mark.parametrize("resources", [100_000, 520_000, 700_000, 3_000_000])
def test_the_rule_map_calculation_matches_the_screener(
    jurisdiction: str, size: int, elderly: bool, percent: int, resources: int
) -> None:
    wages = _wages_at(jurisdiction, size, percent)
    spec, values = build_snap_rule_ir(
        REPO, jurisdiction, ON, size, has_elderly_or_disabled=elderly, as_of_recorded=RECORDED
    )
    ir = evaluate_concrete(
        spec, values,
        {
            "wages_cents": wages, "unearned_cents": 0, "rent_cents": 0, "sua_cents": 0,
            "medical_cents": 0, "dependent_care_cents": 0, "child_support_cents": 0,
            "countable_resources_cents": resources, "internet_fee_stripped_cents": 0,
        },
    )
    snap = _snap(_household(size, wages, elderly=elderly), _case(jurisdiction, resources))
    assert ir.eligible == (snap.status == "ELIGIBLE")
    assert ir.monthly_benefit_cents == snap.monthly_amount_cents


def test_the_denial_proof_uses_the_same_limit() -> None:
    family = _household(3, _wages_at("ar", 3, 145), elderly=False)
    proof = prove_snap_denial_unsat_core(REPO, family, _case("ar", 100_000))
    assert "SNAP_GROSS_INCOME_LIMIT" in proof.violated_rule_ids
    texas = _household(3, _wages_at("tx", 3, 145), elderly=False)
    assert "SNAP_GROSS_INCOME_LIMIT" not in (
        prove_snap_denial_unsat_core(REPO, texas, _case("tx", 100_000)).violated_rule_ids
    )
    unknown = prove_snap_denial_unsat_core(REPO, texas, _case("tx", None))
    assert unknown.solver_status == "SKIPPED_MISSING_FACTS"


def test_the_arkansas_chapter_names_both_limits_and_who_gets_each() -> None:
    rows = [row for row in REPO.list_all_parameter_records() if row.chapter_id == ARKANSAS_CHAPTER]
    text = chapter_text_updates(rows)[ARKANSAS_CHAPTER]
    assert "is 130%, or 165% for a household with an elderly or disabled member" in text["public_summary"]
    assert "$5,500" in text["public_summary"]
    assert "165%" in text["practitioner_guide"]
    chapter = next(c for c in REPO.list_chapters(ON, "ar") if c.chapter_id == ARKANSAS_CHAPTER)
    assert chapter.public_summary == text["public_summary"]
