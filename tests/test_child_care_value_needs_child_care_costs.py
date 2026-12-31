"""Child care help counts in a total only when the family gives its child care cost.

The Pennsylvania sample family (two children, no child care cost given) was shown $2,149.44 a
month of child care help, the provider rate for two children, and the amount was added to its
monthly total.
"""

from __future__ import annotations

from policy_system.connect_software.api_models import EvaluationRequest
from policy_system.connect_software.http_api import PolicyService
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.web_ui_helpers import (
    _load_vectors_safe,
    _roster_and_case_for_preset,
)

SERVICE = PolicyService(SeedSqlMemoryRepository())
CCDF = "Child Care Assistance (CCDF)"


def _evaluate(preset: str, monthly_care_cents: int) -> dict:
    vector = next(v for v in _load_vectors_safe() if v.id == preset)
    members, case = _roster_and_case_for_preset(vector, vector.jurisdiction, vector.as_of_date)
    members = [
        m.model_copy(update={"monthly_dependent_care_cents": monthly_care_cents if i == 0 else 0})
        for i, m in enumerate(members)
    ]
    response = SERVICE.evaluate_household(
        EvaluationRequest(audience="caseworker", members=members, case=case)
    )
    return response.model_dump()


def _card(result: dict) -> dict:
    return next(c for c in result["program_cards"] if c["program"] == CCDF)


def test_no_child_care_cost_means_no_child_care_amount_in_the_total() -> None:
    without = _evaluate("snap_pa_bbce_working_family_3p_fy2027", 0)
    assert _card(without)["status"] == "MISSING_FACTS"
    assert "child care cost" in _card(without)["explanation"]
    # Before the fix the total also held the $2,149.44 provider rate for two children.
    assert without["combined_monthly_support_cents"] == 289_919 - 214_944


def test_the_subsidy_never_pays_more_than_the_family_spends_on_care() -> None:
    result = _evaluate("snap_pa_bbce_working_family_3p_fy2027", 60_000)
    card = _card(result)
    assert card["status"] == "ELIGIBLE"
    amount = int(card["monthly_display"].replace("$", "").replace(",", "").replace(".", ""))
    assert 0 < amount <= 60_000
