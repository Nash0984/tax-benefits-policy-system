from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.evaluator import MultiProgramEvaluation
from policy_system.repository import PolicyRepositoryProtocol

PayFrequency = Literal["weekly", "biweekly", "semimonthly", "monthly"]
ProrationMethod = Literal["standard_30_day", "exact_calendar_month"]
QCDisposition = Literal["CLEARED_FOR_ISSUANCE", "HOLD_FOR_SUPERVISOR_REVIEW"]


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
    internet_fee_included_in_shelter_cents: int = 0,
) -> PreIssuanceQCReport:
    """
    Executes pre-issuance FNS Handbook 310 / FNS-380 quality control checks on high-error
    elements (Element 311 Wages and Salaries; Element 363 Shelter Deduction). Resolves the
    fiscal-year error tolerance threshold from the repository rather than a hardcoded constant.
    """
    tolerance_cents, tolerance_cite = resolve_snap_qc_tolerance(repo, evaluation)
    findings: list[QCFinding] = []

    snap_det = next((r for r in evaluation.results if r.program == "SNAP"), None)
    if snap_det is not None and external_wage_match_cents is not None:
        ws_by_step = {w.step: w.amount_cents for w in snap_det.worksheet}
        reported_gross = ws_by_step.get("gross_income")
        if reported_gross is not None:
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

    if internet_fee_included_in_shelter_cents > 0:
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

    disposition: QCDisposition = (
        "HOLD_FOR_SUPERVISOR_REVIEW" if findings else "CLEARED_FOR_ISSUANCE"
    )
    return PreIssuanceQCReport(
        disposition=disposition,
        tolerance_threshold_cents=tolerance_cents,
        tolerance_citation=tolerance_cite,
        findings=findings,
    )
