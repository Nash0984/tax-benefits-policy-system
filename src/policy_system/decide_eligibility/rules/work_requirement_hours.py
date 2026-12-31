"""Monthly work requirement hours for SNAP and Medicaid, counted one way everywhere.

The partner API counts only certifications a supervisor approved. The partner page's
one-month form entry runs through the same count before any review. The result says
whether those records alone show the monthly hours rule is met. It never decides
eligibility: exclusions, exemptions, income-based compliance and other data sources stay
with the agency.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from policy_system.decide_eligibility.rules.change_reporting import (
    OBBBA_FLSA_MONTHLY_WAGE_EQUIVALENT_CENTS,
    OBBBA_REQUIRED_MONTHLY_HOURS,
)

if TYPE_CHECKING:
    from policy_system.stored_records.repository_models import PolicyRepositoryProtocol

Program = Literal["SNAP", "Medicaid"]
SnapActivity = Literal[
    "employment", "education", "training", "work_experience", "community_service", "workfare"
]
MedicaidActivity = Literal["work", "community_service", "work_program", "educational_program"]
EnrollmentStatus = Literal["at_least_half_time", "less_than_half_time"]

SNAP_ACTIVITIES: frozenset[str] = frozenset(get_args(SnapActivity))
MEDICAID_ACTIVITIES: frozenset[str] = frozenset(get_args(MedicaidActivity))

# One 80-hour figure for the whole system: the same constant the renewal and change
# reporting rules use (7 CFR 273.24(a)(1); 42 CFR 435.552(a)).
MONTHLY_HOURS_REQUIRED = OBBBA_REQUIRED_MONTHLY_HOURS
MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"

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
    month: str = Field(pattern=MONTH_PATTERN)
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


def assess_work_requirement_hours_for_jurisdictions(
    repo: PolicyRepositoryProtocol,
    program: Program,
    month: str,
    records: list[ApprovedActivityRecord],
) -> WorkRequirementResult:
    """Count approved partner hours, leaving out Medicaid records from a territory.

    Medicaid community engagement applies to the 50 States and the District of Columbia
    (42 CFR 435.550), so a record from a partner in a territory does not count toward it.
    """
    levels = {j.code: j.level for j in repo.list_jurisdictions()}

    def in_territory(code: str) -> bool:
        return any(levels.get(c) == "territory" for c in repo.jurisdiction_chain(code))

    if program == "Medicaid":
        relevant = [r for r in records if r.month == month]
        reachable = [r for r in relevant if not in_territory(r.jurisdiction)]
        if relevant and not reachable:
            return assess_work_requirement_hours(
                program, month, relevant, applies_in_jurisdiction=False
            )
        records = reachable
    return assess_work_requirement_hours(program, month, records)


class FormEntryCheck(BaseModel):
    """What the partner page's one-month form entry shows, before any review."""

    model_config = ConfigDict(frozen=True)
    results: list[WorkRequirementResult]
    total_hours: int
    meets_income_equivalent: bool
    meets_standard: bool


def check_form_entry(
    *,
    month: str,
    jurisdiction: str,
    paid_work_hours: int,
    work_program_or_service_hours: int,
    half_time_student: bool,
    monthly_wages_cents: int,
) -> FormEntryCheck:
    """Run the partner page's form entry through the same hours count as approved records.

    Paid work counts as Medicaid work, and work program or community service hours count
    as a Medicaid work program; both also count toward SNAP (7 CFR 273.24(a)(1)-(3)).
    Monthly earnings at or above 80 hours at the federal minimum wage meet the Medicaid
    rule by income instead of hours. The result is a check, never an eligibility decision.
    """
    if not re.fullmatch(MONTH_PATTERN, month):
        raise ValueError("Enter the activity month as year and month, for example 2026-11.")
    records: list[ApprovedActivityRecord] = []
    paid = max(0, paid_work_hours)
    program_hours = max(0, work_program_or_service_hours)
    if paid:
        records.append(ApprovedActivityRecord(
            certification_id="form-entry-paid-work", program="Medicaid", activity="work",
            month=month, hours=paid, jurisdiction=jurisdiction,
        ))
    if program_hours:
        records.append(ApprovedActivityRecord(
            certification_id="form-entry-work-program", program="Medicaid",
            activity="work_program", month=month, hours=program_hours,
            jurisdiction=jurisdiction,
        ))
    if half_time_student:
        records.append(ApprovedActivityRecord(
            certification_id="form-entry-school", program="Medicaid",
            activity="educational_program", month=month,
            enrollment_status="at_least_half_time", jurisdiction=jurisdiction,
        ))
    results = [
        assess_work_requirement_hours("SNAP", month, records),
        assess_work_requirement_hours("Medicaid", month, records),
    ]
    income_met = max(0, monthly_wages_cents) >= OBBBA_FLSA_MONTHLY_WAGE_EQUIVALENT_CENTS
    return FormEntryCheck(
        results=results,
        total_hours=paid + program_hours,
        meets_income_equivalent=income_met,
        meets_standard=income_met or any(r.status == "MET" for r in results),
    )
