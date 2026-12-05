"""Monthly work requirement hours from partner certifications a supervisor approved.

Counts only records that passed independent review in the partner workflow. The result
says whether those records alone show the monthly hours rule is met. It never decides
eligibility: exclusions, exemptions, income-based compliance and other data sources stay
with the agency.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

Program = Literal["SNAP", "Medicaid"]
SnapActivity = Literal[
    "employment", "education", "training", "work_experience", "community_service", "workfare"
]
MedicaidActivity = Literal["work", "community_service", "work_program", "educational_program"]
EnrollmentStatus = Literal["at_least_half_time", "less_than_half_time"]

SNAP_ACTIVITIES: frozenset[str] = frozenset(get_args(SnapActivity))
MEDICAID_ACTIVITIES: frozenset[str] = frozenset(get_args(MedicaidActivity))

MONTHLY_HOURS_REQUIRED = 80

# 7 CFR 273.24(a)(2): working includes paid, in-kind and verified unpaid work.
_SNAP_WORKING = frozenset({"employment", "community_service"})
# 7 CFR 273.24(a)(3)(iii): a SNAP E&T program under 273.7(e) is a work program; its
# components include education, vocational training and work experience (273.7(e)(2)).
_SNAP_WORK_PROGRAM = frozenset({"education", "training", "work_experience"})
# 42 CFR 435.552(a)(1)-(3): hours of work, community service and work programs combine.
_MEDICAID_HOURS = frozenset({"work", "community_service", "work_program"})

SNAP_REQUIREMENT = "SNAP work requirement for able-bodied adults without dependents"
MEDICAID_REQUIREMENT = "Medicaid community engagement"

SNAP_CITATIONS = (
    "7 CFR 273.24(a)(1)",
    "7 CFR 273.24(a)(2)",
    "7 CFR 273.24(a)(3)",
    "7 CFR 273.24(a)(4)",
    "7 CFR 273.7(e)(2)",
)
MEDICAID_CITATIONS = (
    "42 CFR 435.552(a)",
    "42 CFR 435.552(c)",
    "42 CFR 435.552(d)",
    "42 CFR 435.552(e)",
)


class ApprovedActivityRecord(BaseModel):
    """One approved partner certification, reduced to what the hours rule reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    certification_id: str
    program: Program
    activity: str
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    hours: int | None = None
    enrollment_status: EnrollmentStatus | None = None
    jurisdiction: str


class WorkRequirementResult(BaseModel):
    program: Program
    requirement: str
    month: str
    status: Literal["MET", "NOT_SHOWN", "DOES_NOT_APPLY"]
    counted_hours: int
    required_hours: int = MONTHLY_HOURS_REQUIRED
    counted_certification_ids: list[str] = Field(default_factory=list)
    reason: str
    citations: list[str] = Field(default_factory=list)


def assess_work_requirement_hours(
    program: Program,
    month: str,
    records: list[ApprovedActivityRecord],
    *,
    applies_in_jurisdiction: bool = True,
) -> WorkRequirementResult:
    """Count approved hours for one program and one month.

    ``applies_in_jurisdiction`` is False where the rule does not reach the jurisdiction,
    such as Medicaid community engagement in a territory (42 CFR 435.550).
    """
    requirement = SNAP_REQUIREMENT if program == "SNAP" else MEDICAID_REQUIREMENT
    citations = list(SNAP_CITATIONS if program == "SNAP" else MEDICAID_CITATIONS)
    if not applies_in_jurisdiction:
        return WorkRequirementResult(
            program=program, requirement=requirement, month=month, status="DOES_NOT_APPLY",
            counted_hours=0,
            reason=(
                "Medicaid community engagement applies to the 50 States and the District of "
                "Columbia, not the territories."
            ),
            citations=["42 CFR 435.550"],
        )
    relevant = [r for r in records if r.program == program and r.month == month]
    if program == "SNAP":
        return _assess_snap(month, relevant, requirement, citations)
    return _assess_medicaid(month, relevant, requirement, citations)


def _not_shown_reason(counted: int, requirement: str) -> str:
    return (
        f"Approved partner records show {counted} of {MONTHLY_HOURS_REQUIRED} hours for this "
        f"month. This does not mean the {requirement} is unmet: other records, income, "
        "exemptions and exclusions are checked by the agency outside this workflow."
    )


def _assess_snap(
    month: str, records: list[ApprovedActivityRecord], requirement: str, citations: list[str]
) -> WorkRequirementResult:
    workfare = [r for r in records if r.activity == "workfare"]
    if workfare:
        return WorkRequirementResult(
            program="SNAP", requirement=requirement, month=month, status="MET",
            counted_hours=sum(r.hours or 0 for r in workfare),
            counted_certification_ids=[r.certification_id for r in workfare],
            reason=(
                "An approved record shows participation in a workfare program, which fulfills "
                "the work requirement without the 80-hour count (7 CFR 273.24(a)(1)(iv)). "
                "The agency confirms compliance with the workfare obligation."
            ),
            citations=citations,
        )
    counted = [
        r for r in records if r.activity in _SNAP_WORKING | _SNAP_WORK_PROGRAM and r.hours
    ]
    hours = sum(r.hours or 0 for r in counted)
    met = hours >= MONTHLY_HOURS_REQUIRED
    return WorkRequirementResult(
        program="SNAP", requirement=requirement, month=month,
        status="MET" if met else "NOT_SHOWN", counted_hours=hours,
        counted_certification_ids=[r.certification_id for r in counted],
        reason=(
            "Approved records show at least 80 hours of working, work program participation, "
            "or both combined (7 CFR 273.24(a)(1)(i)-(iii))."
            if met else _not_shown_reason(hours, requirement)
        ),
        citations=citations,
    )


def _assess_medicaid(
    month: str, records: list[ApprovedActivityRecord], requirement: str, citations: list[str]
) -> WorkRequirementResult:
    half_time = [
        r for r in records
        if r.activity == "educational_program" and r.enrollment_status == "at_least_half_time"
    ]
    if half_time:
        return WorkRequirementResult(
            program="Medicaid", requirement=requirement, month=month, status="MET",
            counted_hours=0,
            counted_certification_ids=[r.certification_id for r in half_time],
            reason=(
                "An approved record shows enrollment in an educational program at least "
                "half-time, as the school determines, which meets the rule for the month "
                "without an hour count (42 CFR 435.552(a)(4), (c))."
            ),
            citations=citations,
        )
    counted = [
        r for r in records
        if r.hours and (
            r.activity in _MEDICAID_HOURS
            or (
                r.activity == "educational_program"
                and r.enrollment_status == "less_than_half_time"
            )
        )
    ]
    hours = sum(r.hours or 0 for r in counted)
    met = hours >= MONTHLY_HOURS_REQUIRED
    return WorkRequirementResult(
        program="Medicaid", requirement=requirement, month=month,
        status="MET" if met else "NOT_SHOWN", counted_hours=hours,
        counted_certification_ids=[r.certification_id for r in counted],
        reason=(
            "Approved records show at least 80 hours of work, community service, work "
            "program participation and less than half-time education, added together "
            "(42 CFR 435.552(a)(5), (e))."
            if met else _not_shown_reason(hours, requirement)
        ),
        citations=citations,
    )
