"""A figure with no value on the date asked for skips that program instead of failing the page.

The SSI general income exclusion ($20) has figures from October 1, 2025. On December 24 and 25,
2026 the chat page failed for earlier dates, because the SSI rule read that figure directly and
raised a bare KeyError, which the page did not handle. The session check already skips a program
whose figures are missing on a date (it catches ValueError); these tests hold that path for a
figure read directly too.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.repository import MissingParameterError, ResolvedParameters
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.ir_programs_core_benefits import build_ssi_rule_ir

REPO = SeedSqlMemoryRepository()
SSI_GENERAL_EXCLUSION = ("ssi_general_income_exclusion_cents", "default")
BEFORE_THE_EXCLUSION_FIGURE = date(2025, 6, 15)


def test_a_missing_figure_names_the_figure_and_the_date() -> None:
    found = REPO.resolve_parameters("phl", BEFORE_THE_EXCLUSION_FIGURE, [SSI_GENERAL_EXCLUSION])
    assert isinstance(found, ResolvedParameters)
    assert SSI_GENERAL_EXCLUSION not in found
    with pytest.raises(MissingParameterError) as raised:
        found[SSI_GENERAL_EXCLUSION]
    assert "ssi_general_income_exclusion_cents (default)" in str(raised.value)
    assert "phl" in str(raised.value)
    assert "2025-06-15" in str(raised.value)


def test_a_missing_figure_is_both_a_value_error_and_a_key_error() -> None:
    # ValueError: the callers that skip a program with missing figures catch it.
    # KeyError: code that looks a figure up and catches KeyError keeps working.
    assert issubclass(MissingParameterError, ValueError)
    assert issubclass(MissingParameterError, KeyError)
    found = ResolvedParameters(jurisdiction="us", as_of=date(2026, 12, 25))
    assert found.get(SSI_GENERAL_EXCLUSION) is None


def test_the_ssi_rule_raises_a_missing_figure_error_before_the_exclusion_figure() -> None:
    with pytest.raises(MissingParameterError):
        build_ssi_rule_ir(REPO, "phl", BEFORE_THE_EXCLUSION_FIGURE, is_couple=False)
    spec, _ = build_ssi_rule_ir(REPO, "phl", date(2026, 12, 25), is_couple=False)
    assert spec is not None


@pytest.mark.parametrize(
    ("jurisdiction", "as_of", "question"),
    [
        ("phl", "2025-06-15", "Explain Federal Child Tax Credit"),
        ("mo", "2025-06-15", "Explain SNAP Time-Limited (ABAWD) 80-Hour Monthly Work"),
        ("nd", "2024-06-15", "Explain Federal Medicare Savings Programs"),
        ("phl", "2026-12-25", "Explain Federal Child Tax Credit"),
    ],
)
def test_the_chat_page_answers_for_dates_before_a_figure_starts(
    jurisdiction: str, as_of: str, question: str
) -> None:
    app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
    client = TestClient(app)
    response = client.get(
        f"/chat?jurisdiction={jurisdiction}&as_of={as_of}&audience=caseworker&q={quote(question)}"
    )
    assert response.status_code == 200
    assert 'id="ctx-as-of"' in response.text
