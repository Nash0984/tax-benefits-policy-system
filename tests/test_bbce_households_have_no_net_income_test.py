"""A categorically eligible SNAP household meets no net income limit.

Under broad-based categorical eligibility, a household within its jurisdiction's gross income
limit, with no disqualified member, is categorically eligible (7 CFR 273.2(j)(2)). It need not
meet the net income or resource limits (273.2(j)(2)(iii)(A) and (B)); a one- or two-person
household gets at least the minimum benefit ((iii)(C)); a household of three or more whose
benefit works out to $0 gets none (PA SNAP Handbook 512.1 and 512.31). The Navigator applied the
100% FPL net income limit to every household, so it denied families who should get SNAP.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.evaluator_params import resolve_scaled_fpl_monthly_cents
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_denial import prove_snap_denial_unsat_core
from policy_system.read_and_change_rules.chat_models import RuleMapRequest
from policy_system.stored_records.repository_models import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.policy_service import PolicyService

REPO = SeedSqlMemoryRepository()
ON = date(2026, 12, 5)
RECORDED = datetime(2026, 12, 25, tzinfo=UTC)


def _household(
    size: int, *, wages: int = 0, unearned: int = 0, age: int = 35
) -> list[PersonFact]:
    members = [
        PersonFact(
            person_id="a", age=age, is_primary_applicant=True, monthly_wages_cents=wages,
            monthly_unearned_income_cents=unearned, annual_investment_income_cents=0,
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


def _case(jurisdiction: str, **facts: object) -> DwellingAndCaseFacts:
    return DwellingAndCaseFacts(
        jurisdiction=jurisdiction, as_of_date=ON, as_of_recorded=RECORDED,
        monthly_rent_or_mortgage_cents=0, has_heating_cooling_or_liheap_gt_20=False, **facts,
    )


def _snap(members: list[PersonFact], case: DwellingAndCaseFacts):  # type: ignore[no-untyped-def]
    results = MultiProgramEvaluator(REPO).evaluate_all(members, case).results
    return next(r for r in results if r.program == "SNAP")


def test_a_pennsylvania_family_over_the_net_limit_gets_snap() -> None:
    # $3,300 a month in wages for three people: gross is under 200% FPL ($4,554), net income
    # ($2,423) is over 100% FPL ($2,277), and 30% of net leaves $81 of the $808 maximum.
    snap = _snap(_household(3, wages=330_000), _case("pa"))
    assert (snap.status, snap.monthly_amount_cents) == ("ELIGIBLE", 8_100)
    assert "categorical_eligibility" in {line.step for line in snap.worksheet}
    assert "7 CFR sec. 273.2(j)(2)" in snap.citations


def test_one_and_two_person_households_get_at_least_the_minimum_benefit() -> None:
    snap = _snap(_household(1, wages=250_000), _case("pa"))
    assert (snap.status, snap.monthly_amount_cents) == ("ELIGIBLE", 2_500)


def test_three_or_more_with_a_zero_benefit_get_none() -> None:
    snap = _snap(_household(3, wages=380_000), _case("pa"))
    assert snap.status == "INELIGIBLE"
    assert "categorically eligible" in snap.reason and "no minimum benefit" in snap.reason


def test_an_elderly_household_over_the_bbce_limit_meets_the_regular_resource_limit() -> None:
    # Over 200% FPL, an elderly household is not categorically eligible (PA Ops Memo 22-09-05):
    # it is judged under the regular rules, so its $5,000 in resources is over the limit.
    snap = _snap(
        _household(1, unearned=280_000, age=70), _case("pa", countable_resources_cents=500_000)
    )
    assert snap.status == "INELIGIBLE"
    assert "resource" in snap.reason.lower()


def _categorical_example(jurisdiction: str) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    """Three people with unearned income $100 over the point where net income passes 100% FPL."""
    fpl, _, _ = resolve_scaled_fpl_monthly_cents(REPO, jurisdiction, ON, 3, RECORDED)
    assert fpl is not None
    std = REPO.resolve_parameters(jurisdiction, ON, [("standard_deduction_cents", "hh_size:3")])
    unearned = fpl + std[("standard_deduction_cents", "hh_size:3")].value_int + 10_000
    return _household(3, unearned=unearned), _case(jurisdiction)


BBCE = sorted(
    j for j in REPO.jurisdictions
    if (rec := REPO.resolve_parameters(j, ON, [("bbce_active", "default")]).get(("bbce_active", "default")))
    and rec.value_int == 1
)
NO_BBCE = sorted(
    j for j in REPO.jurisdictions
    if (rec := REPO.resolve_parameters(j, ON, [("bbce_active", "default")]).get(("bbce_active", "default")))
    and rec.value_int == 0
)


@pytest.mark.parametrize("jurisdiction", BBCE)
def test_no_bbce_jurisdiction_denies_for_net_income(jurisdiction: str) -> None:
    members, case = _categorical_example(jurisdiction)
    snap = _snap(members, case)
    assert "net monthly income exceeds" not in snap.reason, (jurisdiction, snap.reason)
    if snap.status == "INELIGIBLE":
        # Over the gross limit in a 130% jurisdiction, or no benefit left: never the net test.
        assert "gross" in snap.reason or "no minimum benefit" in snap.reason, snap.reason


@pytest.mark.parametrize("jurisdiction", NO_BBCE)
def test_without_bbce_the_net_income_limit_still_applies(jurisdiction: str) -> None:
    members, case = _categorical_example(jurisdiction)
    snap = _snap(members, case)
    assert snap.status == "INELIGIBLE"
    assert "net monthly income exceeds" in snap.reason, (jurisdiction, snap.reason)


def test_the_bbce_lists_cover_every_jurisdiction_that_sets_it() -> None:
    assert {"pa", "ak", "hi", "gu", "vi", "oh"} <= set(BBCE)
    assert set(NO_BBCE) == {"id", "in", "ks", "mo", "ms", "sd", "tn", "ut", "wy"}


def test_the_denial_proof_finds_no_net_income_denial() -> None:
    eligible = prove_snap_denial_unsat_core(REPO, _household(3, wages=330_000), _case("pa"))
    assert eligible.solver_status == "SAT"
    no_benefit = prove_snap_denial_unsat_core(REPO, _household(3, wages=380_000), _case("pa"))
    assert no_benefit.solver_status == "UNSAT"
    assert no_benefit.violated_rule_ids == ["SNAP_POSITIVE_ALLOTMENT_GATE"]


def test_each_rule_map_step_shows_its_own_figure_quote_and_a_real_check() -> None:
    request = RuleMapRequest(
        program="SNAP", jurisdiction="pa", as_of_date=ON, compare_as_of_date=None,
        members=_household(3, wages=330_000), case=_case("pa"),
    )
    nodes = {n.node_id: n for n in PolicyService(REPO).build_rule_map(request).nodes}
    for node_id in ("snap.gross_limit", "snap.standard_deduction", "snap.max_allotment"):
        node = nodes[node_id]
        figures = [
            p for p in REPO.list_all_parameter_records()
            if p.source_quote == node.verbatim_quote and p.citation == node.citation
        ]
        assert figures, node_id
        assert node.quote_check_passed is True
        assert all(verify_parameter_against_quote(p)[0] for p in figures)
    max_node = nodes["snap.max_allotment"]
    assert "200%" not in (max_node.verbatim_quote or ""), "no other figure's quote on this step"
    for node_id in ("snap.hh_size", "snap.gross_income", "snap.net_income", "snap.final_allotment"):
        assert nodes[node_id].verbatim_quote is None and nodes[node_id].quote_check_passed is None


def test_another_program_shows_no_borrowed_quote() -> None:
    request = RuleMapRequest(
        program="EITC", jurisdiction="pa", as_of_date=ON, compare_as_of_date=None,
        members=_household(2, wages=150_000), case=_case("pa"),
    )
    nodes = PolicyService(REPO).build_rule_map(request).nodes
    assert nodes and all(n.verbatim_quote is None and n.quote_check_passed is None for n in nodes)
