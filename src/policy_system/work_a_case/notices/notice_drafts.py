"""English, Spanish or bilingual notice drafts built from one program's rule result.

A draft restates the rule engine's own result, worksheet, missing facts and citations. It is
marked DRAFT_ONLY_NOT_AN_AGENCY_NOTICE and never adds deadlines, hearing rights or decisions.
The 4.4.0 statutory notice generator (`policy_system.work_a_case.notices.generator`, route
`/api/v1/notices`) builds full plain-language notices; this module serves `/api/v1/notices/draft`.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.repository import PolicyRepositoryProtocol
from policy_system.work_a_case.notices.draft_translation import (
    DISCLAIMER_ES,
    GLOSSARY,
    TITLES,
    translate_reason,
)

DraftResult = Literal[
    "ELIGIBLE",
    "INELIGIBLE",
    "MISSING_FACTS",
    "OUT_OF_SCOPE",
    "CONSENT_REQUIRED",
    "NO_VERIFIED_AUTHORITY",
    "RULE_REVIEW_REQUIRED",
]

_ENGLISH_TITLES: dict[str, str] = {
    "ELIGIBLE": "Potentially eligible",
    "INELIGIBLE": "Does not meet the stored rule",
    "MISSING_FACTS": "More information is needed",
    "OUT_OF_SCOPE": "Outside this tool's scope",
    "CONSENT_REQUIRED": "Tax consent is needed",
    "NO_VERIFIED_AUTHORITY": "No verified authority is available",
    "RULE_REVIEW_REQUIRED": "A published rule needs review",
}


class NoticeDraftRequest(BaseModel):
    program: str = Field(min_length=1, max_length=120)
    members: list[PersonFact] = Field(min_length=1)
    case: DwellingAndCaseFacts
    language: Literal["en", "es", "bilingual"] = "en"


class NoticeDraft(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    result: DraftResult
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
    status: DraftResult = determination.status
    explanation = determination.reason
    if status in {"ELIGIBLE", "INELIGIBLE"}:
        explanation += (
            " This is a rule-engine result for review, not an agency decision or notice."
        )
    else:
        explanation += " This tool will not fill in missing or unverified facts."

    versions: list[dict[str, str]] = []
    if request.language in {"en", "bilingual"}:
        versions.append({
            "language": "en",
            "title": f"{_ENGLISH_TITLES[status]}: {request.program}",
            "explanation": explanation,
        })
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
