from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.persistence.repository import PolicyRepositoryProtocol
from policy_system.rules.evaluator import MultiProgramEvaluation
from policy_system.rules.evaluator_models import ProrationMethod

PayFrequency = Literal["weekly", "biweekly", "semimonthly", "monthly"]
PayConversionMode = Literal["strict_jurisdiction", "federal_273_10_default"]
# NO_FLAGS_FOR_COMPLETED_CHECKS replaces CLEARED_FOR_ISSUANCE: a report with no findings only
# speaks for the checks it ran, and INCOMPLETE says a check could not run.
QCDisposition = Literal[
    "INCOMPLETE",
    "HOLD_FOR_SUPERVISOR_REVIEW",
    "NO_FLAGS_FOR_COMPLETED_CHECKS",
]



class PayConversionTrace(BaseModel):
    raw_pay_cents: int
    frequency: PayFrequency
    jurisdiction: str
    conversion_mode: PayConversionMode
    multiplier_ppm: int
    multiplier_bps: int
    multiplier_display: str
    monthly_converted_cents: int
    citation: str


class InitialProrationTrace(BaseModel):
    method: ProrationMethod = "standard_30_day"
    proration_denominator_days: int = 30
    full_monthly_allotment_cents: int
    application_day_of_month: int
    effective_day_30: int
    days_remaining: int
    prorated_issued_cents: int
    min_issuance_threshold_cents: int
    suppressed_under_minimum: bool
    citation: str


class ShelterSanitizationTrace(BaseModel):
    raw_rent_or_mortgage_cents: int
    excluded_internet_fee_cents: int
    countable_shelter_cents: int
    citation: str = "P.L. 119-21 sec. 10104 (7 U.S.C. sec. 2014(e)(6))"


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


def convert_pay_to_monthly_cents(
    raw_pay_cents: int,
    frequency: PayFrequency,
    repo: PolicyRepositoryProtocol | None = None,
    jurisdiction: str = "us",
    as_of_date: date = date(2026, 11, 27),
    conversion_mode: PayConversionMode = "strict_jurisdiction",
) -> PayConversionTrace:
    """
    Converts periodic gross pay into prospective monthly cents using exact integer ppm
    parameters resolved from the bi-temporal repository (zero hardcoded multipliers).
    Under ARCH-01, querying a non-federal jurisdiction in 'strict_jurisdiction' mode
    fails closed if only the federal 'us' row exists, unless the caller explicitly opts
    into conversion_mode='federal_273_10_default'.
    """
    if raw_pay_cents < 0:
        raise ValueError("raw_pay_cents must be non-negative.")

    active_repo = repo
    if active_repo is None:
        from policy_system.persistence.seed_repository import SeedSqlMemoryRepository

        active_repo = SeedSqlMemoryRepository()

    resolved = active_repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of_date,
        keys_and_dimensions=[("snap_pay_conversion_ppm", frequency)],
    )
    param = resolved.get(("snap_pay_conversion_ppm", frequency))
    if param is None:
        raise ValueError(
            f"No verified 'snap_pay_conversion_ppm' ({frequency}) parameter found for "
            f"'{jurisdiction}' on {as_of_date.isoformat()}."
        )

    if (
        jurisdiction != "us"
        and param.jurisdiction_code == "us"
        and conversion_mode == "strict_jurisdiction"
    ):
        raise ValueError(
            f"No jurisdiction-specific 'snap_pay_conversion_ppm' ({frequency}) row is seeded "
            f"for '{jurisdiction}' on {as_of_date.isoformat()} (ARCH-01 fail-closed). Pass "
            "conversion_mode='federal_273_10_default' to apply 7 CFR sec. 273.10(c)(2)(i) explicitly."
        )

    mult_ppm = param.value_int
    # Exact integer floor conversion in cents (zero floating point, preserves 7 CFR 273.10 math)
    monthly = (raw_pay_cents * mult_ppm) // 1_000_000
    dec_str = f"{mult_ppm / 1_000_000:.6f}".rstrip("0")
    if dec_str.endswith("."):
        dec_str += "0"

    return PayConversionTrace(
        raw_pay_cents=raw_pay_cents,
        frequency=frequency,
        jurisdiction=jurisdiction,
        conversion_mode=conversion_mode,
        multiplier_ppm=mult_ppm,
        multiplier_bps=mult_ppm // 100,
        multiplier_display=f"x{dec_str}",
        monthly_converted_cents=monthly,
        citation=param.citation,
    )


def prorate_initial_snap_allotment(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    full_monthly_allotment_cents: int,
    application_day_of_month: int,
    method: ProrationMethod = "standard_30_day",
) -> InitialProrationTrace:
    """
    Computes initial-month SNAP proration under 7 CFR sec. 273.10(a)(1)(ii) and (a)(1)(iii):
      1. standard_30_day: day 31 counts as day 30 and the month has 30 days.
         exact_calendar_month: the month of as_of_date has its real number of days.
      2. Multiplies the full allotment by the remaining days over the month length and rounds
         DOWN to a whole dollar.
      3. Issues $0 when the result is under the minimum (parameter-backed, $10).
    """
    if application_day_of_month < 1 or application_day_of_month > 31:
        raise ValueError("application_day_of_month must be between 1 and 31.")
    if full_monthly_allotment_cents < 0:
        raise ValueError("full_monthly_allotment_cents must be zero or more.")

    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of_date,
        keys_and_dimensions=[("snap_initial_proration_min_issuance_cents", "default")],
    )
    min_param = resolved.get(("snap_initial_proration_min_issuance_cents", "default"))
    if min_param is None:
        raise ValueError(
            f"No verified 'snap_initial_proration_min_issuance_cents' parameter found for "
            f"'{jurisdiction}' on {as_of_date.isoformat()}."
        )

    if method == "exact_calendar_month":
        denominator = monthrange(as_of_date.year, as_of_date.month)[1]
        if application_day_of_month > denominator:
            raise ValueError(
                f"Day {application_day_of_month} is not in {as_of_date.strftime('%B %Y')}."
            )
        eff_day = application_day_of_month
        days_remaining = denominator - eff_day + 1
    else:
        denominator = 30
        eff_day = min(30, application_day_of_month)
        days_remaining = 31 - eff_day
    if eff_day == 1:
        prorated_whole_cents = full_monthly_allotment_cents
    else:
        raw_prorated_cents = (full_monthly_allotment_cents * days_remaining) // denominator
        prorated_whole_cents = (raw_prorated_cents // 100) * 100

    min_cents = min_param.value_int
    issued = 0 if proration_is_zero(prorated_whole_cents, min_cents) else prorated_whole_cents

    return InitialProrationTrace(
        method=method,
        proration_denominator_days=denominator,
        full_monthly_allotment_cents=full_monthly_allotment_cents,
        application_day_of_month=application_day_of_month,
        effective_day_30=eff_day,
        days_remaining=days_remaining,
        prorated_issued_cents=issued,
        min_issuance_threshold_cents=min_cents,
        suppressed_under_minimum=(0 < prorated_whole_cents < min_cents),
        citation=min_param.citation,
    )


def proration_is_zero(prorated_whole_cents: int, min_cents: int) -> bool:
    return prorated_whole_cents < min_cents


def sanitize_shelter_deduction_expenses(
    rent_or_mortgage_cents: int,
    internet_fee_cents: int = 0,
) -> ShelterSanitizationTrace:
    """
    Excludes internet service connection fees from countable SNAP shelter expenses
    pursuant to P.L. 119-21 sec. 10104 (amending 7 U.S.C. sec. 2014(e)(6)).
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
    A check that cannot run (no SNAP result, no wage match, internet fee not verified) is listed
    in incomplete_reasons, and the report is INCOMPLETE instead of reading as cleared.
    """
    if external_wage_match_cents is not None and external_wage_match_cents < 0:
        raise ValueError("external_wage_match_cents must be zero or more.")
    if internet_fee_included_in_shelter_cents is not None and internet_fee_included_in_shelter_cents < 0:
        raise ValueError("internet_fee_included_in_shelter_cents must be zero or more.")
    tolerance_cents, tolerance_cite = resolve_snap_qc_tolerance(repo, evaluation)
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
                            f"7 CFR sec. 275.12(f), {tolerance_cite} "
                            "& FNS Handbook 310 Element 311"
                        ),
                        description=desc,
                        remediation=(
                            "Verify last 30 days of paystubs and reconcile periodic conversion "
                            "before authorizing SNAP benefits."
                        ),
                    )
                )

    if internet_fee_included_in_shelter_cents is None:
        incomplete_reasons.append(
            "The internet-fee amount was not verified; enter 0 if none was included."
        )
    else:
        checks_completed.append("shelter_internet_fee")
    if internet_fee_included_in_shelter_cents:
        net_desc = (
            "Reported shelter expenses include "
            f"${internet_fee_included_in_shelter_cents / 100:,.2f}/mo "
            "in internet service fees prohibited from SNAP excess shelter deductions under "
            "P.L. 119-21 sec. 10104."
        )
        findings.append(
            QCFinding(
                element_code="FNS-310-363",
                element_name="Shelter Deduction",
                severity="SUPERVISOR_HOLD",
                variance_cents=internet_fee_included_in_shelter_cents,
                citation=(
                    "P.L. 119-21 sec. 10104 (7 U.S.C. sec. 2014(e)(6)) "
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
