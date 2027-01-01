from __future__ import annotations

import html
import re

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.api_models import EvaluationRequest, ProgramViewCard
from policy_system.connect_software.http_api import create_app_and_mcp
from policy_system.screen_a_household.step_answers import household, parse_answers
from policy_system.screen_a_household.step_result import _amount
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


COMPLETE = {
    "p1_other_income": "0", "p2_pay": "0", "p2_other_income": "0",
    "p3_pay": "0", "p3_other_income": "0",
}
HEADINGS = ["You may get", "We still need", "Why", "Next"]


def result(client: TestClient, **changes: str) -> str:
    return post(client, "costs", **(COMPLETE | changes))


def test_result_matches_the_rules_engine(client: TestClient, service: PolicyService) -> None:
    members, case = household(parse_answers(BASE | COMPLETE))
    expected = service.evaluate_household_ephemeral(
        EvaluationRequest(audience="public", members=members, case=case)
    )
    page = result(client)
    programs = [card.program for card in expected.program_cards if card.program != "Cross Program"]
    assert all(html.escape(program) in page for program in programs)


def test_result_order_and_engine_name(client: TestClient) -> None:
    page = result(client)
    spots = [page.index(f">{heading}<") for heading in HEADINGS]
    assert spots == sorted(spots) and "Navigator rules (Python)" in page


def test_unknown_pay_is_listed_as_needed_without_a_zero_total(client: TestClient) -> None:
    page = result(client, p1_pay="", p1_other_income="", p2_pay="", p3_pay="")
    needed = page[page.index(f">{HEADINGS[1]}<") : page.index(">Why<")]
    assert "Pay from work each month, for you" in needed
    assert "We cannot estimate an amount yet." in page and "$0.00/mo plus" not in page


@pytest.mark.parametrize("changes", [{}, {"p1_pay": ""}, {"p1_pay": "900000"}])
def test_no_internal_names(client: TestClient, changes: dict[str, str]) -> None:
    page = result(client, **changes)
    assert not re.search(r"\b[a-z]+_[a-z]+_cents\b|QF_LIA|None !=|\b[A-Z]+_[A-Z_]+\b", page)


def test_nothing_is_recorded(
    client: TestClient, service: PolicyService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "policy_system.web_app.policy_service.audit_logging_enabled_from_env", lambda: True
    )
    monkeypatch.setattr(service._repo, "record_audit_event", pytest.fail)
    assert "What you may get" in result(client)


def test_high_income_still_offers_next_actions(client: TestClient) -> None:
    page = result(client, p1_pay="900000", p2_relation="other", p3_relation="other")
    assert ">Next<" in page and 'href="/documents' in page


def test_answers_can_be_changed_from_the_result(client: TestClient) -> None:
    page = result(client)
    assert 'name="p1_pay" value="2600"' in page and 'name="action" value="back"' in page


def test_benefits_help_opens_the_step_pages(client: TestClient) -> None:
    page = client.get("/journeys/benefits-help").text
    assert 'href="/screener/steps' in page and 'href="/screener"' not in page


def test_detailed_screener_offers_the_step_pages(client: TestClient) -> None:
    assert 'href="/screener/steps"' in client.get("/screener").text


def test_step_pages_sit_under_benefits_help(client: TestClient) -> None:
    page = client.get("/screener/steps").text
    assert 'href="/journeys/benefits-help"' in page[page.index('aria-label="Breadcrumb"') :]


def test_result_has_one_main_and_one_current_link(client: TestClient) -> None:
    page = result(client)
    assert page.count('<main id="main-content"') == 1 and page.count('aria-current="page"') == 1


def test_missing_housing_answers_are_named_in_plain_words(client: TestClient) -> None:
    page = result(client, rent="", heating="")
    needed = page[page.index(f">{HEADINGS[1]}<") : page.index(">Why<")]
    assert "Whether you pay for heating or cooling" in needed
    assert "Rent or mortgage each month" in needed
    assert "Another detail" not in needed and "Cross Program" not in page


def test_result_leads_with_large_totals(client: TestClient, service: PolicyService) -> None:
    members, case = household(parse_answers(BASE | COMPLETE))
    expected = service.evaluate_household_ephemeral(
        EvaluationRequest(audience="public", members=members, case=case)
    )
    monthly = f"${expected.combined_monthly_support_cents / 100:,.2f}"
    yearly = f"${expected.combined_annual_tax_credits_cents / 100:,.2f}"
    page = result(client)
    top = page[page.index("<h1>") : page.index(f">{HEADINGS[0]}<")]
    assert 'class="screening-total"' in top and monthly in top and yearly in top
    assert "Estimated recurring monthly support" not in page


def test_each_likely_program_is_a_card_with_a_period(client: TestClient) -> None:
    page = result(client)
    cards = page[page.index(f">{HEADINGS[0]}<") : page.index(f">{HEADINGS[1]}<")]
    assert 'class="screening-card"' in cards
    assert "a month" in cards and "a year" in cards


def test_totals_with_open_questions_say_so_far(client: TestClient) -> None:
    assert "So far." in result(client, heating="")


def test_screening_pages_load_their_layout_styles(client: TestClient) -> None:
    for page in (client.get("/screener/steps").text, result(client)):
        assert 'href="/static/screening.css"' in page and 'class="screening' in page
    assert client.get("/static/screening.css").status_code == 200


def card_text(page: str, program: str) -> str:
    start = page.index(f"<h3>{program}</h3>")
    return page[start : page.index("</li>", start)]


def test_relation_is_not_preselected(client: TestClient) -> None:
    page = post(client, "who", "add_person")
    select = page[page.index('id="p4_relation"') :]
    assert select.index('<option value="">') < select.index('value="spouse"')
    assert 'value="spouse" selected' not in select[: select.index("</select>")]


def test_yearly_money_is_shown_by_the_year(client: TestClient) -> None:
    page = result(client)
    assert "$4,417.00 a year" in card_text(page, "EITC")
    assert "a month" not in card_text(page, "EITC")
    assert "$120.00 a year" in card_text(page, "Summer EBT")
    assert "a month" in card_text(page, "SNAP")


def test_children_covered_by_medicaid_are_not_listed_as_likely_not(client: TestClient) -> None:
    page = result(client, p1_pay="4200", p3_age="0")
    likely = page[page.index(f">{HEADINGS[0]}<") : page.index(f">{HEADINGS[1]}<")]
    assert "Medicaid for the children" in likely


def test_a_date_without_rules_says_it_cannot_estimate(client: TestClient) -> None:
    page = result(client, as_of="1990-01-01")
    assert "We cannot estimate an amount yet." in page
    assert "screening-total" not in page and "Nothing matched" not in page


def test_a_likely_not_program_says_why(client: TestClient) -> None:
    page = result(client, p1_pay="900000", p2_relation="other", p3_relation="other",
                  p2_food="yes", p3_food="yes")
    why = page[page.index(">Why<") :]
    lifeline = why[why.index("<summary>Lifeline") : why.index("</details>", why.index("<summary>Lifeline"))]
    assert "Your answers do not meet this program" in lifeline or "income" in lifeline.lower()


def test_result_states_the_citizenship_assumption(client: TestClient) -> None:
    assert "assumes everyone is a U.S. citizen" in result(client)


@pytest.mark.parametrize(
    "program", ["State Child Tax Credit", "LIHEAP", "Pennsylvania Property Tax Rent Rebate Program",
                "Philadelphia Homestead Exemption", "A program not yet listed"]
)
def test_money_paid_by_the_year_is_shown_by_the_year(program: str) -> None:
    monthly = "$0.00" if program == "A program not yet listed" else "$37.50"
    card = ProgramViewCard(program=program, status="ELIGIBLE", badge_text="ELIGIBLE",
                           monthly_display=monthly, annual_display="$450.00", explanation="Met.")
    assert _amount(card) == "$450.00 a year"


def test_the_monthly_total_is_called_an_average(client: TestClient) -> None:
    assert "a month on average, outside tax credits" in result(client)


def words_shown(page: str) -> int:
    """Words a person sees in the page body before opening anything."""
    body = page[page.index("<main") : page.index("</main>")]
    body = re.sub(r"<details.*?</details>|<select.*?</select>", " ", body, flags=re.S)
    return len(re.sub(r"<[^>]+>", " ", body).split())


def test_the_result_is_short(client: TestClient) -> None:
    page = result(client)
    assert words_shown(page) <= 130
    assert page.count("<footer") == 1 and "For public calculators" not in page


@pytest.mark.parametrize("step", ["who", "income", "costs"])
def test_a_step_is_short(client: TestClient, step: str) -> None:
    previous = {"who": "where", "income": "who", "costs": "income"}[step]
    page = post(client, previous, people="1")
    assert words_shown(page) <= 45


def likely_part(page: str) -> str:
    return page[page.index(f">{HEADINGS[0]}<") : page.index(f">{HEADINGS[1]}<")]


def test_unknown_food_sharing_withholds_liheap_and_tanf(service: PolicyService) -> None:
    members, case = household(parse_answers(BASE | COMPLETE | {"p3_age": "24", "p3_food": ""}))
    response = service.evaluate_household_ephemeral(
        EvaluationRequest(audience="public", members=members, case=case)
    )
    status = {card.program: card.status for card in response.program_cards}
    assert status["LIHEAP"] == "MISSING_FACTS" and status["TANF"] == "MISSING_FACTS"


def test_one_child_on_medicaid_and_one_on_chip_are_both_shown(client: TestClient) -> None:
    page = result(client, p1_pay="4200", p3_age="0", people="4", p4_age="10", p4_relation="child",
                  p4_pay="0", p4_other_income="0")
    likely = likely_part(page)
    assert "Medicaid for the children" in likely and "<h3>CHIP</h3>" in likely


def test_the_adult_medicaid_card_is_named_for_adults(client: TestClient) -> None:
    page = result(client, p1_pay="4200", p3_age="0")
    assert "<summary>Medicaid for adults (likely not)</summary>" in page


def test_the_card_list_keeps_its_list_role(client: TestClient) -> None:
    assert '<ul class="screening-cards" role="list">' in result(client)


def test_an_applicant_can_name_a_parent(service: PolicyService) -> None:
    members, case = household(parse_answers(
        BASE | COMPLETE | {"p1_age": "20", "p2_relation": "parent", "p2_age": "48", "p2_food": "no",
                           "people": "2"}))
    assert members[0].parent_ids == ["p2"]
    assert members[1].parent_ids == [] and members[1].spouse_id is None
