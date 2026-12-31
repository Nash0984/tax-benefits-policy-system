"""The SNAP homeless shelter deduction follows the FNS cost-of-living memos.

7 CFR 273.10(e)(1)(i)(G) still prints $143, but FNS adjusts the deduction every October 1
(7 CFR 273.9(d)(6)(i)). Migration 018 stores $198.99 for FY2026 and $205.66 for FY2027.
"""

from __future__ import annotations

from datetime import date

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

FNS_FIGURES = {
    date(2025, 10, 1): (19_899, "fns.snap-cola-fy26memo.pdf"),
    date(2026, 10, 1): (20_566, "fna.snap-cola2027.pdf"),
}


def _current_rows() -> list[tuple[date, int, str, str]]:
    repo = SeedSqlMemoryRepository()
    return sorted(
        (eff_from, rec.value_int, rec.source_url, rec.source_quote)
        for rec, eff_from, _eff_to, _start, end in repo.parameters
        if rec.param_key == "snap_homeless_shelter_cap_cents" and end is None
    )


def test_current_rows_hold_the_fns_figures_with_their_memos() -> None:
    rows = _current_rows()
    assert [row[0] for row in rows] == sorted(FNS_FIGURES)
    for eff_from, value, url, quote in rows:
        cents, memo = FNS_FIGURES[eff_from]
        assert value == cents
        assert url.endswith(memo)
        assert quote == f"48 States and D.C. ${cents // 100}.{cents % 100:02d}"


def test_fy2027_homeless_household_deducts_up_to_205_66() -> None:
    members = [
        PersonFact(person_id="p1", age=34, is_primary_applicant=True,
                   purchases_and_prepares_together=True, monthly_wages_cents=250_000,
                   monthly_unearned_income_cents=0, monthly_dependent_care_cents=30_000,
                   monthly_child_support_paid_cents=20_000),
        PersonFact(person_id="c1", age=6, parent_ids=["p1"],
                   purchases_and_prepares_together=True, monthly_wages_cents=0,
                   monthly_unearned_income_cents=0),
        PersonFact(person_id="c2", age=4, parent_ids=["p1"],
                   purchases_and_prepares_together=True, monthly_wages_cents=0,
                   monthly_unearned_income_cents=0),
    ]
    case = DwellingAndCaseFacts(
        jurisdiction="pa", as_of_date=date(2026, 11, 27),
        monthly_rent_or_mortgage_cents=25_000, has_heating_cooling_or_liheap_gt_20=False,
        is_homeless_with_shelter_costs=True,
    )
    snap = next(
        r for r in MultiProgramEvaluator(SeedSqlMemoryRepository()).evaluate_all(members, case).results
        if r.program == "SNAP"
    )
    # Adjusted income $1,283.00; shelter costs $250 are capped at $205.66, so net income is
    # $1,077.34. 30% is $323.20, rounded up to $324; the FY2027 3-person maximum is $808.
    assert snap.status == "ELIGIBLE"
    assert snap.monthly_amount_cents == 48_400
