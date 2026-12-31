"""Application-output checks run on every household evaluation.

Ported from GitHub main's qc.py (run_application_qc_checks). These checks look at each program
result for completeness, nonnegative amounts and a citation trail. They are not an official
program QC review and do not re-check policy interpretation.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluation
from policy_system.stored_records.repository import PolicyChapterRecord


class ApplicationQCCheck(BaseModel):
    code: str
    status: Literal["PASS", "INCOMPLETE", "REVIEW"]
    message: str


class ProgramApplicationQC(BaseModel):
    program: str
    determination_status: str
    status: Literal["CHECKED", "INCOMPLETE", "REVIEW"]
    checks: list[ApplicationQCCheck]


class ApplicationQCReport(BaseModel):
    overall_status: Literal["CHECKED", "INCOMPLETE", "NEEDS_REVIEW"]
    program_count: int
    checked_count: int
    incomplete_count: int
    review_count: int
    results: list[ProgramApplicationQC]
    scope_note: str = (
        "These are application-output checks, not a complete official program QC review. "
        "They check result completeness, nonnegative amounts, and source traceability; they do "
        "not independently verify policy interpretation or replace an agency's "
        "program-specific case review."
    )


def run_application_qc_checks(
    evaluation: MultiProgramEvaluation,
    chapters_by_program: dict[str, list[PolicyChapterRecord]],
) -> ApplicationQCReport:
    """Checks each application result's internal consistency and active source trace."""
    seen: set[str] = set()
    results: list[ProgramApplicationQC] = []

    for determination in evaluation.results:
        checks: list[ApplicationQCCheck] = []
        status: Literal["CHECKED", "INCOMPLETE", "REVIEW"] = "CHECKED"
        if determination.program in seen:
            checks.append(ApplicationQCCheck(
                code="unique_program_result",
                status="REVIEW",
                message="More than one determination was returned for this program.",
            ))
            status = "REVIEW"
        seen.add(determination.program)

        if determination.monthly_amount_cents < 0 or determination.annual_amount_cents < 0:
            checks.append(ApplicationQCCheck(
                code="nonnegative_amounts",
                status="REVIEW",
                message="The result contains a negative benefit or credit amount.",
            ))
            status = "REVIEW"
        else:
            checks.append(ApplicationQCCheck(
                code="nonnegative_amounts",
                status="PASS",
                message="Monthly and annual amounts are nonnegative.",
            ))

        completed_decision = determination.status in {"ELIGIBLE", "INELIGIBLE"}
        has_chapter = bool(chapters_by_program.get(determination.program))
        has_citations = bool(determination.citations) and all(
            isinstance(citation, str) and citation.strip()
            for citation in determination.citations
        )
        if has_chapter and has_citations:
            checks.append(ApplicationQCCheck(
                code="official_source_trace",
                status="PASS",
                message="An active policy chapter and result citations are present.",
            ))
        elif completed_decision:
            checks.append(ApplicationQCCheck(
                code="official_source_trace",
                status="REVIEW",
                message="A completed result is missing an active policy chapter or citation.",
            ))
            status = "REVIEW"
        else:
            checks.append(ApplicationQCCheck(
                code="official_source_trace",
                status="INCOMPLETE",
                message="No completed eligibility result is available to source-check.",
            ))
            if status != "REVIEW":
                status = "INCOMPLETE"

        worksheet_has_citations = all(
            isinstance(line.citation, str) and line.citation.strip()
            for line in determination.worksheet
        )
        if worksheet_has_citations:
            checks.append(ApplicationQCCheck(
                code="calculation_trace",
                status="PASS",
                message=(
                    "Every returned calculation step has a citation."
                    if determination.worksheet
                    else "No calculation steps were returned."
                ),
            ))
        else:
            checks.append(ApplicationQCCheck(
                code="calculation_trace",
                status="REVIEW",
                message="At least one calculation step is missing its citation.",
            ))
            status = "REVIEW"

        if determination.status == "MISSING_FACTS":
            facts_ok = bool(determination.missing_fields)
            checks.append(ApplicationQCCheck(
                code="missing_facts_state",
                status="PASS" if facts_ok else "REVIEW",
                message=(
                    "The result identifies facts still needed."
                    if facts_ok
                    else "The result says facts are missing but lists none."
                ),
            ))
            if not facts_ok:
                status = "REVIEW"
            elif status != "REVIEW":
                status = "INCOMPLETE"
        elif determination.status in {
            "NO_VERIFIED_AUTHORITY", "CONSENT_REQUIRED", "OUT_OF_SCOPE",
        }:
            checks.append(ApplicationQCCheck(
                code="determination_state",
                status="INCOMPLETE",
                message=(
                    f"The rule engine returned {determination.status}; this is not a "
                    "completed eligibility determination."
                ),
            ))
            if status != "REVIEW":
                status = "INCOMPLETE"
        else:
            checks.append(ApplicationQCCheck(
                code="determination_state",
                status="PASS",
                message="The result has a completed eligibility status.",
            ))

        results.append(ProgramApplicationQC(
            program=determination.program,
            determination_status=determination.status,
            status=status,
            checks=checks,
        ))

    checked_count = sum(result.status == "CHECKED" for result in results)
    incomplete_count = sum(result.status == "INCOMPLETE" for result in results)
    review_count = sum(result.status == "REVIEW" for result in results)
    overall_status: Literal["CHECKED", "INCOMPLETE", "NEEDS_REVIEW"]
    if review_count:
        overall_status = "NEEDS_REVIEW"
    elif incomplete_count or not results:
        overall_status = "INCOMPLETE"
    else:
        overall_status = "CHECKED"
    return ApplicationQCReport(
        overall_status=overall_status,
        program_count=len(results),
        checked_count=checked_count,
        incomplete_count=incomplete_count,
        review_count=review_count,
        results=results,
    )

