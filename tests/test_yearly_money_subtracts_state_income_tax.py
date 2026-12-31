"""The yearly money total subtracts every jurisdiction's income tax, and its parts add up.

Outside Pennsylvania the total left out state income tax: a New York parent with one child and
$5,000 a month in wages was shown $2,381.50 a year too much. The page's table listed only some
parts, so its columns did not add up to the total.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_household_bundle import (
    evaluate_compiled_ir_bundle_at_wage,
)
from policy_system.decide_eligibility.rules.ir_household_compiler import compile_household_ir_bundle
from policy_system.decide_eligibility.verification.prover_cliffs import compute_joint_cliff_schedule
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


def _household(jurisdiction: str) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    members = [
        PersonFact(person_id="p", age=35, is_primary_applicant=True, purchases_and_prepares_together=True,
                   monthly_wages_cents=0, monthly_unearned_income_cents=0),
        PersonFact(person_id="c", age=6, parent_ids=["p"], claimed_as_dependent_by="p",
                   purchases_and_prepares_together=True, monthly_wages_cents=0, monthly_unearned_income_cents=0),
    ]
    case = DwellingAndCaseFacts(
        jurisdiction=jurisdiction, as_of_date=date(2026, 11, 29), monthly_rent_or_mortgage_cents=110_000,
        has_heating_cooling_or_liheap_gt_20=True, irc_7216_consent_signed=True,
    )
    return members, case


@pytest.mark.parametrize("jurisdiction", ["ny", "ca", "oh", "pa"])
def test_the_total_subtracts_the_jurisdictions_income_tax(jurisdiction: str) -> None:
    members, case = _household(jurisdiction)
    ev = evaluate_compiled_ir_bundle_at_wage(compile_household_ir_bundle(REPO, members, case), 500_000)
    expected = ev.pa_net_pit_cents if jurisdiction == "pa" else ev.annual_state_pit_cents
    assert ev.state_income_tax_cents == expected > 0


@pytest.mark.parametrize("jurisdiction", ["ny", "pa", "phl"])
def test_every_sample_adds_up_to_its_total(jurisdiction: str) -> None:
    members, case = _household(jurisdiction)
    schedule = compute_joint_cliff_schedule(REPO, members, case, max_monthly_wages_cents=400_000, coarse_step_cents=100_000)
    for s in schedule.samples:
        parts = (
            s.annual_wages_cents - s.federal_regular_tax_cents - s.state_income_tax_cents + s.annual_snap_cents
            + s.annual_tax_credits_cents + s.annual_pa_phl_relief_cents + s.annual_other_help_cents
        )
        assert parts == s.annual_net_resources_cents


def test_the_income_changes_page_uses_plain_words() -> None:
    client = TestClient(create_app_and_mcp(lambda: PolicyService(REPO))[0])
    page = client.get("/cliffs", params={"jurisdiction": "pa", "as_of": "2026-11-29"}).text
    for word in ("Conformance Preset", "1-Cent", "Net Resources", "Marginal Phase-Out", "Sweep Step"):
        assert word not in page
    assert "State income tax" in page and "Other help" in page
