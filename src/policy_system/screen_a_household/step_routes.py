"""/screener/steps: screen a household one topic at a time, with no script.

Answers travel as form fields from page to page. Nothing is stored, nothing goes in a web
address, and no page that carries an answer may be cached.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from policy_system.connect_software.api_models import EvaluationRequest
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.screen_a_household.step_answers import (
    HEATING,
    MAX_PEOPLE,
    RELATIONS,
    STEPS,
    AnswerError,
    ScreeningAnswers,
    errors_for_step,
    field_names,
    household,
    parse_answers,
)
from policy_system.screen_a_household.step_result import result_view
from policy_system.web_app.policy_service import PolicyService
from policy_system.web_app.web_ui_helpers import _base_template_context, _build_jinja_env

STEP_TITLES = {
    "where": "Where you live",
    "who": "Who is in your home",
    "income": "Money coming in",
    "costs": "Housing costs",
}
_ACTIONS = ("next", "back", "add_person", "remove_person")


async def _form_values(request: Request) -> dict[str, str]:
    form = await request.form()
    return {name: value for name, value in form.items() if isinstance(value, str)}


def _names_on(step: str, people: int) -> set[str]:
    numbers = range(1, people + 1)
    if step == "where":
        return {"jurisdiction", "as_of"}
    if step == "who":
        return {f"p{n}_{part}" for n in numbers for part in ("age", "relation", "food", "disabled", "pregnant")}
    if step == "income":
        return {f"p{n}_{part}" for n in numbers for part in ("pay", "other_income")}
    return {"rent", "heating"}


def create_screening_step_router(service_provider: Callable[[], PolicyService]) -> APIRouter:
    router = APIRouter()
    env = _build_jinja_env()

    def errors_on(svc: PolicyService, answers: ScreeningAnswers, step: str) -> list[AnswerError]:
        errors = errors_for_step(answers, step)
        codes = {j.code for j in svc._repo.list_jurisdictions()}
        if step == "where" and answers.get("jurisdiction") not in codes:
            errors.append(AnswerError("jurisdiction", "Choose a place from the list."))
        return errors

    def render(
        svc: PolicyService,
        request: Request,
        answers: ScreeningAnswers,
        step: str,
        errors: list[AnswerError],
    ) -> HTMLResponse:
        jurisdiction = answers.get("jurisdiction") or "pa"
        context: dict[str, Any] = _base_template_context(
            svc, "screening_steps", jurisdiction, today_in(jurisdiction), "public", request
        )
        shown = _names_on(step, answers.people)
        context.update(
            {
                "step": step,
                "steps": [(name, STEP_TITLES[name]) for name in STEPS],
                "step_number": STEPS.index(step) + 1,
                "step_title": STEP_TITLES[step],
                "values": {name: answers.get(name) for name in field_names()},
                "people": answers.people,
                "max_people": MAX_PEOPLE,
                "relations": RELATIONS,
                "heating_choices": HEATING,
                "errors": {error.field: error.message for error in errors},
                "carried": [
                    (name, answers.values[name])
                    for name in field_names()
                    if name in answers.values and name not in shown and name != "people"
                ],
            }
        )
        page = env.get_template("screening_step.html").render(**context)
        return HTMLResponse(page, headers={"Cache-Control": "no-store, private"})

    def render_result(
        svc: PolicyService, request: Request, answers: ScreeningAnswers
    ) -> HTMLResponse:
        members, case = household(answers)
        with svc.parameter_snapshot_scope():
            context = _base_template_context(
                svc, "screening_steps", case.jurisdiction, case.as_of_date, "public", request
            )
            response = svc.evaluate_household_ephemeral(
                EvaluationRequest(audience="public", members=members, case=case)
            )
        context.update(
            {
                "view": result_view(
                    response, has_children=any((m.age or 0) < 19 for m in members)
                ),
                "people": answers.people,
                "as_of": case.as_of_date.isoformat(),
                "jurisdiction": case.jurisdiction,
                "carried": [(k, v) for k, v in answers.values.items() if k != "people"],
            }
        )
        page = env.get_template("screening_result.html").render(**context)
        return HTMLResponse(page, headers={"Cache-Control": "no-store, private"})

    @router.get("/screener/steps", response_class=HTMLResponse)
    def first_step(
        request: Request, svc: PolicyService = Depends(service_provider)
    ) -> HTMLResponse:
        answers = parse_answers(
            {"jurisdiction": "pa", "as_of": today_in("pa").isoformat(), "people": "1"}
        )
        return render(svc, request, answers, STEPS[0], [])

    @router.post("/screener/steps", response_class=HTMLResponse)
    def next_step(
        request: Request,
        form: dict[str, str] = Depends(_form_values),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        step, action = form.get("step", ""), form.get("action", "")
        if step not in STEPS or action not in _ACTIONS:
            raise HTTPException(status_code=400, detail="Unknown screening step.")
        answers = parse_answers(form)
        if action in ("add_person", "remove_person"):
            change = 1 if action == "add_person" else -1
            people = min(MAX_PEOPLE, max(1, answers.people + change))
            # A removed person's answers go too, so they cannot come back with the next one added.
            removed = tuple(f"p{n}_" for n in range(people + 1, MAX_PEOPLE + 1))
            kept = {k: v for k, v in answers.values.items() if not k.startswith(removed)}
            answers = parse_answers({**kept, "people": str(people)})
            return render(svc, request, answers, "who", [])
        if action == "back":
            return render(svc, request, answers, STEPS[max(0, STEPS.index(step) - 1)], [])
        # Every step up to this one is checked again, because hidden fields can be changed.
        for earlier in STEPS[: STEPS.index(step) + 1]:
            errors = errors_on(svc, answers, earlier)
            if errors:
                return render(svc, request, answers, earlier, errors)
        if step == STEPS[-1]:
            return render_result(svc, request, answers)
        return render(svc, request, answers, STEPS[STEPS.index(step) + 1], [])

    return router
