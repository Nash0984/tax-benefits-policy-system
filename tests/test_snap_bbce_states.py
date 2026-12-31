"""State SNAP gross limits from the USDA FNS broad-based categorical eligibility (BBCE) table.

Ported from GitHub main's test of the same name. Main stored Texas and Nebraska at 165% for
every household. The FNS table (page updated 2026-11-18) ties both states' 165% limit to an
asset test (Texas: $5,000; Nebraska: $25,000 in liquid assets), so this engine keeps the
federal 130% limit and raises it to 165% only when resources are at or under that cap.
"""
from __future__ import annotations

from datetime import date

import pytest

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.repository import ParameterRecord, verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
AS_OF = date(2026, 12, 5)


def _param(jurisdiction: str, key: str, dimension: str = "default") -> ParameterRecord:
    resolved = REPO.resolve_parameters(jurisdiction, AS_OF, [(key, dimension)])
    return resolved[(key, dimension)]


@pytest.mark.parametrize(
    ("state", "bps"),
    [("ak", 20000), ("co", 20000), ("ia", 16000), ("il", 16500), ("nj", 18500), ("vt", 18500)],
)
def test_state_limit_comes_from_its_own_fns_row(state: str, bps: int) -> None:
    limit = _param(state, "snap_gross_limit_bps")
    assert (limit.jurisdiction_code, limit.value_int) == (state, bps)
    assert verify_parameter_against_quote(limit)[0]


@pytest.mark.parametrize(("state", "asset_cap_cents"), [("tx", 500_000), ("ne", 2_500_000)])
def test_asset_tested_states_raise_the_limit_to_165_percent_only_under_their_cap(
    state: str, asset_cap_cents: int
) -> None:
    assert _param(state, "snap_bbce_conditional_gross_limit_bps").value_int == 16500
    assert _param(state, "bbce_asset_limit_cents").value_int == asset_cap_cents
    assert _param(state, "snap_gross_limit_bps").value_int == 13000


def _snap(state: str, resources_cents: int | None) -> tuple[str, list[str]]:
    members = [
        PersonFact(
            person_id="p1", age=34, is_primary_applicant=True,
            purchases_and_prepares_together=True, monthly_wages_cents=320_000,
            monthly_unearned_income_cents=0,
        ),
        *[
            PersonFact(
                person_id=f"p{index}", age=8, parent_ids=["p1"], claimed_as_dependent_by="p1",
                purchases_and_prepares_together=True, monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            )
            for index in (2, 3)
        ],
    ]
    case = DwellingAndCaseFacts(
        jurisdiction=state, as_of_date=date(2026, 11, 27),
        monthly_rent_or_mortgage_cents=110_000, has_heating_cooling_or_liheap_gt_20=True,
        countable_resources_cents=resources_cents,
    )
    result = next(
        item for item in MultiProgramEvaluator(REPO).evaluate_all(members, case).results
        if item.program == "SNAP"
    )
    return result.status, result.missing_fields


@pytest.mark.parametrize("state", ["tx", "ne"])
def test_income_between_130_and_165_percent_depends_on_resources(state: str) -> None:
    assert _snap(state, 100_000) == ("ELIGIBLE", [])
    assert _snap(state, None) == ("MISSING_FACTS", ["countable_resources_cents"])
