"""
Certification Lifecycle, Renewal Clocks & Mid-Year Change-Reporting Engine Across All 61 Jurisdictions:
  - SNAP Simplified Reporting (7 CFR sec. 273.12(a)(5)): exact 130% FPL mid-certification gross income
    reporting trigger, 10th-day-of-following-month reporting deadline, 6-month periodic interim report
    vs 12-month standard recertification vs 24-month Elderly/Disabled ESAP certification (7 CFR 273.10(f))
  - ABAWD 3-in-36-Month Clock & 80-Hour Drop Trigger (7 CFR secs. 273.12(a)(1)(vii) & 273.24; P.L. 119-21)
  - 54-Jurisdiction TANF Lifetime & Periodic Clock Burn Projection (12..60 months, unlimited in DC/VT,
    child-only safety-net continuation vs whole-family termination alerts)
  - Medicaid 12-Month Annual Renewal (42 CFR sec. 435.916) & Continuous Postpartum Protection Clock
    (42 U.S.C. sec. 1396a(e)(16): 12 months in 49 states+DC+VI vs 2 months / 60 days in Arkansas, with
    ACA Marketplace Special Enrollment Period transition warning before postpartum cliff)
  - CCDF 12-Month Minimum Continuity & 85% State Median Income Graduated Phaseout Protection
    (45 CFR sec. 98.21(a)-(b): minor wage gains below 85% SMI protected without mid-period termination)
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    resolve_scaled_smi_annual_cents,
)
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    compute_snap_mixed_status_and_sanction_budget,
    evaluate_maternal_and_healthcare_gates,
    evaluate_tanf_unit_and_time_limits,
    is_person_abawd_eligible_for_snap,
)
from policy_system.stored_records.repository import (
    PolicyRepositoryProtocol,
    ResolvedParameters,
)

TriggerSeverity = Literal[
    "MANDATORY_MID_PERIOD_REPORT_REQUIRED",
    "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED",
    "UPCOMING_INTERIM_OR_RENEWAL_DUE",
    "CLOCK_EXHAUSTION_OR_CLIFF_WARNING",
]


class ProgramLifecycleClock(BaseModel):
    program: str
    certification_track: str
    certification_period_months: int
    interim_report_month: int | None = None
    months_elapsed: int = 0
    months_remaining: int = 0
    next_interim_report_date: date | None = None
    next_recertification_date: date | None = None
    mid_period_income_trigger_monthly_cents: int | None = None
    current_countable_monthly_income_cents: int = 0
    trigger_status: TriggerSeverity
    report_due_date: date | None = None
    action_summary: str
    citation: str


class ChangeReportingAlert(BaseModel):
    alert_code: str
    program: str
    severity: TriggerSeverity
    due_date: date | None = None
    description: str
    citation: str


class CertificationLifecycleReport(BaseModel):
    jurisdiction: str
    as_of_date: date
    snap_is_esap_24_month: bool = False
    snap_130_fpl_trigger_monthly_cents: int = 0
    ccdf_85_smi_exit_monthly_cents: int = 0
    abawd_remaining_months_by_person: dict[str, int] = Field(default_factory=dict)
    tanf_remaining_lifetime_months: int | None = None
    postpartum_remaining_months_by_person: dict[str, int] = Field(default_factory=dict)
    program_clocks: list[ProgramLifecycleClock] = Field(default_factory=list)
    alerts: list[ChangeReportingAlert] = Field(default_factory=list)


OBBBA_MEDICAID_44_STATES: frozenset[str] = frozenset(
    {
        "ak", "ar", "az", "ca", "co", "ct", "dc", "de", "ga", "hi", "ia",
        "id", "il", "in", "ky", "la", "ma", "md", "me", "mi", "mn", "mo",
        "mt", "nc", "nd", "ne", "nh", "nj", "nm", "nv", "ny", "oh", "ok",
        "or", "pa", "ri", "sd", "tn", "ut", "va", "vt", "wa", "wi", "wv",
    }
)

OBBBA_EARLY_LAUNCH_DATES: dict[str, date] = {
    "ne": date(2026, 5, 1),
    "mt": date(2026, 7, 1),
    "ia": date(2026, 12, 1),
}

OBBBA_FLSA_MONTHLY_WAGE_EQUIVALENT_CENTS = 58_000  # 80 hrs * $7.25 FLSA minimum wage
OBBBA_REQUIRED_MONTHLY_HOURS = 80
OBBBA_CURE_PERIOD_DAYS = 30


def medicaid_obbba_effective_date(state_jur: str) -> date | None:
    if state_jur not in OBBBA_MEDICAID_44_STATES:
        return None
    return OBBBA_EARLY_LAUNCH_DATES.get(state_jur, date(2027, 1, 1))


def is_person_subject_to_obbba_medicaid_6_month_rules(
    person: PersonFact,
    household_members: list[PersonFact],
    *,
    state_jur: str,
    as_of_date: date,
) -> bool:
    """
    Evaluates P.L. 119-21 secs. 71107 & 71119 (42 U.S.C. sec. 1396a(e)(14)(L)):
    6-month redetermination and 80-hr / $580 FLSA community-engagement rules apply
    on/after the state effective date to non-exempt expansion / 1115 adults ages 19-64.
    """
    eff_dt = medicaid_obbba_effective_date(state_jur)
    if eff_dt is None or as_of_date < eff_dt:
        return False
    if person.age is None or not (19 <= person.age <= 64):
        return False
    if (
        person.is_pregnant
        or (person.months_postpartum is not None and person.was_enrolled_in_medicaid_during_pregnancy)
        or person.is_permanently_totally_disabled
        or person.is_elderly_or_disabled
        or person.is_medically_unfit_for_work
        or person.is_caring_for_incapacitated_person
        or person.in_substance_use_treatment
        or person.is_receiving_ui_or_applied
    ):
        return False
    has_child_under_14 = any(
        other.person_id != person.person_id and other.age is not None and other.age < 14
        for other in household_members
    )
    if has_child_under_14:
        return False
    return True


def person_meets_obbba_community_engagement(
    person: PersonFact,
    *,
    electronic_monthly_wages_cents: int | None = None,
) -> bool:
    if person.is_higher_ed_half_time_or_more:
        return True
    hrs = person.monthly_work_or_training_hours
    if hrs is None and person.weekly_paid_work_hours is not None:
        hrs = person.weekly_paid_work_hours * 4
    if hrs is not None and hrs >= OBBBA_REQUIRED_MONTHLY_HOURS:
        return True
    best_wages = max(person.monthly_wages_cents or 0, electronic_monthly_wages_cents or 0)
    return best_wages >= OBBBA_FLSA_MONTHLY_WAGE_EQUIVALENT_CENTS


def _add_months(base_date: date, months: int) -> date:
    total_m = (base_date.year * 12 + (base_date.month - 1)) + max(0, months)
    yr = total_m // 12
    mo = (total_m % 12) + 1
    last_day = calendar.monthrange(yr, mo)[1]
    return date(yr, mo, min(base_date.day, last_day))


def _following_month_day(base_date: date, target_day: int) -> date:
    nxt = _add_months(date(base_date.year, base_date.month, 1), 1)
    last_day = calendar.monthrange(nxt.year, nxt.month)[1]
    return date(nxt.year, nxt.month, min(max(1, target_day), last_day))


def _resolve_with_us(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    specs: list[tuple[str, str]],
) -> ResolvedParameters:
    res = ResolvedParameters(
        repo.resolve_parameters(jurisdiction, as_of_date, specs), jurisdiction=jurisdiction, as_of=as_of_date
    )
    missing = [sp for sp in specs if sp not in res]
    if missing and jurisdiction != "us":
        res.update({k: v for k, v in repo.resolve_parameters("us", as_of_date, missing).items() if k not in res})
    return res


def evaluate_certification_lifecycle_and_reporting(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    *,
    evaluation: MultiProgramEvaluation | None = None,
) -> CertificationLifecycleReport:
    """
    Computes statutory certification periods, 6-month interim reports, 10th-of-following-month
    mid-period change-reporting triggers, ABAWD & TANF remaining-month clocks, Medicaid 12-month
    renewal & postpartum transition alerts, and CCDF 85% SMI continuity protections.
    """
    ev = evaluation if evaluation is not None else MultiProgramEvaluator(repo).evaluate_all(members, case)
    _ = ev
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}
    snap_ids = list(units.snap_member_ids) or [m.person_id for m in members]
    chain = repo.jurisdiction_chain(case.jurisdiction)
    state_jur = next((c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}), case.jurisdiction)

    res = _resolve_with_us(
        repo,
        state_jur,
        case.as_of_date,
        [
            ("snap_simplified_reporting_fpl_bps", "default"),
            ("snap_change_report_day_of_following_month", "default"),
            ("snap_standard_cert_months", "default"),
            ("snap_interim_report_months", "default"),
            ("snap_esap_elderly_disabled_cert_months", "default"),
            ("snap_abawd_monthly_hours_min", "default"),
            ("snap_abawd_max_countable_months_in_36", "default"),
            ("snap_abawd_age_min", "default"),
            ("snap_abawd_age_max", "default"),
            ("snap_abawd_dependent_child_max_age", "default"),
            ("medicaid_annual_renewal_months", "default"),
            ("medicaid_postpartum_months", "default"),
            ("ccdf_min_eligibility_months", "default"),
            ("ccdf_graduated_phaseout_smi_bps", "default"),
        ],
    )

    sr_bps = res[("snap_simplified_reporting_fpl_bps", "default")].value_int if ("snap_simplified_reporting_fpl_bps", "default") in res else 13_000
    rep_day = res[("snap_change_report_day_of_following_month", "default")].value_int if ("snap_change_report_day_of_following_month", "default") in res else 10
    std_cert_m = res[("snap_standard_cert_months", "default")].value_int if ("snap_standard_cert_months", "default") in res else 12
    interim_m = res[("snap_interim_report_months", "default")].value_int if ("snap_interim_report_months", "default") in res else 6
    esap_m = res[("snap_esap_elderly_disabled_cert_months", "default")].value_int if ("snap_esap_elderly_disabled_cert_months", "default") in res else 24
    abawd_hrs = res[("snap_abawd_monthly_hours_min", "default")].value_int if ("snap_abawd_monthly_hours_min", "default") in res else 80
    abawd_max = res[("snap_abawd_max_countable_months_in_36", "default")].value_int if ("snap_abawd_max_countable_months_in_36", "default") in res else 3
    abawd_amin = res[("snap_abawd_age_min", "default")].value_int if ("snap_abawd_age_min", "default") in res else 18
    abawd_amax = res[("snap_abawd_age_max", "default")].value_int if ("snap_abawd_age_max", "default") in res else 64
    abawd_kmax = res[("snap_abawd_dependent_child_max_age", "default")].value_int if ("snap_abawd_dependent_child_max_age", "default") in res else 13
    med_ren_m = res[("medicaid_annual_renewal_months", "default")].value_int if ("medicaid_annual_renewal_months", "default") in res else 12
    pp_mos = res[("medicaid_postpartum_months", "default")].value_int if ("medicaid_postpartum_months", "default") in res else 12
    ccdf_min_m = res[("ccdf_min_eligibility_months", "default")].value_int if ("ccdf_min_eligibility_months", "default") in res else 12
    ccdf_smi_bps = res[("ccdf_graduated_phaseout_smi_bps", "default")].value_int if ("ccdf_graduated_phaseout_smi_bps", "default") in res else 8_500

    cert_start = case.certification_start_date or case.as_of_date
    elapsed_m = max(0, case.months_into_certification)
    due_next_mo = _following_month_day(case.as_of_date, rep_day)

    clocks: list[ProgramLifecycleClock] = []
    alerts: list[ChangeReportingAlert] = []

    # 1. SNAP Simplified Reporting, ESAP 24-Month Track & ABAWD Clock
    snap_nf = compute_snap_mixed_status_and_sanction_budget(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [by_id[i] for i in snap_ids],
        members,
        verified_rent_cents=max(0, case.monthly_rent_or_mortgage_cents or 0),
        abawd_geographic_waiver_active=case.abawd_geographic_waiver_active,
    )
    eff_snap_sz = max(1, snap_nf.effective_snap_household_size or len(snap_ids))
    fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(repo, case.jurisdiction, case.as_of_date, eff_snap_sz)
    if fpl_err or fpl_100 is None:
        fpl_100, _, _ = resolve_scaled_fpl_monthly_cents(repo, "us", case.as_of_date, eff_snap_sz)
    snap_fpl = fpl_100 or 130_500
    snap_130_trigger = (snap_fpl * sr_bps) // 10_000
    snap_curr_gross = snap_nf.countable_wages_cents + snap_nf.countable_unearned_cents

    elig_snap_members = [by_id[i] for i in snap_nf.eligible_snap_member_ids] or [by_id[i] for i in snap_ids]
    adults_in_snap = [m for m in elig_snap_members if m.age is None or m.age >= 18]
    all_adults_ed = bool(adults_in_snap) and all(
        m.is_elderly_or_disabled or m.is_permanently_totally_disabled or ((m.age or 0) >= 60)
        for m in adults_in_snap
    )
    is_esap_24 = all_adults_ed and snap_nf.countable_wages_cents == 0
    snap_cert_len = esap_m if is_esap_24 else std_cert_m
    snap_interim_mo = None if is_esap_24 else interim_m
    snap_rem_m = max(0, snap_cert_len - elapsed_m)

    prior_cert = case.prior_certified_monthly_gross_cents
    crossed_130 = snap_curr_gross > snap_130_trigger and (prior_cert is None or prior_cert <= snap_130_trigger)
    interim_due_now = snap_interim_mo is not None and elapsed_m in {snap_interim_mo - 1, snap_interim_mo}

    if crossed_130:
        snap_sev: TriggerSeverity = "MANDATORY_MID_PERIOD_REPORT_REQUIRED"
        snap_due: date | None = due_next_mo
        snap_msg = (
            f"Monthly gross income (${snap_curr_gross / 100:,.2f}) exceeds the 130% FPL Simplified Reporting "
            f"threshold (${snap_130_trigger / 100:,.2f}); must report by {due_next_mo.isoformat()} (day {rep_day} of following month)."
        )
        alerts.append(
            ChangeReportingAlert(
                alert_code="SNAP_130_FPL_SIMPLIFIED_REPORT_TRIGGER",
                program="SNAP",
                severity="MANDATORY_MID_PERIOD_REPORT_REQUIRED",
                due_date=due_next_mo,
                description=snap_msg,
                citation="7 CFR sec. 273.12(a)(5)(v)",
            )
        )
    elif interim_due_now:
        snap_sev = "UPCOMING_INTERIM_OR_RENEWAL_DUE"
        snap_due = _add_months(cert_start, snap_interim_mo or 6)
        snap_msg = f"6-month SNAP Periodic / Semi-Annual Report (SAR) is due at month {snap_interim_mo}."
        alerts.append(
            ChangeReportingAlert(
                alert_code="SNAP_6_MONTH_PERIODIC_INTERIM_REPORT_DUE",
                program="SNAP",
                severity="UPCOMING_INTERIM_OR_RENEWAL_DUE",
                due_date=snap_due,
                description=snap_msg,
                citation="7 CFR sec. 273.12(a)(5)(iii)",
            )
        )
    else:
        snap_sev = "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED"
        snap_due = None
        snap_msg = (
            f"Protected under SNAP {'24-month ESAP' if is_esap_24 else 'Simplified Reporting'}: "
            f"income (${snap_curr_gross / 100:,.2f}) is at or below 130% FPL (${snap_130_trigger / 100:,.2f}); "
            "no mid-period income report required."
        )

    clocks.append(
        ProgramLifecycleClock(
            program="SNAP",
            certification_track="ESAP_24_MONTH_ELDERLY_DISABLED" if is_esap_24 else "SIMPLIFIED_REPORTING_12_MONTH",
            certification_period_months=snap_cert_len,
            interim_report_month=snap_interim_mo,
            months_elapsed=elapsed_m,
            months_remaining=snap_rem_m,
            next_interim_report_date=_add_months(cert_start, snap_interim_mo) if snap_interim_mo is not None else None,
            next_recertification_date=_add_months(cert_start, snap_cert_len),
            mid_period_income_trigger_monthly_cents=snap_130_trigger,
            current_countable_monthly_income_cents=snap_curr_gross,
            trigger_status=snap_sev,
            report_due_date=snap_due,
            action_summary=snap_msg,
            citation="7 CFR secs. 273.10(f) & 273.12(a)(5)",
        )
    )

    # ABAWD per-person 80-hour drop & 3-in-36-month clock burn check
    abawd_rem_map: dict[str, int] = {}
    snap_unit_list = [by_id[i] for i in snap_ids]
    for m in snap_unit_list:
        if (
            not case.abawd_geographic_waiver_active
            and m.age is not None
            and abawd_amin <= m.age <= abawd_amax
            and not (
                m.is_pregnant
                or m.is_permanently_totally_disabled
                or m.is_elderly_or_disabled
                or m.is_medically_unfit_for_work
                or m.is_caring_for_incapacitated_person
                or m.is_receiving_ui_or_applied
                or m.in_substance_use_treatment
                or any(o.person_id != m.person_id and o.age is not None and o.age <= abawd_kmax for o in snap_unit_list)
            )
        ):
            eff_hrs = m.monthly_work_or_training_hours
            if eff_hrs is None and m.weekly_paid_work_hours is not None:
                eff_hrs = m.weekly_paid_work_hours * 4
            rem_ab = max(0, abawd_max - m.abawd_countable_months_used_in_36)
            abawd_rem_map[m.person_id] = rem_ab
            ab_ok, _ = is_person_abawd_eligible_for_snap(
                m,
                snap_unit_list,
                abawd_geographic_waiver_active=case.abawd_geographic_waiver_active,
                min_age=abawd_amin,
                max_age=abawd_amax,
                dependent_child_max_age=abawd_kmax,
                min_monthly_hours=abawd_hrs,
                max_countable_months=abawd_max,
            )
            if (eff_hrs is not None and eff_hrs < abawd_hrs) and (m.monthly_wages_cents or 0) < 58_000:
                alerts.append(
                    ChangeReportingAlert(
                        alert_code="SNAP_ABAWD_BELOW_80_HOURS_REPORT_AND_CLOCK_BURN",
                        program="SNAP",
                        severity="MANDATORY_MID_PERIOD_REPORT_REQUIRED" if ab_ok else "CLOCK_EXHAUSTION_OR_CLIFF_WARNING",
                        due_date=due_next_mo,
                        description=(
                            f"Member {m.person_id} work/training hours ({eff_hrs or 0}/mo) are below the {abawd_hrs}-hour "
                            f"ABAWD threshold ({rem_ab}/{abawd_max} countable months remaining in 36-month window)."
                        ),
                        citation="7 CFR secs. 273.12(a)(1)(vii) & 273.24",
                    )
                )

    # 2. TANF Adult Lifetime / Periodic Clock Burn Projection
    tanf_nf = evaluate_tanf_unit_and_time_limits(repo, case.jurisdiction, case.as_of_date, snap_unit_list)
    if any((m.age is not None and m.age < 18) or m.is_pregnant for m in members):
        t_rem = tanf_nf.remaining_lifetime_months
        if tanf_nf.lifetime_limit_months == 0:
            t_sev: TriggerSeverity = "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED"
            t_msg = f"{state_jur.upper()} imposes no adult TANF lifetime month cutoff."
        elif t_rem is not None and t_rem <= 3:
            t_sev = "CLOCK_EXHAUSTION_OR_CLIFF_WARNING"
            cont_note = (
                "transitions to child-only safety-net grant"
                if tanf_nf.is_child_only_unit or state_jur in {"ca", "ny", "or", "az", "in"}
                else "terminates whole-family assistance grant absent a 20% hardship/DV waiver"
            )
            t_msg = f"Adult TANF clock has {t_rem} of {tanf_nf.lifetime_limit_months} months left ({state_jur.upper()} {cont_note})."
            alerts.append(
                ChangeReportingAlert(
                    alert_code="TANF_LIFETIME_CLOCK_NEAR_OR_AT_LIMIT",
                    program="TANF",
                    severity="CLOCK_EXHAUSTION_OR_CLIFF_WARNING",
                    due_date=_add_months(case.as_of_date, max(0, t_rem)),
                    description=t_msg,
                    citation=tanf_nf.citations[0] if tanf_nf.citations else "42 U.S.C. sec. 608(a)(7)",
                )
            )
        else:
            t_sev = "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED"
            t_msg = f"{t_rem} of {tanf_nf.lifetime_limit_months} state TANF lifetime months remaining."
        clocks.append(
            ProgramLifecycleClock(
                program="TANF",
                certification_track="STATE_TANF_TIME_LIMIT_AND_SEMI_ANNUAL_REVIEW",
                certification_period_months=12,
                interim_report_month=6,
                months_elapsed=elapsed_m,
                months_remaining=t_rem if t_rem is not None else 12,
                next_interim_report_date=_add_months(cert_start, 6),
                next_recertification_date=_add_months(cert_start, 12),
                current_countable_monthly_income_cents=snap_curr_gross,
                trigger_status=t_sev,
                action_summary=t_msg,
                citation=tanf_nf.citations[0] if tanf_nf.citations else "42 U.S.C. sec. 608(a)(7)",
            )
        )

    # 3. Medicaid 12-Month Renewal & Continuous Postpartum Protection Clock
    maternal_nf = evaluate_maternal_and_healthcare_gates(repo, case.jurisdiction, case.as_of_date, members)
    pp_rem_map: dict[str, int] = {}
    for m in members:
        if m.months_postpartum is not None and m.was_enrolled_in_medicaid_during_pregnancy:
            rem_pp = max(0, pp_mos - m.months_postpartum)
            pp_rem_map[m.person_id] = rem_pp
            if rem_pp <= 2:
                alerts.append(
                    ChangeReportingAlert(
                        alert_code="MEDICAID_POSTPARTUM_PROTECTION_EXPIRING_SEP_TRANSITION",
                        program="Medicaid",
                        severity="CLOCK_EXHAUSTION_OR_CLIFF_WARNING",
                        due_date=_add_months(case.as_of_date, rem_pp),
                        description=(
                            f"Member {m.person_id} has {rem_pp} month(s) remaining in {state_jur.upper()}'s "
                            f"{pp_mos}-month postpartum Medicaid window; initiate ex parte MAGI review and "
                            "60-day ACA Marketplace Special Enrollment Period transition check."
                        ),
                        citation="42 U.S.C. sec. 1396a(e)(16) & 45 CFR sec. 155.420(d)(1)",
                    )
                )

    obbba_adults = [
        m
        for m in members
        if is_person_subject_to_obbba_medicaid_6_month_rules(
            m,
            members,
            state_jur=state_jur,
            as_of_date=case.as_of_date,
        )
    ]
    non_magi_abd_only = bool(members) and all(
        m.is_elderly_or_disabled or m.is_permanently_totally_disabled or ((m.age or 0) >= 65)
        for m in members
    )
    is_obbba_6_mo = bool(obbba_adults) and not maternal_nf.postpartum_continuous_protected
    eff_med_months = (
        pp_mos
        if maternal_nf.postpartum_continuous_protected
        else (6 if is_obbba_6_mo else med_ren_m)
    )
    med_rem = max(0, eff_med_months - elapsed_m)

    obbba_cure_triggered = False
    for m in obbba_adults:
        if not person_meets_obbba_community_engagement(
            m,
            electronic_monthly_wages_cents=case.electronic_wage_match_monthly_cents,
        ):
            obbba_cure_triggered = True
            cure_due = date.fromordinal(case.as_of_date.toordinal() + OBBBA_CURE_PERIOD_DAYS)
            alerts.append(
                ChangeReportingAlert(
                    alert_code="MEDICAID_OBBBA_COMMUNITY_ENGAGEMENT_30_DAY_CURE",
                    program="Medicaid",
                    severity="MANDATORY_MID_PERIOD_REPORT_REQUIRED",
                    due_date=cure_due,
                    description=(
                        f"Member {m.person_id} is subject to {state_jur.upper()} 6-month expansion Medicaid "
                        f"redetermination and is below 80 hours/mo ($580.00/mo FLSA wage equivalent); "
                        f"30-calendar-day cure window runs through {cure_due.isoformat()} with continued coverage."
                    ),
                    citation="42 U.S.C. sec. 1396a(e)(14)(L) & P.L. 119-21 secs. 71107, 71119",
                )
            )

    if maternal_nf.postpartum_continuous_protected:
        med_track = f"CONTINUOUS_POSTPARTUM_{pp_mos}_MONTH_PROTECTED"
        med_summary = f"Protected under {pp_mos}-month continuous postpartum Medicaid regardless of mid-period wage gains."
        med_cite = "42 U.S.C. sec. 1396a(e)(16)"
    elif is_obbba_6_mo:
        med_track = "OBBBA_EXPANSION_6_MONTH_EX_PARTE_REDETERMINATION"
        med_summary = (
            f"{state_jur.upper()} 6-month expansion adult redetermination active under P.L. 119-21 secs. 71107 & 71119 "
            "(attempt ex parte wage/80-hour match first; 30-day cure period required before disenrollment)."
        )
        med_cite = "42 U.S.C. sec. 1396a(e)(14)(L) & 42 CFR sec. 435.916(a)(2)"
    elif non_magi_abd_only:
        med_track = "NON_MAGI_ABD_12_MONTH_EX_PARTE_RENEWAL"
        med_summary = (
            "12-month Non-MAGI Aged, Blind, and Disabled renewal; attempt categorical SSI/SSA and AVS "
            "electronic asset ex parte renewal under 42 CFR sec. 435.916(b) before mailing renewal forms."
        )
        med_cite = "42 CFR sec. 435.916(b)"
    else:
        med_track = "MAGI_12_MONTH_EX_PARTE_RENEWAL"
        med_summary = (
            "12-month ex parte renewal track (children, pregnant/caretaker, or pre-2027 baseline); "
            "attempt individual-level electronic renewal under 42 CFR sec. 435.916(a)(2) before sending pre-populated forms."
        )
        med_cite = "42 CFR sec. 435.916(a)(1)-(2) (91 FR 33348)"

    med_trig: TriggerSeverity = (
        "MANDATORY_MID_PERIOD_REPORT_REQUIRED"
        if obbba_cure_triggered
        else (
            "CLOCK_EXHAUSTION_OR_CLIFF_WARNING"
            if any(v <= 2 for v in pp_rem_map.values())
            else (
                "UPCOMING_INTERIM_OR_RENEWAL_DUE"
                if med_rem <= 1
                else "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED"
            )
        )
    )

    clocks.append(
        ProgramLifecycleClock(
            program="Medicaid",
            certification_track=med_track,
            certification_period_months=eff_med_months,
            interim_report_month=None,
            months_elapsed=elapsed_m,
            months_remaining=min(pp_rem_map.values()) if pp_rem_map and maternal_nf.postpartum_continuous_protected else med_rem,
            next_recertification_date=_add_months(cert_start, eff_med_months),
            current_countable_monthly_income_cents=sum(
                (by_id[i].monthly_wages_cents or 0) + (by_id[i].monthly_unearned_income_cents or 0)
                for i in (units.magi_member_ids or snap_ids)
            ),
            trigger_status=med_trig,
            report_due_date=(
                date.fromordinal(case.as_of_date.toordinal() + OBBBA_CURE_PERIOD_DAYS)
                if obbba_cure_triggered
                else None
            ),
            action_summary=med_summary,
            citation=med_cite,
        )
    )

    # 4. CCDF 12-Month Minimum Eligibility & 85% SMI Graduated Phaseout Protection (45 CFR sec. 98.21)
    smi_yr, _, smi_err = resolve_scaled_smi_annual_cents(repo, case.jurisdiction, case.as_of_date, max(1, len(snap_ids)))
    if smi_err or smi_yr is None:
        smi_yr, _, _ = resolve_scaled_smi_annual_cents(repo, "us", case.as_of_date, max(1, len(snap_ids)))
    ccdf_85_smi_mo = (((smi_yr or 10_000_000) * ccdf_smi_bps) // 10_000) // 12
    has_ccdf_kid = any(
        m.age is not None and (m.age < 13 or (m.age < 19 and (m.is_elderly_or_disabled or m.is_permanently_totally_disabled)))
        for m in members
    )
    if has_ccdf_kid:
        fam_gross_mo = sum((by_id[i].monthly_wages_cents or 0) + (by_id[i].monthly_unearned_income_cents or 0) for i in snap_ids)
        exceeds_85_smi = fam_gross_mo > ccdf_85_smi_mo
        if exceeds_85_smi:
            ccdf_sev: TriggerSeverity = "MANDATORY_MID_PERIOD_REPORT_REQUIRED"
            ccdf_due: date | None = due_next_mo
            ccdf_msg = (
                f"Family monthly income (${fam_gross_mo / 100:,.2f}) exceeds the 85% State Median Income "
                f"federal CCDF ceiling (${ccdf_85_smi_mo / 100:,.2f}); mandatory mid-period report required."
            )
            alerts.append(
                ChangeReportingAlert(
                    alert_code="CCDF_EXCEEDS_85_SMI_FEDERAL_CEILING",
                    program="Child Care Assistance (CCDF)",
                    severity="MANDATORY_MID_PERIOD_REPORT_REQUIRED",
                    due_date=due_next_mo,
                    description=ccdf_msg,
                    citation="45 CFR sec. 98.21(b)(1)",
                )
            )
        else:
            ccdf_sev = "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED"
            ccdf_due = None
            ccdf_msg = (
                f"Protected for full {ccdf_min_m}-month CCDF period under 45 CFR sec. 98.21(a)-(b): "
                f"family income (${fam_gross_mo / 100:,.2f}) remains at or below 85% SMI (${ccdf_85_smi_mo / 100:,.2f})."
            )
        clocks.append(
            ProgramLifecycleClock(
                program="Child Care Assistance (CCDF)",
                certification_track="CCDF_12_MONTH_CONTINUITY_85_SMI_SHIELD",
                certification_period_months=ccdf_min_m,
                interim_report_month=None,
                months_elapsed=elapsed_m,
                months_remaining=max(0, ccdf_min_m - elapsed_m),
                next_recertification_date=_add_months(cert_start, ccdf_min_m),
                mid_period_income_trigger_monthly_cents=ccdf_85_smi_mo,
                current_countable_monthly_income_cents=fam_gross_mo,
                trigger_status=ccdf_sev,
                report_due_date=ccdf_due,
                action_summary=ccdf_msg,
                citation="45 CFR sec. 98.21(a)-(b)",
            )
        )

    return CertificationLifecycleReport(
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date,
        snap_is_esap_24_month=is_esap_24,
        snap_130_fpl_trigger_monthly_cents=snap_130_trigger,
        ccdf_85_smi_exit_monthly_cents=ccdf_85_smi_mo,
        abawd_remaining_months_by_person=abawd_rem_map,
        tanf_remaining_lifetime_months=tanf_nf.remaining_lifetime_months,
        postpartum_remaining_months_by_person=pp_rem_map,
        program_clocks=clocks,
        alerts=alerts,
    )
