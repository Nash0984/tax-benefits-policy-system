# Household screening as steps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person screens a household in four short steps and reads one result page.

**Architecture:** Server-rendered pages at `/screener/steps`, one topic per step, with no script.
Answers travel as form fields and are never stored. The result comes from the current Python rules
through `PolicyService.evaluate_household_ephemeral`.

**Tech Stack:** FastAPI, Jinja2, pydantic, USWDS 3.

**Spec:** `docs/superpowers/specs/2026-12-31-task-first-rebuild-design.md` (order of work, step 2).

## Global Constraints

- One topic per step: where, who, income, costs. Each step has a way back.
- Answers travel with the form posts and are not stored. No audit write. Nothing goes in a URL.
- Result order: the answer, what is missing, why with sources, next actions.
- No internal field names on any page. The result names which rules engine answered.
- A blank answer stays unknown (`None`), never zero.
- USWDS 3 step indicator, form and summary components. No inline style or script. Changes in the real app.
- ASCII only. No Python module over 1000 lines. `ruff`, `mypy --strict` and `pytest` before each commit.

## Rulings on the spec

- SNAP does not move to rules jawn here. The locked release `1826d6a` has no Pennsylvania SNAP
  decision. Release `1e3686d` adds one, so re-pinning and the parity test get their own plan.
- Steps are fixed. The Python engine cannot list missing facts between steps the way the kernel can,
  so the result page lists what is missing instead.
- `/screener` stays. It holds renewal notices, application packets and agency submission, which
  these steps do not yet replace. It is removed when those actions have new homes.

## Review Focus

- A blank pay or rent field: the result says it is unknown and does not treat it as zero (Task 1).
- Text, a negative number or `nan` in a number field: the same step returns with a named error (Task 2).
- Back after answering later steps: earlier and later answers are still filled in (Task 2).
- A tampered hidden field or person count of 10000: rejected with 400 or an error, no crash (Task 2).
- A household where nothing matches: the page says so and still offers next actions (Task 3).

---

### Task 1: Answers to household

**Files:** Create `src/policy_system/screen_a_household/step_answers.py`, `tests/test_screening_step_answers.py`.

**Interfaces:**
- Consumes: `PersonFact` (`decide_eligibility.rules.household_units`), `DwellingAndCaseFacts`
  (`decide_eligibility.rules.evaluator_models`).
- Produces:

```python
STEPS: tuple[str, ...] = ("where", "who", "income", "costs")
MAX_PEOPLE = 8

class AnswerError(ValueError):  # .field: str, .message: str (plain words shown on the page)

def parse_answers(form: Mapping[str, str]) -> ScreeningAnswers
def errors_for_step(answers: ScreeningAnswers, step: str) -> list[AnswerError]
def household(answers: ScreeningAnswers) -> tuple[list[PersonFact], DwellingAndCaseFacts]
```

- Form names: `jurisdiction`, `as_of`, `people` (1 to 8), then per person `p1_age`, `p1_relation`
  (`you`, `spouse`, `child`, `other`), `p1_disabled`, `p1_pregnant`, `p1_pay`, `p1_other_income`
  (dollars per month), and `rent`, `heating` (`yes`, `no`, `assistance_only`, blank).
- People: ids `p1`..`p8`. Person 1 is the primary applicant. A spouse sets `spouse_id` both ways.
  A child gets `parent_ids` of person 1 and any spouse, and `claimed_as_dependent_by="p1"`.
- `irc_7216_consent_signed` stays `False`. No tax refund, property value or other unasked fact is set.

- [ ] **Step 1: Write the failing tests**

```python
BASE = {"jurisdiction": "pa", "as_of": "2026-12-30", "people": "3",
        "p1_age": "34", "p1_relation": "you", "p1_pay": "2600",
        "p2_age": "33", "p2_relation": "spouse", "p3_age": "6", "p3_relation": "child",
        "rent": "1100", "heating": "yes"}

def test_builds_the_family():
    members, case = household(parse_answers(BASE))
    assert [m.person_id for m in members] == ["p1", "p2", "p3"]
    assert (members[0].spouse_id, members[1].spouse_id) == ("p2", "p1")
    assert members[2].parent_ids == ["p1", "p2"] and members[2].claimed_as_dependent_by == "p1"
    assert members[0].monthly_wages_cents == 260000
    assert case.monthly_rent_or_mortgage_cents == 110000 and case.has_heating_cooling_or_liheap_gt_20 is True

def test_blank_answers_stay_unknown():
    members, case = household(parse_answers(BASE | {"p1_pay": "", "rent": "", "heating": ""}))
    assert members[0].monthly_wages_cents is None
    assert case.monthly_rent_or_mortgage_cents is None
    assert case.has_heating_cooling_or_liheap_gt_20 is None
    assert case.federal_tax_refund_cents is None and case.irc_7216_consent_signed is False

@pytest.mark.parametrize("field,value,step", [
    ("p1_pay", "-1", "income"), ("p1_pay", "abc", "income"), ("p1_pay", "nan", "income"),
    ("p1_age", "", "who"), ("p1_age", "200", "who"), ("people", "10000", "who"), ("as_of", "soon", "where"),
])
def test_bad_answers_are_named(field, value, step):
    assert field in [e.field for e in errors_for_step(parse_answers(BASE | {field: value}), step)]

def test_cents_round_half_up():
    assert household(parse_answers(BASE | {"rent": "0.005"}))[1].monthly_rent_or_mortgage_cents == 1
```

- [ ] **Step 2:** `pytest tests/test_screening_step_answers.py` fails on the missing module.
- [ ] **Step 3:** Implement. Parse money with `Decimal` and reject non-finite values. `parse_answers` never raises.
- [ ] **Step 4:** The tests and `mypy --strict src` pass.
- [ ] **Step 5:** Commit `Turn screening answers into a household`.

### Task 2: The four step pages

**Files:** Create `screen_a_household/step_routes.py`, `templates/screening_step.html`,
`tests/test_screening_step_pages.py`. Register the router in `connect_software/http_api.py`, beside `create_pay_conversion_router`.

**Interfaces:**
- Consumes: Task 1; `_base_template_context(svc, "screener", jurisdiction, as_of, "public")` and
  `_render` from `web_app.web_ui_helpers`.
- Produces: `create_screening_step_router(service_provider) -> APIRouter` with
  `GET /screener/steps` (the first step) and `POST /screener/steps`, where form field `action` is
  `next`, `back` or `add_person`, and `step` names the step just shown. Answers from other steps are
  hidden inputs.

- [ ] **Step 1: Write the failing tests**

```python
def post(client, step, action="next", **changes):
    return client.post("/screener/steps", data=BASE | {"step": step, "action": action} | changes)

def test_first_step_asks_where_only(client):
    page = client.get("/screener/steps").text
    assert 'name="jurisdiction"' in page and 'name="p1_pay"' not in page and "usa-step-indicator" in page

def test_next_keeps_earlier_answers(client):
    page = post(client, "who").text
    assert 'name="p1_pay"' in page and 'type="hidden" name="p3_age" value="6"' in page

def test_back_keeps_later_answers(client):
    assert 'type="hidden" name="rent" value="1100"' in post(client, "income", "back").text

def test_add_person_stays_on_who(client):
    assert 'name="p4_age"' in post(client, "who", "add_person").text

def test_bad_value_returns_the_step_with_a_message(client):
    response = post(client, "income", p1_pay="abc")
    assert response.status_code == 200 and "usa-error-message" in response.text and 'name="p1_pay"' in response.text

@pytest.mark.parametrize("data", [{"step": "nope"}, {"step": "who", "action": "nope"}])
def test_unknown_step_or_action(client, data):
    assert client.post("/screener/steps", data=BASE | data).status_code == 400

def test_answers_are_escaped(client):
    assert "<script>x" not in post(client, "income", p1_pay="<script>x").text
```

- [ ] **Step 2:** `pytest tests/test_screening_step_pages.py` fails with 404.
- [ ] **Step 3:** Implement the router and template.
- [ ] **Step 4:** The tests pass, and `tests/test_architecture_and_hygiene.py` passes.
- [ ] **Step 5:** Commit `Ask a household screening one topic at a time`.

### Task 3: The result page

**Files:** Create `templates/screening_result.html`. Modify `step_routes.py` and
`tests/test_screening_step_pages.py`.

**Interfaces:**
- Consumes: `svc.evaluate_household_ephemeral(EvaluationRequest(audience="public", members=..., case=...))`
  inside `svc.parameter_snapshot_scope()`, returning `HumanCenteredEvaluationResponse`.
- Produces: `POST` with `step=costs, action=next` renders the result. Headings in order:
  "What you may get", "What we still need to know", "Why", "What to do next".

- [ ] **Step 1: Write the failing tests**

```python
HEADINGS = ["What you may get", "What we still need to know", "Why", "What to do next"]

def test_result_matches_the_rules_engine(client, service):
    members, case = household(parse_answers(BASE))
    expected = service.evaluate_household_ephemeral(
        EvaluationRequest(audience="public", members=members, case=case))
    page = post(client, "costs").text
    assert html.escape(expected.headline_summary) in page
    assert all(html.escape(card.program) in page for card in expected.program_cards)

def test_result_order_and_engine_name(client):
    page = post(client, "costs").text
    spots = [page.index(f">{h}<") for h in HEADINGS]
    assert spots == sorted(spots) and "Navigator rules (Python)" in page

def test_unknown_pay_is_listed_as_needed(client):
    page = post(client, "costs", p1_pay="").text
    assert "pay" in page[page.index(HEADINGS[1]):page.index(">Why<")].lower()

def test_no_internal_names(client):
    assert not re.search(r"\b[a-z]+_[a-z]+_cents\b|QF_LIA", post(client, "costs").text)

def test_nothing_is_recorded(client, service, monkeypatch):
    monkeypatch.setattr(service._repo, "record_audit_event", pytest.fail)
    assert post(client, "costs").status_code == 200

def test_no_match_still_offers_next_actions(client):
    page = post(client, "costs", p1_pay="900000", p2_relation="other", p3_relation="other").text
    assert "What to do next" in page and 'href="/documents' in page
```

- [ ] **Step 2:** The new tests fail because the last step renders no result.
- [ ] **Step 3:** Implement the template. "Why" uses each card's `explanation` and `authority_drawers`.
  Next actions link to `/documents`, to `/screener` for notices and packets, and back to the steps.
  Where the engine puts internal names in its text, fix the wording at its source.
- [ ] **Step 4:** All step tests pass.
- [ ] **Step 5:** Commit `Show one screening result page`.

### Task 4: Entry point and browser check

**Files:** Modify the benefits help task list so "Check household program rules" opens
`/screener/steps` (find it with `git grep "Check household program rules"`). Create
`tests/browser_screening_steps.py`, following `tests/browser_brand_layouts.py`.

- [ ] **Step 1:** Write the failing test: the journey page links to `/screener/steps`.
- [ ] **Step 2:** It fails.
- [ ] **Step 3:** Change the link. Keep `/screener` reachable from the result page.
- [ ] **Step 4:** Write the browser check: all four steps by keyboard only at 1280 and 320 pixels, no
  sideways scroll, focus visible, the result heading reachable. Run it and the full suite.
- [ ] **Step 5:** Commit `Open household screening from the step pages`.
