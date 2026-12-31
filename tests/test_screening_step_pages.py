from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.policy_service import PolicyService

BASE = {
    "jurisdiction": "pa", "as_of": "2026-12-30", "people": "3",
    "p1_age": "34", "p1_relation": "you", "p1_pay": "2600",
    "p2_age": "33", "p2_relation": "spouse", "p3_age": "6", "p3_relation": "child",
    "rent": "1100", "heating": "yes",
}


@pytest.fixture(scope="module")
def service() -> PolicyService:
    return PolicyService(SeedSqlMemoryRepository())


@pytest.fixture(scope="module")
def client(service: PolicyService) -> TestClient:
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def post(client: TestClient, step: str, action: str = "next", **changes: str) -> str:
    response = client.post("/screener/steps", data=BASE | {"step": step, "action": action} | changes)
    assert response.status_code == 200
    return str(response.text)


def test_first_step_asks_where_only(client: TestClient) -> None:
    page = client.get("/screener/steps").text
    assert 'name="jurisdiction"' in page and 'name="p1_pay"' not in page
    assert "usa-step-indicator" in page and 'id="global-context-form"' not in page


def test_next_keeps_earlier_answers(client: TestClient) -> None:
    page = post(client, "who")
    assert 'name="p1_pay"' in page and 'type="hidden" name="p3_age" value="6"' in page


def test_back_keeps_later_answers(client: TestClient) -> None:
    assert 'type="hidden" name="rent" value="1100"' in post(client, "income", "back")


def test_enter_key_continues_rather_than_going_back(client: TestClient) -> None:
    page = post(client, "who")
    assert page.index('value="next"') < page.index('value="back"')


def test_add_and_remove_person(client: TestClient) -> None:
    assert 'name="p4_age"' in post(client, "who", "add_person")
    removed = post(client, "who", "remove_person")
    assert 'name="p2_age"' in removed and 'name="p3_age"' not in removed


def test_bad_value_returns_the_step_with_a_message(client: TestClient) -> None:
    page = post(client, "income", p1_pay="abc")
    assert "usa-error-message" in page and 'name="p1_pay"' in page and 'aria-invalid="true"' in page


@pytest.mark.parametrize(
    "changes",
    [{"people": "10000"}, {"jurisdiction": "zz"}, {"p1_age": "x"}],
)
def test_tampered_earlier_answer_returns_to_that_step(
    client: TestClient, changes: dict[str, str]
) -> None:
    assert "usa-error-message" in post(client, "costs", **changes)


@pytest.mark.parametrize("data", [{"step": "nope"}, {"step": "who", "action": "nope"}])
def test_unknown_step_or_action(client: TestClient, data: dict[str, str]) -> None:
    assert client.post("/screener/steps", data=BASE | data).status_code == 400


def test_answers_are_escaped_and_not_cached(client: TestClient) -> None:
    response = client.post(
        "/screener/steps", data=BASE | {"step": "income", "action": "next", "p1_pay": "<script>x"}
    )
    assert "<script>x" not in response.text
    assert "no-store" in response.headers["cache-control"]
