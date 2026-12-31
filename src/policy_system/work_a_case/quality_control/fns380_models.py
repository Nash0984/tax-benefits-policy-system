from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.read_and_change_rules.policy_chat import enforce_no_ssn
from policy_system.stored_records.repository import PolicyRepositoryProtocol
from policy_system.work_a_case.quality_control.pre_issuance import (
    resolve_snap_qc_tolerance,
    run_pre_issuance_qc_check,
)

# Strictly restricted to the 7 SNAP 7 CFR Part 275 state/district jurisdictions in our 11-jurisdiction scope
# (phl -> PA 42; nyc -> NY 36; pr is explicitly blocked under 7 U.S.C. 2028 PAN block grant)
IN_SCOPE_SNAP_STATE_FIPS: dict[str, tuple[str, str, str]] = {
    "pa": ("PA", "42", "PENNSYLVANIA"),
    "phl": ("PA", "42", "PENNSYLVANIA"),
    "ny": ("NY", "36", "NEW YORK"),
    "nyc": ("NY", "36", "NEW YORK"),
    "ca": ("CA", "06", "CALIFORNIA"),
    "va": ("VA", "51", "VIRGINIA"),
    "dc": ("DC", "11", "DISTRICT OF COLUMBIA"),
    "nm": ("NM", "35", "NEW MEXICO"),
    "tx": ("TX", "48", "TEXAS"),
}

ALLOWED_STATE_POSTAL_CODES: frozenset[str] = frozenset(
    {"PA", "NY", "CA", "VA", "DC", "NM", "TX"}
)
ALLOWED_STATE_FIPS_CODES: frozenset[str] = frozenset(
    {"42", "36", "06", "51", "11", "35", "48"}
)
ALLOWED_REPORT_TYPES: frozenset[str] = frozenset({"QC_ACTIVE", "QC_NEGATIVE"})
ALLOWED_FINDING_TYPES: frozenset[str] = frozenset(
    {"overissuance", "underissuance", "no_error", "not_participating", ""}
)

# Section B Master-to-Extended person-indexed prefixes per SNAPQCS 380 Upload Guide v10.18
EXTENDED_PERSON_ELEMENT_PREFIXES: tuple[str, ...] = (
    "380.110",
    "380.111",
    "380.130",
    "380.151",
    "380.160",
    "380.161",
    "380.162",
    "380.163",
    "380.166",
    "380.170",
)

NARRATIVE_MULTI_INSTANCE_FIELDS: frozenset[str] = frozenset(
    {"380.SectionE", "380.SectionF", "245.V"}
)

# 22-Code FNS Handbook 310 Error Taxonomy (E01-E22) ported from caperAptReporting.service.ts
FNS_310_CITATIONS: dict[str, dict[str, str]] = {
    "E01": {"section": "FNS-380 110-112", "title": "Household Composition", "cfrReference": "7 CFR 273.1"},
    "E02": {"section": "FNS-380 160-162", "title": "Citizenship/Immigration", "cfrReference": "7 CFR 273.4"},
    "E03": {"section": "FNS-380 170-172", "title": "Work Registration", "cfrReference": "7 CFR 273.7"},
    "E04": {"section": "FNS-380 180", "title": "Student Eligibility", "cfrReference": "7 CFR 273.5"},
    "E05": {"section": "FNS-380 200", "title": "SSN Verification", "cfrReference": "7 CFR 273.6"},
    "E06": {"section": "FNS-380 190", "title": "Residency", "cfrReference": "7 CFR 273.3"},
    "E07": {"section": "FNS-380 211-213", "title": "Liquid Resources", "cfrReference": "7 CFR 273.8"},
    "E08": {"section": "FNS-380 222", "title": "Vehicle Resources", "cfrReference": "7 CFR 273.8(f)"},
    "E09": {"section": "Section 916", "title": "Transfer of Resources", "cfrReference": "7 CFR 273.8(h)"},
    "E10": {"section": "Section 913", "title": "Categorical Eligibility", "cfrReference": "7 CFR 273.2(j)"},
    "E11": {"section": "FNS-380 300s", "title": "Gross Income Error", "cfrReference": "7 CFR 273.9"},
    "E12": {"section": "FNS-380 321", "title": "Earned Income", "cfrReference": "7 CFR 273.9(b)"},
    "E13": {"section": "FNS-380 340s", "title": "Unearned Income", "cfrReference": "7 CFR 273.9(c)"},
    "E14": {"section": "FNS-380 343", "title": "Sponsor Deeming", "cfrReference": "7 CFR 273.4(c)"},
    "E15": {"section": "FNS-380 350", "title": "Net Income Error", "cfrReference": "7 CFR 273.9(d)"},
    "E16": {"section": "FNS-380 361", "title": "Earned Income Deduction", "cfrReference": "7 CFR 273.9(d)(1)"},
    "E17": {"section": "FNS-380 362", "title": "Standard Deduction", "cfrReference": "7 CFR 273.9(d)(1)"},
    "E18": {"section": "FNS-380 363", "title": "Shelter Deduction", "cfrReference": "7 CFR 273.9(d)(6)"},
    "E19": {"section": "FNS-380 364", "title": "Standard Utility Allowance", "cfrReference": "7 CFR 273.9(d)(6)(iii)"},
    "E20": {"section": "FNS-380 365", "title": "Medical Deduction", "cfrReference": "7 CFR 273.9(d)(3)"},
    "E21": {"section": "FNS-380 366", "title": "Dependent Care Deduction", "cfrReference": "7 CFR 273.9(d)(4)"},
    "E22": {"section": "FNS-380 727", "title": "Transitional Benefits", "cfrReference": "7 CFR 273.26"},
}


class FNS380ScopeBoundaryError(RuntimeError):
    """Raised when attempting direct official USDA SNAPQCS v10.18 upload serialization from Policy Navigator."""


class FNS380ValidationError(ValueError):
    def __init__(self, validation_errors: list[str], no_data: bool = False) -> None:
        self.validation_errors = list(validation_errors)
        self.no_data = no_data
        super().__init__(f"FNS-380-1 validation failed: {'; '.join(validation_errors)}")


class FNS380JurisdictionInapplicableError(ValueError):
    """Raised when FNS-380-1 Part 275 export is requested for Puerto Rico (PAN block grant)."""


class FNS380SectionBMember(BaseModel):
    row_idx: int = Field(..., ge=0, le=15)
    person_number: str
    age: int
    relationship_code: str = "01"
    work_registration_code: str = "01"


class FNS380ExtendedElementField(BaseModel):
    field_id: str
    row_idx: int | None = None
    value: str


class FNS380IncomeEntry(BaseModel):
    element_code: str
    fns310_error_code: str
    element_description: str
    income_category: str
    nature_code: str | None = None
    local_agency_amount_cents: int = 0
    corrected_amount_cents: int = 0
    is_discrepant: bool = False


class FNS380DataQuestion(BaseModel):
    question_code: str
    question_text: str
    local_agency_response: str | None = None
    corrected_response: str | None = None
    is_correct: bool | None = None


class FNS380DispositionClock(BaseModel):
    sample_month: str
    sample_month_end: date
    disposition_deadline_date: date
    completed_date: date | None = None
    days_overdue: int = 0
    is_overdue_115_day_clock: bool = False
    arbitration_window_days_remaining: int = 20
    citation: str = "7 CFR sec. 275.21(b)(2) & 7 CFR sec. 275.3(c)(4)(iii)"


class FNS380CaseReviewRecord(BaseModel):
    review_id: str
    agency_id: str = "pa_dhs"
    review_number: str
    sample_month: str
    federal_fiscal_year: int
    jurisdiction_code: str
    state_postal_code: str
    state_fips_code: str
    state_name: str
    project_area_code: str = "001"
    report_type: Literal["QC_ACTIVE", "QC_NEGATIVE"] = "QC_ACTIVE"
    case_id: int
    hoh_name: str | None = None
    household_size: int
    snap_result: str = "ELIGIBLE"
    contact_email: str | None = None
    original_caseworker_sub: str
    qc_reviewer_sub: str
    agency_gross_income_cents: int = 0
    corrected_gross_income_cents: int = 0
    agency_net_income_cents: int = 0
    corrected_net_income_cents: int = 0
    agency_allotment_cents: int = 0
    correct_allotment_cents: int = 0
    variance_cents: int = 0
    tolerance_cents: int = 5900
    error_amount_cents: int = 0
    finding_type: Literal["overissuance", "underissuance", "no_error", "not_participating", ""] = "no_error"
    is_payment_error: bool = False
    disposition_clock: FNS380DispositionClock
    section_b_members: list[FNS380SectionBMember] = Field(default_factory=list)
    extended_fields: list[FNS380ExtendedElementField] = Field(default_factory=list)
    income_entries: list[FNS380IncomeEntry] = Field(default_factory=list)
    data_questions: list[FNS380DataQuestion] = Field(default_factory=list)
    section_e_case_narrative: str | None = None
    section_f_worksheet_narrative: str | None = None


class FNS380XmlSubmissionResult(BaseModel):
    xml: str
    review_count: int
    payment_error_count: int
    state_postal_code: str
    state_fips_code: str
    federal_fiscal_year: int
    sample_month: str
    generated_at: str
    submission_receipt_id: str


class SNAPQCSV1018SanityIssue(BaseModel):
    code: str
    message: str


class SNAPQCSV1018ValidationReport(BaseModel):
    passed: bool
    case_type: str
    fiscal_year: int | None = None
    state_fips: str | None = None
    state_name: str | None = None
    review_count: int = 0
    issues: list[SNAPQCSV1018SanityIssue] = Field(default_factory=list)


def resolve_snap_qc_state_fips(jurisdiction_code: str) -> tuple[str, str, str]:
    """Resolves active 11-jurisdiction code to (state_postal, state_fips, state_name) or fails closed."""
    j_low = jurisdiction_code.strip().lower()
    if j_low == "pr":
        raise FNS380JurisdictionInapplicableError(
            "Puerto Rico ('pr') operates the consolidated Nutrition Assistance Program (PAN) "
            "block grant under 7 U.S.C. 2028 and is not subject to 7 CFR Part 275 FNS-380-1 SNAP QC export."
        )
    if j_low not in IN_SCOPE_SNAP_STATE_FIPS:
        raise FNS380ValidationError(
            [f"Jurisdiction '{jurisdiction_code}' is outside the 7 in-scope SNAP Part 275 states."]
        )
    return IN_SCOPE_SNAP_STATE_FIPS[j_low]


def compute_disposition_deadline(
    sample_month: str,
    completed_date: date | None = None,
    reference_today: date | None = None,
) -> FNS380DispositionClock:
    """
    Computes the 115-day federal SNAP QC disposition deadline after the end of sample_month
    under 7 CFR 275.21(b)(2), plus day-for-day arbitration window reduction under 7 CFR 275.3(c)(4)(iii).
    """
    m = re.match(r"^(\d{2})/(\d{4})$", sample_month.strip())
    if not m:
        raise FNS380ValidationError([f"sample_month must be MM/YYYY; got {sample_month!r}"])
    mm, yyyy = int(m.group(1)), int(m.group(2))
    if not 1 <= mm <= 12:
        raise FNS380ValidationError([f"sample_month month must be 01..12; got {sample_month!r}"])
    last_day = calendar.monthrange(yyyy, mm)[1]
    month_end = date(yyyy, mm, last_day)
    deadline = month_end + timedelta(days=115)
    check_dt = completed_date or reference_today or month_end
    overdue_days = max(0, (check_dt - deadline).days)
    return FNS380DispositionClock(
        sample_month=sample_month,
        sample_month_end=month_end,
        disposition_deadline_date=deadline,
        completed_date=completed_date,
        days_overdue=overdue_days,
        is_overdue_115_day_clock=(overdue_days > 0),
        arbitration_window_days_remaining=max(0, 20 - overdue_days),
    )


def infer_federal_fiscal_year(sample_month: str) -> int:
    m = re.match(r"^(\d{2})/(\d{4})$", sample_month.strip())
    if not m:
        raise FNS380ValidationError([f"sample_month must be MM/YYYY; got {sample_month!r}"])
    mm, yyyy = int(m.group(1)), int(m.group(2))
    if not 1 <= mm <= 12:
        raise FNS380ValidationError([f"sample_month month must be 01..12; got {sample_month!r}"])
    return yyyy + 1 if mm >= 10 else yyyy


def build_qc_case_review_from_evaluations(
    repo: PolicyRepositoryProtocol,
    review_id: str,
    review_number: str,
    sample_month: str,
    case_id: int,
    agency_members: list[PersonFact],
    agency_case: DwellingAndCaseFacts,
    qc_verified_members: list[PersonFact],
    qc_verified_case: DwellingAndCaseFacts,
    original_caseworker_sub: str,
    qc_reviewer_sub: str,
    agency_id: str = "pa_dhs",
    hoh_name: str | None = "Head of Household",
    contact_email: str | None = None,
    section_e_case_narrative: str | None = None,
    section_f_worksheet_narrative: str | None = None,
    completed_date: date | None = None,
) -> FNS380CaseReviewRecord:
    """
    Evaluates both agency-certified facts and QC-verified field-investigation facts inside
    the single unified MultiProgramEvaluator and compares integer-cent allotments against
    the bi-temporal snap_qc_error_tolerance_cents parameter ($59 FY2027).
    """
    if not re.match(r"^\d{6}$", review_number):
        raise FNS380ValidationError([f"SC010: review_number must be 6 digits; got {review_number!r}"])
    if qc_reviewer_sub == original_caseworker_sub:
        raise PermissionError(
            "SOD_VIOLATION_7_CFR_275_11: QC reviewer cannot review a SNAP determination they certified."
        )

    state_postal, state_fips, state_name = resolve_snap_qc_state_fips(qc_verified_case.jurisdiction)
    fy = infer_federal_fiscal_year(sample_month)

    # Scrub accidental SSNs from household contact email and Section E/F narratives (May 2026 FR update)
    for _field_label, text_val in (
        ("contact_email", contact_email),
        ("section_e_case_narrative", section_e_case_narrative),
        ("section_f_worksheet_narrative", section_f_worksheet_narrative),
    ):
        if text_val:
            enforce_no_ssn(text_val)

    evaluator = MultiProgramEvaluator(repo)
    agency_eval = evaluator.evaluate_all(agency_members, agency_case)
    qc_eval = evaluator.evaluate_all(qc_verified_members, qc_verified_case)

    agency_snap = next((r for r in agency_eval.results if r.program == "SNAP"), None)
    qc_snap = next((r for r in qc_eval.results if r.program == "SNAP"), None)
    if agency_snap is None or qc_snap is None:
        raise FNS380ValidationError(["SNAP evaluation unavailable for jurisdiction."])

    tolerance_cents, _tol_cite = resolve_snap_qc_tolerance(repo, qc_eval)

    ag_ws = {w.step: w.amount_cents for w in agency_snap.worksheet}
    qc_ws = {w.step: w.amount_cents for w in qc_snap.worksheet}

    agency_allot = agency_snap.monthly_amount_cents if agency_snap.status == "ELIGIBLE" else 0
    correct_allot = qc_snap.monthly_amount_cents if qc_snap.status == "ELIGIBLE" else 0
    variance_cents = abs(agency_allot - correct_allot)
    is_pay_err = variance_cents > tolerance_cents
    err_cents = variance_cents if is_pay_err else 0

    if agency_allot > correct_allot and variance_cents > 0:
        finding_type: Literal["overissuance", "underissuance", "no_error", "not_participating", ""] = (
            "overissuance" if is_pay_err else "no_error"
        )
    elif correct_allot > agency_allot and variance_cents > 0:
        finding_type = "underissuance" if is_pay_err else "no_error"
    else:
        finding_type = "no_error"

    ag_earned = sum((m.monthly_wages_cents or 0) for m in agency_members)
    qc_earned = sum((m.monthly_wages_cents or 0) for m in qc_verified_members)
    ag_unearned = sum((m.monthly_unearned_income_cents or 0) for m in agency_members)
    qc_unearned = sum((m.monthly_unearned_income_cents or 0) for m in qc_verified_members)

    income_entries: list[FNS380IncomeEntry] = [
        FNS380IncomeEntry(
            element_code="311",
            fns310_error_code="E12",
            element_description="Wages and Salaries",
            income_category="earned",
            nature_code="28" if ag_earned != qc_earned else None,
            local_agency_amount_cents=ag_earned,
            corrected_amount_cents=qc_earned,
            is_discrepant=(ag_earned != qc_earned),
        ),
        FNS380IncomeEntry(
            element_code="363",
            fns310_error_code="E18",
            element_description="Shelter Deduction",
            income_category="deduction",
            nature_code="35" if agency_case.monthly_rent_or_mortgage_cents != qc_verified_case.monthly_rent_or_mortgage_cents else None,
            local_agency_amount_cents=(agency_case.monthly_rent_or_mortgage_cents or 0),
            corrected_amount_cents=(qc_verified_case.monthly_rent_or_mortgage_cents or 0),
            is_discrepant=(
                agency_case.monthly_rent_or_mortgage_cents != qc_verified_case.monthly_rent_or_mortgage_cents
            ),
        ),
    ]
    if ag_unearned > 0 or qc_unearned > 0:
        income_entries.append(
            FNS380IncomeEntry(
                element_code="342",
                fns310_error_code="E13",
                element_description="Other Unearned Income",
                income_category="unearned",
                nature_code="30" if ag_unearned != qc_unearned else None,
                local_agency_amount_cents=ag_unearned,
                corrected_amount_cents=qc_unearned,
                is_discrepant=(ag_unearned != qc_unearned),
            )
        )

    pre_qc = run_pre_issuance_qc_check(
        repo=repo,
        evaluation=agency_eval,
        external_wage_match_cents=qc_earned,
    )
    data_questions = [
        FNS380DataQuestion(
            question_code="Q01_EXPEDITED",
            question_text="Expedited service screening completed accurately",
            local_agency_response="Y",
            corrected_response="Y",
            is_correct=True,
        ),
        FNS380DataQuestion(
            question_code="Q02_PRE_ISSUANCE_QC",
            question_text="Pre-issuance FNS-310 wage and shelter variance check",
            local_agency_response=pre_qc.disposition,
            corrected_response="HOLD_FOR_SUPERVISOR_REVIEW" if is_pay_err else pre_qc.disposition,
            is_correct=(not is_pay_err),
        ),
    ]

    sec_b: list[FNS380SectionBMember] = []
    ext_fields: list[FNS380ExtendedElementField] = []
    for idx, mem in enumerate(qc_verified_members[:16]):
        p_num = f"{idx + 1:02d}"
        sec_b.append(
            FNS380SectionBMember(
                row_idx=idx,
                person_number=p_num,
                age=(mem.age if mem.age is not None else 0),
                relationship_code="01" if mem.is_primary_applicant else "03",
                work_registration_code="01" if (mem.age is not None and 18 <= mem.age <= 59) else "02",
            )
        )
        ext_fields.append(
            FNS380ExtendedElementField(
                field_id="380.111R.PersonNumber",
                row_idx=idx,
                value=p_num,
            )
        )
        ext_fields.append(
            FNS380ExtendedElementField(
                field_id="380.170R.WorkRegCode",
                row_idx=idx,
                value="01" if (mem.age is not None and 18 <= mem.age <= 59) else "02",
            )
        )

    clock = compute_disposition_deadline(sample_month=sample_month, completed_date=completed_date)

    return FNS380CaseReviewRecord(
        review_id=review_id,
        agency_id=agency_id,
        review_number=review_number,
        sample_month=sample_month,
        federal_fiscal_year=fy,
        jurisdiction_code=qc_verified_case.jurisdiction,
        state_postal_code=state_postal,
        state_fips_code=state_fips,
        state_name=state_name,
        project_area_code="101" if qc_verified_case.jurisdiction in {"phl", "nyc"} else "001",
        report_type="QC_ACTIVE",
        case_id=case_id,
        hoh_name=hoh_name,
        household_size=len(qc_verified_members),
        snap_result=qc_snap.status,
        contact_email=contact_email,
        original_caseworker_sub=original_caseworker_sub,
        qc_reviewer_sub=qc_reviewer_sub,
        agency_gross_income_cents=ag_ws.get("gross_income", ag_earned + ag_unearned),
        corrected_gross_income_cents=qc_ws.get("gross_income", qc_earned + qc_unearned),
        agency_net_income_cents=ag_ws.get("net_income", 0),
        corrected_net_income_cents=qc_ws.get("net_income", 0),
        agency_allotment_cents=agency_allot,
        correct_allotment_cents=correct_allot,
        variance_cents=variance_cents,
        tolerance_cents=tolerance_cents,
        error_amount_cents=err_cents,
        finding_type=finding_type,
        is_payment_error=is_pay_err,
        disposition_clock=clock,
        section_b_members=sec_b,
        extended_fields=ext_fields,
        income_entries=income_entries,
        data_questions=data_questions,
        section_e_case_narrative=section_e_case_narrative,
        section_f_worksheet_narrative=section_f_worksheet_narrative,
    )


