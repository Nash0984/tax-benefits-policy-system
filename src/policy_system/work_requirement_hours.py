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

# Activities whose hours count toward both programs' 80 hours, keyed by the record's own
# program. The two rules define these activities the same way, so one record counts for both.
#
# SNAP (7 CFR 273.24(a)(1)-(3)): working is paid, in-kind or verified unpaid work, and a
# work program includes a SNAP E&T program, whose components include education,
# vocational training and work experience (273.7(e)(2)). Medicaid work and community
# service are work under 273.24(a)(2); a Medicaid work program under 42 CFR 435.552(b)
# names the same programs as 273.24(a)(3). Medicaid school enrollment is not a SNAP
# qualifying activity on its own.
#
# Medicaid (42 CFR 435.552(a)(1)-(3), (b)): work includes paid, in-kind and unpaid work,
# matching 273.24(a)(2); a work program includes a SNAP E&T program under 7 U.S.C.
# 2015(d)(4), other than job search. SNAP workfare is left out: it counts as a Medicaid
# work program only when the State runs it inside E&T (273.7(e)(2)(iii)), and a record
# does not say which.
_HOURS_COUNTED: dict[str, frozenset[str]] = {
    "SNAP": frozenset(
        {"employment", "community_service", "education", "training", "work_experience"}
    ),
    "Medicaid": frozenset({"work", "community_service", "work_program"}),
}

SNAP_REQUIREMENT = "SNAP work requirement for able-bodied adults without dependents"
MEDICAID_REQUIREMENT = "Medicaid community engagement"

SNAP_CITATIONS = (
    "7 CFR 273.24(a)(1)",
    "7 CFR 273.24(a)(2)",
    "7 CFR 273.24(a)(3)",
    "7 CFR 273.24(a)(4)",
    "7 CFR 273.7(e)(2)",
    "42 CFR 435.552(b)",
)
MEDICAID_CITATIONS = (
    "42 CFR 435.552(a)",
    "42 CFR 435.552(c)",
    "42 CFR 435.552(d)",
    "42 CFR 435.552(e)",
    "7 CFR 273.24(a)(2)",
    "7 CFR 273.24(a)(3)",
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
    relevant = [r for r in records if r.month == month]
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
    workfare = [r for r in records if r.program == "SNAP" and r.activity == "workfare"]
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
    counted = [r for r in records if r.hours and r.activity in _HOURS_COUNTED[r.program]]
    hours = sum(r.hours or 0 for r in counted)
    met = hours >= MONTHLY_HOURS_REQUIRED
    return WorkRequirementResult(
        program="SNAP", requirement=requirement, month=month,
        status="MET" if met else "NOT_SHOWN", counted_hours=hours,
        counted_certification_ids=[r.certification_id for r in counted],
        reason=(
            "Approved SNAP and Medicaid records show at least 80 hours of working, work "
            "program participation, or both combined (7 CFR 273.24(a)(1)(i)-(iii))."
            if met else _not_shown_reason(hours, requirement)
        ),
        citations=citations,
    )


def _assess_medicaid(
    month: str, records: list[ApprovedActivityRecord], requirement: str, citations: list[str]
) -> WorkRequirementResult:
    half_time = [
        r for r in records
        if r.program == "Medicaid" and r.activity == "educational_program"
        and r.enrollment_status == "at_least_half_time"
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
            r.activity in _HOURS_COUNTED[r.program]
            or (
                r.program == "Medicaid" and r.activity == "educational_program"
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
            "Approved SNAP and Medicaid records show at least 80 hours of work, community "
            "service, work program participation and less than half-time education, added "
            "together (42 CFR 435.552(a)(5), (e))."
            if met else _not_shown_reason(hours, requirement)
            + " A member of a SNAP household who is not exempt from a SNAP work requirement "
            "is excluded from this rule (42 CFR 435.554(c)(7))."
        ),
        citations=citations,
    )
