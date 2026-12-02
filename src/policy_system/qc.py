from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.evaluator import MultiProgramEvaluation
from policy_system.repository import PolicyChapterRecord, PolicyRepositoryProtocol

PayFrequency = Literal["weekly", "biweekly", "semimonthly", "monthly"]
ProrationMethod = Literal["standard_30_day", "exact_calendar_month"]
QCDisposition = Literal[
    "INCOMPLETE",
    "HOLD_FOR_SUPERVISOR_REVIEW",
    "NO_FLAGS_FOR_COMPLETED_CHECKS",
]


class PayConversionTrace(BaseModel):
    raw_pay_cents: int
    frequency: PayFrequency
    multiplier_bps: int
    multiplier_display: str
    monthly_converted_cents: int
    citation: str = "7 CFR § 273.10(c)(2)(i)"


class InitialProrationTrace(BaseModel):
    method: ProrationMethod
    application_date: date
    full_monthly_allotment_cents: int
    effective_application_day: int
    days_in_proration_period: int
    proration_denominator_days: int
    prorated_before_whole_dollar_rounding_cents: int
    prorated_issued_cents: int
    minimum_issuance_cents: int
    suppressed_under_minimum: bool
    citation: str = (
        "7 CFR § 273.10(a)(1)(ii)(A)-(B), (a)(1)(iii)(A)-(C), and (e)(2)(ii)(B)"
    )
    source_url: str = (
        "https://www.ecfr.gov/current/title-7/subtitle-B/chapter-II/"
        "subchapter-C/part-273/subpart-D/section-273.10"
    )


class ShelterSanitizationTrace(BaseModel):
    raw_rent_or_mortgage_cents: int
    excluded_internet_fee_cents: int
    countable_shelter_cents: int
    citation: str = "P.L. 119-21 § 10104 (7 U.S.C. § 2014(e)(6))"


class QCFinding(BaseModel):
    element_code: str
    element_name: str
    severity: Literal["SUPERVISOR_HOLD", "ADVISORY"]
    variance_cents: int
    citation: str
    description: str
    remediation: str


class PreIssuanceQCReport(BaseModel):
    disposition: QCDisposition
    tolerance_threshold_cents: int
    tolerance_citation: str
    findings: list[QCFinding] = Field(default_factory=list)
    checks_completed: list[str] = Field(default_factory=list)
    incomplete_reasons: list[str] = Field(default_factory=list)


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


def convert_pay_to_monthly_cents(
    raw_pay_cents: int,
    frequency: PayFrequency,
) -> PayConversionTrace:
    """
    Converts periodic gross pay into prospective monthly cents using exact integer math
    (weekly x 4.3, biweekly x 2.15, semimonthly x 2.0, monthly x 1.0) per 7 CFR § 273.10(c)(2)(i).
    """
    if raw_pay_cents < 0:
        raise ValueError("raw_pay_cents must be non-negative.")

    if frequency == "weekly":
        mult_bps = 43_000
        mult_disp = "x4.3"
        monthly = (raw_pay_cents * 43) // 10
    elif frequency == "biweekly":
        mult_bps = 21_500
        mult_disp = "x2.15"
        monthly = (raw_pay_cents * 215) // 100
    elif frequency == "semimonthly":
        mult_bps = 20_000
        mult_disp = "x2.0"
        monthly = raw_pay_cents * 2
    elif frequency == "monthly":
        mult_bps = 10_000
        mult_disp = "x1.0"
        monthly = raw_pay_cents
    else:
        raise ValueError(f"Unsupported pay frequency: {frequency}")

    return PayConversionTrace(
        raw_pay_cents=raw_pay_cents,
        frequency=frequency,
        multiplier_bps=mult_bps,
        multiplier_display=mult_disp,
        monthly_converted_cents=monthly,
    )


def prorate_initial_snap_allotment(
    full_monthly_allotment_cents: int,
    application_date: date,
    method: ProrationMethod,
) -> InitialProrationTrace:
    """Trace a SNAP initial-month proration using the method selected by the agency."""
    if full_monthly_allotment_cents < 0:
        raise ValueError("full_monthly_allotment_cents must be non-negative.")

    if method == "standard_30_day":
        effective_day = min(30, application_date.day)
        remaining_days = 31 - effective_day
        denominator = 30
    elif method == "exact_calendar_month":
        effective_day = application_date.day
        denominator = monthrange(application_date.year, application_date.month)[1]
        remaining_days = denominator - effective_day + 1
    else:
        raise ValueError("An approved SNAP initial-month proration method is required.")

    prorated_before_rounding = (
        full_monthly_allotment_cents * remaining_days
    ) // denominator
    rounded_whole_dollar = (prorated_before_rounding // 100) * 100
    suppressed = rounded_whole_dollar < 1_000
    issued = 0 if suppressed else rounded_whole_dollar
    return InitialProrationTrace(
        method=method,
        application_date=application_date,
        full_monthly_allotment_cents=full_monthly_allotment_cents,
        effective_application_day=effective_day,
        days_in_proration_period=remaining_days,
        proration_denominator_days=denominator,
        prorated_before_whole_dollar_rounding_cents=prorated_before_rounding,
        prorated_issued_cents=issued,
        minimum_issuance_cents=1_000,
        suppressed_under_minimum=suppressed,
    )


def sanitize_shelter_deduction_expenses(
    rent_or_mortgage_cents: int,
    internet_fee_cents: int = 0,
) -> ShelterSanitizationTrace:
    """
    Excludes internet service connection fees from countable SNAP shelter expenses
    pursuant to P.L. 119-21 § 10104 (amending 7 U.S.C. § 2014(e)(6)).
    """
    clean_rent = max(0, rent_or_mortgage_cents)
    excluded_net = max(0, internet_fee_cents)
    return ShelterSanitizationTrace(
        raw_rent_or_mortgage_cents=clean_rent,
        excluded_internet_fee_cents=excluded_net,
        countable_shelter_cents=clean_rent,
    )


def resolve_snap_qc_tolerance(
    repo: PolicyRepositoryProtocol,
    evaluation: MultiProgramEvaluation,
) -> tuple[int, str]:
    """Resolves the fiscal-year-specific USDA FNS SNAP QC error tolerance from stored parameters."""
    resolved = repo.resolve_parameters(
        jurisdiction=evaluation.jurisdiction,
        as_of=evaluation.as_of_date,
        keys_and_dimensions=[("snap_qc_error_tolerance_cents", "default")],
    )
    param = resolved.get(("snap_qc_error_tolerance_cents", "default"))
    if param is None:
        raise ValueError(
            f"No verified 'snap_qc_error_tolerance_cents' parameter found for "
            f"'{evaluation.jurisdiction}' on {evaluation.as_of_date.isoformat()}."
        )
    return param.value_int, param.citation


def run_pre_issuance_qc_check(
    repo: PolicyRepositoryProtocol,
    evaluation: MultiProgramEvaluation,
    external_wage_match_cents: int | None = None,
    internet_fee_included_in_shelter_cents: int | None = None,
) -> PreIssuanceQCReport:
    """
    Executes pre-issuance FNS Handbook 310 / FNS-380 quality control checks on high-error
    elements (Element 311 Wages and Salaries; Element 363 Shelter Deduction). Resolves the
    fiscal-year error tolerance threshold from the repository rather than a hardcoded constant.
    """
    tolerance_cents, tolerance_cite = resolve_snap_qc_tolerance(repo, evaluation)
    if external_wage_match_cents is not None and external_wage_match_cents < 0:
        raise ValueError("external_wage_match_cents must be non-negative.")
    if (
        internet_fee_included_in_shelter_cents is not None
        and internet_fee_included_in_shelter_cents < 0
    ):
        raise ValueError("internet_fee_in_shelter_cents must be non-negative.")

    findings: list[QCFinding] = []
    checks_completed: list[str] = []
    incomplete_reasons: list[str] = []

    snap_det = next((r for r in evaluation.results if r.program == "SNAP"), None)
    if snap_det is None:
        incomplete_reasons.append("No SNAP determination was returned.")
    elif snap_det.status != "ELIGIBLE":
        incomplete_reasons.append(
            f"The SNAP result is {snap_det.status}; no pre-issuance comparison was made."
        )

    if external_wage_match_cents is None:
        incomplete_reasons.append("A verified external monthly wage match was not supplied.")
    elif snap_det is not None and snap_det.status == "ELIGIBLE":
        ws_by_step = {w.step: w.amount_cents for w in snap_det.worksheet}
        reported_gross = ws_by_step.get("gross_income")
        if reported_gross is None:
            incomplete_reasons.append(
                "The SNAP result did not include a gross-income calculation to compare."
            )
        else:
            checks_completed.append("external_wage_match")
            variance = abs(external_wage_match_cents - reported_gross)
            if variance > tolerance_cents:
                tol_str = f"${tolerance_cents / 100:,.2f}"
                desc = (
                    f"External payroll wage match (${external_wage_match_cents / 100:,.2f}/mo) "
                    f"diverges from case gross income (${reported_gross / 100:,.2f}/mo) by "
                    f"${variance / 100:,.2f}, exceeding the {tol_str} FNS QC tolerance."
                )
                findings.append(
                    QCFinding(
                        element_code="FNS-310-311",
                        element_name="Wages and Salaries",
                        severity="SUPERVISOR_HOLD",
                        variance_cents=variance,
                        citation=(
                            f"7 CFR § 275.12(f), {tolerance_cite} "
                            "& FNS Handbook 310 Element 311"
                        ),
                        description=desc,
                        remediation=(
                            "Verify last 30 days of paystubs and reconcile periodic conversion "
                            "before authorizing SNAP benefits."
                        ),
                    )
                )
    elif snap_det is not None:
        incomplete_reasons.append("The external wage match could not be compared.")

    if internet_fee_included_in_shelter_cents is None:
        incomplete_reasons.append(
            "The internet-fee amount was not verified; enter 0 if none was included."
        )
    else:
        checks_completed.append("shelter_internet_fee")
    if (
        internet_fee_included_in_shelter_cents is not None
        and internet_fee_included_in_shelter_cents > 0
    ):
        net_desc = (
            "Reported shelter expenses include "
            f"${internet_fee_included_in_shelter_cents / 100:,.2f}/mo "
            "in internet service fees prohibited from SNAP excess shelter deductions under "
            "P.L. 119-21 § 10104."
        )
        findings.append(
            QCFinding(
                element_code="FNS-310-363",
                element_name="Shelter Deduction",
                severity="SUPERVISOR_HOLD",
                variance_cents=internet_fee_included_in_shelter_cents,
                citation=(
                    "P.L. 119-21 § 10104 (7 U.S.C. § 2014(e)(6)) "
                    "& FNS Handbook 310 Element 363"
                ),
                description=net_desc,
                remediation=(
                    "Remove internet connection charges from countable shelter costs and retain "
                    "only verified rent, mortgage, property tax, and allowable SUA."
                ),
            )
        )

    disposition: QCDisposition
    if findings:
        disposition = "HOLD_FOR_SUPERVISOR_REVIEW"
    elif incomplete_reasons:
        disposition = "INCOMPLETE"
    else:
        disposition = "NO_FLAGS_FOR_COMPLETED_CHECKS"
    return PreIssuanceQCReport(
        disposition=disposition,
        tolerance_threshold_cents=tolerance_cents,
        tolerance_citation=tolerance_cite,
        findings=findings,
        checks_completed=checks_completed,
        incomplete_reasons=incomplete_reasons,
    )
