from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.repository import PolicyRepositoryProtocol
from policy_system.units import PersonFact, PersonRoster

_ANNUAL_CREDIT_PROGRAMS = frozenset(
    {"EITC", "Child Tax Credit", "Additional Child Tax Credit", "State Earned Income Tax Credit"}
)


class JointCliffRequest(BaseModel):
    members: PersonRoster = Field(min_length=1)
    case: DwellingAndCaseFacts
    member_id: str = Field(min_length=1, max_length=100)
    max_monthly_wages_cents: int = Field(default=600_000, ge=0, le=2_500_000)
    coarse_step_cents: int = Field(default=25_000, ge=1_000, le=100_000)


class CliffSample(BaseModel):
    monthly_wages_cents: int
    annual_wages_cents: int
    annual_program_resources_cents: int
    annual_total_resources_before_tax_cents: int


class BenefitCliff(BaseModel):
    monthly_wages_cents: int
    program: str
    annual_total_resources_before_tax_cents: int
    citations: list[str] = Field(default_factory=list)


class JointCliffSchedule(BaseModel):
    jurisdiction: str
    as_of_date: date
    member_id: str
    method: str = (
        "Coarse wage sweep with cent-level refinement for observed eligible-to-ineligible "
        "transitions; finer analysis may be needed to detect changes between samples."
    )
    samples: list[CliffSample] = Field(default_factory=list)
    cliffs: list[BenefitCliff] = Field(default_factory=list)
    incomplete_programs: list[str] = Field(default_factory=list)


class NoticeDraftRequest(BaseModel):
    program: str = Field(min_length=1, max_length=120)
    members: PersonRoster = Field(min_length=1)
    case: DwellingAndCaseFacts
    language: Literal["en", "es", "bilingual"] = "en"


class NoticeDraft(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    result: Literal[
        "ELIGIBLE",
        "INELIGIBLE",
        "MISSING_FACTS",
        "OUT_OF_SCOPE",
        "CONSENT_REQUIRED",
        "NO_VERIFIED_AUTHORITY",
    ]
    title: str
    explanation: str
    worksheet: list[dict[str, object]] = Field(default_factory=list)
    missing_facts: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    notice_status: str = "DRAFT_ONLY_NOT_AN_AGENCY_NOTICE"
    language: Literal["en", "es", "bilingual"] = "en"
    versions: list[dict[str, str]] = Field(default_factory=list)
    translation_scope: str = (
        "Draft text is translated using an explicit in-code catalog. Program identifiers, "
        "worksheet source labels, missing-fact identifiers and citations remain verbatim. "
        "Not an agency-approved translation."
    )
    glossary: dict[str, dict[str, str]] = Field(default_factory=dict)


def _evaluate_at_wage(
    evaluator: MultiProgramEvaluator,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    member_id: str,
    monthly_wages_cents: int,
):
    updated = [
        member.model_copy(update={"monthly_wages_cents": monthly_wages_cents})
        if member.person_id == member_id
        else member
        for member in members
    ]
    return evaluator.evaluate_all(updated, case)


def _sample_from_evaluation(
    evaluation,
    members: list[PersonFact],
    member_id: str,
    monthly_wages_cents: int,
) -> tuple[CliffSample, dict[str, object]]:
    determinations = {item.program: item for item in evaluation.results}
    program_resources = 0
    incomplete: list[str] = []
    for item in evaluation.results:
        if item.status == "MISSING_FACTS":
            incomplete.append(item.program)
            continue
        if item.status != "ELIGIBLE":
            continue
        if item.program in _ANNUAL_CREDIT_PROGRAMS:
            program_resources += item.annual_amount_cents
        else:
            program_resources += item.monthly_amount_cents * 12
    wages = sum(
        monthly_wages_cents if member.person_id == member_id else member.monthly_wages_cents or 0
        for member in members
    ) * 12
    return (
        CliffSample(
            monthly_wages_cents=monthly_wages_cents,
            annual_wages_cents=wages,
            annual_program_resources_cents=program_resources,
            annual_total_resources_before_tax_cents=wages + program_resources,
        ),
        {"determinations": determinations, "incomplete": incomplete},
    )


def compute_joint_cliff_schedule(
    repo: PolicyRepositoryProtocol,
    request: JointCliffRequest,
) -> JointCliffSchedule:
    member = next(
        (person for person in request.members if person.person_id == request.member_id),
        None,
    )
    if member is None:
        raise ValueError("member_id must identify one member in the submitted household.")
    if member.monthly_wages_cents is None:
        raise ValueError("The selected member needs a confirmed current monthly wage amount.")
    if any(
        person.person_id != request.member_id and person.monthly_wages_cents is None
        for person in request.members
    ):
        raise ValueError(
            "All other household members need confirmed wage amounts for this analysis."
        )
    sample_count = (
        (request.max_monthly_wages_cents + request.coarse_step_cents - 1)
        // request.coarse_step_cents
    ) + 1
    if sample_count > 300:
        raise ValueError(
            "Choose a coarser wage step so the analysis uses no more than 300 samples."
        )

    evaluator = MultiProgramEvaluator(repo)
    wages = list(range(0, request.max_monthly_wages_cents, request.coarse_step_cents))
    wages.append(request.max_monthly_wages_cents)
    wages = sorted(set(wages))
    samples: list[CliffSample] = []
    states: list[dict[str, object]] = []
    incomplete_programs: set[str] = set()
    for amount in wages:
        evaluation = _evaluate_at_wage(
            evaluator, request.members, request.case, request.member_id, amount
        )
        sample, state = _sample_from_evaluation(
            evaluation, request.members, request.member_id, amount
        )
        samples.append(sample)
        states.append(state)
        incomplete_programs.update(state["incomplete"])

    cliffs: list[BenefitCliff] = []
    for index in range(len(wages) - 1):
        lower, upper = wages[index], wages[index + 1]
        before = states[index]["determinations"]
        after = states[index + 1]["determinations"]
        for program, old_result in before.items():
            new_result = after.get(program)
            if (
                new_result is None
                or old_result.status != "ELIGIBLE"
                or new_result.status != "INELIGIBLE"
            ):
                continue
            low, high = lower, upper
            while low + 1 < high:
                middle = (low + high) // 2
                mid_eval = _evaluate_at_wage(
                    evaluator, request.members, request.case, request.member_id, middle
                )
                mid_result = next(
                    (item for item in mid_eval.results if item.program == program), None
                )
                if mid_result is not None and mid_result.status == "ELIGIBLE":
                    low = middle
                else:
                    high = middle
            cliff_eval = _evaluate_at_wage(
                evaluator, request.members, request.case, request.member_id, high
            )
            cliff_sample, _ = _sample_from_evaluation(
                cliff_eval, request.members, request.member_id, high
            )
            cliff_result = next(
                (item for item in cliff_eval.results if item.program == program), None
            )
            cliffs.append(
                BenefitCliff(
                    monthly_wages_cents=high,
                    program=program,
                    annual_total_resources_before_tax_cents=(
                        cliff_sample.annual_total_resources_before_tax_cents
                    ),
                    citations=[] if cliff_result is None else cliff_result.citations,
                )
            )

    return JointCliffSchedule(
        jurisdiction=request.case.jurisdiction,
        as_of_date=request.case.as_of_date,
        member_id=request.member_id,
        samples=samples,
        cliffs=sorted(cliffs, key=lambda item: (item.monthly_wages_cents, item.program)),
        incomplete_programs=sorted(incomplete_programs),
    )


def generate_notice_draft(
    repo: PolicyRepositoryProtocol,
    request: NoticeDraftRequest,
) -> NoticeDraft:
    evaluation = MultiProgramEvaluator(repo).evaluate_all(request.members, request.case)
    determination = next(
        (item for item in evaluation.results if item.program == request.program),
        None,
    )
    if determination is None:
        raise ValueError("The requested program has no determination in this jurisdiction.")
    status = determination.status
    if status not in {
        "ELIGIBLE",
        "INELIGIBLE",
        "MISSING_FACTS",
        "OUT_OF_SCOPE",
        "CONSENT_REQUIRED",
        "NO_VERIFIED_AUTHORITY",
    }:
        raise ValueError("The requested program result cannot be rendered as a notice draft.")
    label = {
        "ELIGIBLE": "Potentially eligible",
        "INELIGIBLE": "Does not meet the stored rule",
        "MISSING_FACTS": "More information is needed",
        "OUT_OF_SCOPE": "Outside this tool's scope",
        "CONSENT_REQUIRED": "Tax consent is needed",
        "NO_VERIFIED_AUTHORITY": "No verified authority is available",
    }[status]
    explanation = determination.reason
    if status in {"ELIGIBLE", "INELIGIBLE"}:
        explanation += (
            " This is a rule-engine result for review, not an agency decision or notice."
        )
    else:
        explanation += " This tool will not fill in missing or unverified facts."
    from policy_system.notice_language import DISCLAIMER_ES, GLOSSARY, TITLES, translate_reason

    versions = []
    if request.language in {"en", "bilingual"}:
        versions.append({"language": "en", "title": f"{label}: {request.program}",
                         "explanation": explanation})
    if request.language in {"es", "bilingual"}:
        versions.append({
            "language": "es",
            "title": f"{TITLES[status][1]}: {request.program}",
            "explanation": translate_reason(determination.reason) + " " + DISCLAIMER_ES,
        })
    primary = versions[0]
    return NoticeDraft(
        program=request.program,
        jurisdiction=request.case.jurisdiction,
        as_of_date=request.case.as_of_date,
        result=status,
        title=primary["title"],
        explanation=primary["explanation"],
        language=request.language,
        versions=versions,
        glossary={
            term: definitions for term, definitions in GLOSSARY.items()
            if term in request.program + " " + determination.reason
        },
        worksheet=[
            {"step": line.step, "label": line.label, "amount_cents": line.amount_cents}
            for line in determination.worksheet
        ],
        missing_facts=determination.missing_fields,
        citations=sorted(set(determination.citations)),
    )
