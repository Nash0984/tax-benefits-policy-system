"""Energy assistance alone gives the heating and cooling allowance only to elderly or disabled households.

P.L. 119-21 sec. 10103 inserted "with an elderly or disabled member" into Food and Nutrition Act
sec. 5(e)(6)(C)(iv)(I). From July 4, 2025, a LIHEAP or similar payment over $20 gives the heating
and cooling standard utility allowance (HCSUA) only to a household with an elderly or disabled
member; another household gets it only if it pays heating or cooling costs (USDA FNS, "SNAP
Implementation of the One Big Beautiful Bill Act of 2025 - Treatment of Energy Assistance
Payments"; PA DHS Operations Memorandum 25-10-01). The Navigator's one question joined the two
reasons, so every household that got LIHEAP was given the allowance.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.evaluator_models import DwellingAndCaseFacts
from policy_system.decide_eligibility.rules.evaluator_params import (
    ENERGY_ASSISTANCE_HCSUA_LIMIT_FROM,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_denial import prove_snap_denial_unsat_core
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.site_pages import TEMPLATES_DIR

REPO = SeedSqlMemoryRepository()
ON = date(2026, 12, 5)
RECORDED = datetime(2026, 12, 27, tzinfo=UTC)


def _household(age: int, wages: int) -> list[PersonFact]:
    return [
        PersonFact(
            person_id="a", age=age, is_primary_applicant=True, monthly_wages_cents=wages,
            monthly_unearned_income_cents=0, annual_investment_income_cents=0,
        ),
        PersonFact(
            person_id="c", age=6, parent_ids=["a"], claimed_as_dependent_by="a",
            monthly_wages_cents=0, monthly_unearned_income_cents=0,
            annual_investment_income_cents=0,
        ),
    ]


def _case(*, energy_assistance_only: bool) -> DwellingAndCaseFacts:
    return DwellingAndCaseFacts(
        jurisdiction="pa", as_of_date=ON, as_of_recorded=RECORDED,
        monthly_rent_or_mortgage_cents=90_000, has_heating_cooling_or_liheap_gt_20=True,
        heating_cooling_only_from_energy_assistance=energy_assistance_only,
    )


def _snap(members: list[PersonFact], case: DwellingAndCaseFacts):  # type: ignore[no-untyped-def]
    return next(r for r in MultiProgramEvaluator(REPO).evaluate_all(members, case).results if r.program == "SNAP")


def test_the_limit_starts_on_the_day_the_law_was_enacted() -> None:
    assert ENERGY_ASSISTANCE_HCSUA_LIMIT_FROM == date(2025, 7, 4)


@pytest.mark.parametrize(("elderly_or_disabled", "allowance"), [(False, 0), (True, 88_700)])
def test_energy_assistance_alone_counts_only_with_an_elderly_or_disabled_member(
    elderly_or_disabled: bool, allowance: int
) -> None:
    amount, _, error = resolve_snap_utility_allowance(
        REPO, "pa", ON, 2, _case(energy_assistance_only=True),
        has_elderly_or_disabled=elderly_or_disabled,
    )
    assert (amount, error) == (allowance, None)


def test_a_household_that_pays_heating_costs_keeps_the_allowance() -> None:
    amount, _, _ = resolve_snap_utility_allowance(REPO, "pa", ON, 2, _case(energy_assistance_only=False))
    assert amount == 88_700


def test_the_screener_and_its_proof_give_a_lower_benefit_without_the_allowance() -> None:
    family = _household(35, 150_000)
    pays = _snap(family, _case(energy_assistance_only=False))
    assistance_only = _snap(family, _case(energy_assistance_only=True))
    assert pays.status == assistance_only.status == "ELIGIBLE"
    assert assistance_only.monthly_amount_cents < pays.monthly_amount_cents
    elderly = _snap(_household(67, 150_000), _case(energy_assistance_only=True))
    assert elderly.monthly_amount_cents >= pays.monthly_amount_cents
    # The denial proof reads the same allowance: neither household is denied.
    assert prove_snap_denial_unsat_core(REPO, family, _case(energy_assistance_only=True)).violated_rule_ids == []


def test_the_screener_asks_which_reason_applies() -> None:
    service = PolicyService(REPO)
    app, _ = create_app_and_mcp(lambda: service)
    page = TestClient(app).get("/screener")
    assert page.status_code == 200
    assert 'value="energy_assistance_only"' in page.text
    assert "heating_cooling_only_from_energy_assistance" in page.text


@pytest.mark.parametrize("template", ["analysis.html", "staff_task_workspace.html"])
def test_the_other_forms_ask_which_reason_applies(template: str) -> None:
    text = (TEMPLATES_DIR / template).read_text(encoding="utf-8")
    assert 'value="energy_assistance_only"' in text
    assert "heating_cooling_only_from_energy_assistance" in text
    assert "or received more than $20 in LIHEAP" not in text
    assert "or receive more than $20 in LIHEAP" not in text
