"""
Non-Financial Categorical Eligibility, Mixed-Status Household Budgeting, Maternal/Postpartum
Continuity, and Raw Vehicle/Financial Account Resource Compilers Across All 61 Jurisdictions:
  - Layer 1: PRWORA 8 U.S.C. secs. 1611-1613 & 1641 5-year waiting bar, 40-quarter / military / LPR child
    exemptions, 7 CFR sec. 273.11(c)(1)-(3) mixed-status pro-rata vs IPV/sanctioned full-attribution SNAP
    budgeting, 7 CFR sec. 273.5(b) higher-education student exemptions, 7 CFR sec. 273.24 & P.L. 119-21
    ABAWD 3-in-36-month clock & 80-hr/mo compliance, and 54-jurisdiction TANF lifetime/periodic clocks.
  - Layer 2: 42 CFR sec. 435.603(b) unborn-child MAGI sizing, 38-state ICHIA children & 32-state ICHIA
    pregnant waivers, 25-state CHIP From-Conception-to-End-of-Pregnancy (FCEP) unborn-child pathway,
    49-state+DC 12-month postpartum Medicaid continuity (AR 2-month boundary), and 7 CFR sec. 246.7(c) WIC.
  - Layer 3: Raw VehicleAsset & FinancialAccountAsset -> program- and state-specific countable resources
    across SNAP (BBCE vs 7 CFR sec. 273.8(f) $4,650 FMV / equity / state TANF substitution), SSI (20 CFR
    secs. 416.1218, 416.1230, 416.1231, ABLE $100k), TANF, MSP, Part D LIS ($1,500/$3,000 burial),
    Section 8 HOTMA (24 CFR secs. 5.609(a)(2) & 5.618), CCDF ($1M), and 26 U.S.C. sec. 6409 refund shields.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.asset_resources import (
    AccountCategory,
    CompiledResourceLedger,
    FinancialAccountAsset,
    VehicleAsset,
    VehicleExemptUse,
    _resolve_params_with_us,
    compile_program_countable_resources,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class SnapMixedStatusBudget(BaseModel):
    """
    7 CFR sec. 273.11(c) & (d) SNAP household composition and pro-rata attribution result:
      - `eligible_snap_member_ids`: members counted in SNAP household size N_elig
      - `sanctioned_full_count_ids`: IPV/work-sanctioned members (0 in size, 100% income/expenses counted)
      - `prorated_ineligible_ids`: ineligible non-citizens & ABAWD time-expired members (0 in size,
        N_elig / (N_elig + N_prorated) pro-rata share of income and billed shelter/care deductions counted)
      - `excluded_student_ids`: ineligible higher-ed students under 7 CFR 273.5/273.11(d) (0 in size, 0% counted)
    """

    eligible_snap_member_ids: list[str] = Field(default_factory=list)
    sanctioned_full_count_ids: list[str] = Field(default_factory=list)
    prorated_ineligible_ids: list[str] = Field(default_factory=list)
    excluded_student_ids: list[str] = Field(default_factory=list)
    effective_snap_household_size: int = 0
    proration_numerator: int = 1
    proration_denominator: int = 1
    countable_wages_cents: int = 0
    countable_unearned_cents: int = 0
    countable_rent_cents: int = 0
    countable_dependent_care_cents: int = 0
    countable_medical_cents: int = 0
    countable_child_support_cents: int = 0
    ineligibility_reasons_by_person: dict[str, str] = Field(default_factory=dict)
    citations: list[str] = Field(default_factory=list)


class TanfNonFinancialUnitSummary(BaseModel):
    """State TANF assistance-unit sizing after adult time-limit clocks and non-citizen exclusions."""

    eligible_adult_ids: list[str] = Field(default_factory=list)
    eligible_child_ids: list[str] = Field(default_factory=list)
    timed_out_adult_ids: list[str] = Field(default_factory=list)
    ineligible_noncitizen_ids: list[str] = Field(default_factory=list)
    is_child_only_unit: bool = False
    unit_eligible_for_tanf: bool = False
    effective_assistance_unit_size: int = 0
    lifetime_limit_months: int = 60
    periodic_limit_months: int = 60
    remaining_lifetime_months: int | None = None
    denial_reason: str | None = None
    citations: list[str] = Field(default_factory=list)


class MaternalAndHealthcareNonFinancialSummary(BaseModel):
    """Medicaid, CHIP (including 25-state FCEP unborn-child pathway), Postpartum, and WIC gates."""

    has_medicaid_eligible_member: bool = True
    postpartum_continuous_protected: bool = False
    postpartum_protection_months: int = 12
    fcep_unborn_chip_active: bool = False
    fcep_unborn_chip_magi_bps: int = 0
    emergency_medicaid_only: bool = False
    eligible_chip_or_fcep_count: int = 0
    wic_categorical_member_count: int = 0
    wic_unborn_addition_count: int = 0
    notes: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)



def _qualified_months(person: PersonFact) -> int | None:
    if person.months_in_qualified_status is not None:
        return person.months_in_qualified_status
    if person.years_in_qualified_status is not None:
        return person.years_in_qualified_status * 12
    return None


def is_person_immigrant_eligible_for_snap(
    person: PersonFact,
    five_year_bar_months: int = 60,
) -> tuple[bool, str]:
    """
    Evaluates 7 U.S.C. sec. 2015(f), 8 U.S.C. secs. 1612-1613, and 7 CFR sec. 273.4 SNAP citizenship
    and qualified non-citizen rules (including LPR child <18, 40-quarter, military, disability, and
    humanitarian/COFA exemptions).
    """
    status = person.immigration_status or "citizen_or_national"
    if status == "citizen_or_national":
        return True, "U.S. citizen or national (7 CFR sec. 273.4(a)(1))."
    if status in {"refugee_asylee_humanitarian", "cofa_migrant", "cuban_haitian_entrant"}:
        return True, "Exempt humanitarian, Cuban/Haitian, or COFA status (8 U.S.C. sec. 1612(a)(2))."
    if status in {"undocumented", "lawfully_present_nonqualified"}:
        return False, f"Ineligible non-qualified immigration status '{status}' under 7 CFR sec. 273.4."

    # LPR (8 U.S.C. sec. 1612(a)(2) & sec. 1613)
    if person.age is not None and person.age < 18:
        return True, "LPR child under age 18 exempt from 5-year SNAP bar (8 U.S.C. sec. 1612(a)(2)(J))."
    if (
        person.has_40_qualifying_quarters
        or person.is_veteran_or_active_duty_family
        or person.entered_before_aug_22_1996
        or person.is_permanently_totally_disabled
        or person.is_elderly_or_disabled
    ):
        return True, "LPR exempt from 5-year bar via 40 quarters, military connection, disability, or pre-1996 entry."
    q_mos = _qualified_months(person)
    if q_mos is None or q_mos >= five_year_bar_months:
        return True, f"LPR satisfies {five_year_bar_months}-month waiting period (8 U.S.C. sec. 1613(a))."
    return (
        False,
        f"LPR has {q_mos} months in qualified status (< {five_year_bar_months}-month bar under 8 U.S.C. sec. 1613(a)).",
    )


def is_person_eligible_higher_ed_student_for_snap(
    person: PersonFact,
    all_members: list[PersonFact],
    *,
    receives_tanf: bool = False,
    min_weekly_work_hours: int = 20,
) -> tuple[bool, str]:
    """
    Evaluates 7 CFR sec. 273.5(a)-(b) higher-education student rule:
    Students enrolled at least half-time ages 18..49 must meet a statutory exemption.
    """
    if not person.is_higher_ed_half_time_or_more:
        return True, "Not enrolled half-time or more in higher education."
    if person.age is not None and (person.age < 18 or person.age >= 50):
        return True, "Exempt from SNAP student bar by age (<18 or >=50) under 7 CFR sec. 273.5(b)(1)."
    if (
        person.is_permanently_totally_disabled
        or person.is_elderly_or_disabled
        or person.is_medically_unfit_for_work
    ):
        return True, "Exempt from SNAP student bar due to physical/mental unfitness (7 CFR sec. 273.5(b)(2))."
    if receives_tanf:
        return True, "Exempt from SNAP student bar as a Title IV-A TANF recipient (7 CFR sec. 273.5(b)(3))."
    if (person.weekly_paid_work_hours or 0) >= min_weekly_work_hours:
        return True, f"Exempt via >= {min_weekly_work_hours} weekly paid work hours (7 CFR sec. 273.5(b)(5))."
    if person.participates_in_work_study:
        return True, "Exempt via federal or state work-study participation (7 CFR sec. 273.5(b)(6))."
    if person.enrolled_via_snap_et_or_wioa:
        return True, "Exempt via SNAP E&T or WIOA placement (7 CFR sec. 273.5(b)(4)/(11))."

    own_kids = [c for c in all_members if person.person_id in c.parent_ids and c.age is not None]
    if any((c.age or 99) < 6 for c in own_kids):
        return True, "Exempt as parent responsible for a child under age 6 (7 CFR sec. 273.5(b)(8))."
    if person.single_parent_full_time_student_with_child_under_12 or (
        not person.spouse_id and any((c.age or 99) < 12 for c in own_kids)
    ):
        return True, "Exempt as single-parent student with a child under age 12 (7 CFR sec. 273.5(b)(9))."
    if person.child_6_to_11_lacks_adequate_care and any(6 <= (c.age or 99) <= 11 for c in own_kids):
        return True, "Exempt due to child age 6-11 lacking adequate child care (7 CFR sec. 273.5(b)(10))."

    return (
        False,
        "Ineligible higher-education student (ages 18-49 enrolled >= half-time with no 7 CFR sec. 273.5(b) exemption).",
    )


def is_person_abawd_eligible_for_snap(
    person: PersonFact,
    snap_unit_members: list[PersonFact],
    *,
    abawd_geographic_waiver_active: bool = False,
    min_age: int = 18,
    max_age: int = 64,
    dependent_child_max_age: int = 13,
    min_monthly_hours: int = 80,
    max_countable_months: int = 3,
) -> tuple[bool, str]:
    """
    Evaluates 7 CFR sec. 273.24 & P.L. 119-21 sec. 10102 (7 U.S.C. sec. 2015(o)) ABAWD time limit:
    Adults ages 18-64 without an exempting condition or child under 14 in the SNAP household
    are limited to 3 countable non-compliant months in a 36-month period unless working >= 80 hrs/mo.
    """
    if abawd_geographic_waiver_active:
        return True, "Exempt via approved geographic ABAWD waiver (7 CFR sec. 273.24(f))."
    if person.age is None or person.age < min_age or person.age > max_age:
        return True, f"Outside ABAWD age range {min_age}-{max_age} (7 U.S.C. sec. 2015(o)(3)(A))."
    if (
        person.is_pregnant
        or person.is_permanently_totally_disabled
        or person.is_elderly_or_disabled
        or person.is_medically_unfit_for_work
        or person.is_caring_for_incapacitated_person
        or person.is_receiving_ui_or_applied
        or person.in_substance_use_treatment
    ):
        return True, "Exempt from ABAWD time limit under 7 CFR sec. 273.24(c) / 273.7(b)."
    if any(
        m.person_id != person.person_id and m.age is not None and m.age <= dependent_child_max_age
        for m in snap_unit_members
    ):
        return (
            True,
            f"Exempt from ABAWD time limit due to SNAP household child age <= {dependent_child_max_age} (7 U.S.C. sec. 2015(o)(3)(C)).",
        )

    eff_monthly_hours = person.monthly_work_or_training_hours
    if eff_monthly_hours is None and person.weekly_paid_work_hours is not None:
        eff_monthly_hours = person.weekly_paid_work_hours * 4
    # In-kind / wage equivalency: 80 hours * $7.25 federal minimum wage = $580/month (58,000 cents)
    if (eff_monthly_hours is not None and eff_monthly_hours >= min_monthly_hours) or (
        (person.monthly_wages_cents or 0) >= 58_000
    ):
        return True, f"Compliant with {min_monthly_hours}-hour monthly ABAWD work requirement (7 CFR sec. 273.24(a)(1))."

    if person.abawd_countable_months_used_in_36 < max_countable_months:
        return (
            True,
            f"Within 3-in-36-month ABAWD clock ({person.abawd_countable_months_used_in_36}/{max_countable_months} months used).",
        )
    return (
        False,
        f"Exhausted {max_countable_months} countable ABAWD months in 36-month period without 80 hrs/mo work (7 CFR sec. 273.24(b)).",
    )


def compute_snap_mixed_status_and_sanction_budget(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    snap_unit_members: list[PersonFact],
    all_members: list[PersonFact],
    *,
    verified_rent_cents: int,
    abawd_geographic_waiver_active: bool = False,
    receives_tanf: bool = False,
    as_of_recorded: datetime | None = None,
) -> SnapMixedStatusBudget:
    """
    Applies 7 CFR sec. 273.11(c)(1), (c)(2)-(3), and (d) to partition a physical SNAP meal unit into
    eligible members, 100%-counted IPV/sanctioned members, pro-rata-counted ineligible non-citizen /
    ABAWD-expired members, and 0%-counted ineligible students, computing exact pro-rata income and
    deductible expense shares in integer cents.
    """
    res = _resolve_params_with_us(
        repo,
        jurisdiction,
        as_of_date,
        [
            ("federal_five_year_bar_months", "default"),
            ("snap_student_weekly_work_hours_min", "default"),
            ("snap_abawd_monthly_hours_min", "default"),
            ("snap_abawd_max_countable_months_in_36", "default"),
            ("snap_abawd_age_min", "default"),
            ("snap_abawd_age_max", "default"),
            ("snap_abawd_dependent_child_max_age", "default"),
        ],
        as_of_recorded,
    )
    bar_mos = res[("federal_five_year_bar_months", "default")].value_int if ("federal_five_year_bar_months", "default") in res else 60
    stu_hrs = res[("snap_student_weekly_work_hours_min", "default")].value_int if ("snap_student_weekly_work_hours_min", "default") in res else 20
    abawd_hrs = res[("snap_abawd_monthly_hours_min", "default")].value_int if ("snap_abawd_monthly_hours_min", "default") in res else 80
    abawd_max_m = res[("snap_abawd_max_countable_months_in_36", "default")].value_int if ("snap_abawd_max_countable_months_in_36", "default") in res else 3
    abawd_amin = res[("snap_abawd_age_min", "default")].value_int if ("snap_abawd_age_min", "default") in res else 18
    abawd_amax = res[("snap_abawd_age_max", "default")].value_int if ("snap_abawd_age_max", "default") in res else 64
    abawd_kmax = res[("snap_abawd_dependent_child_max_age", "default")].value_int if ("snap_abawd_dependent_child_max_age", "default") in res else 13

    elig_ids: list[str] = []
    sanctioned_ids: list[str] = []
    prorated_ids: list[str] = []
    student_excl_ids: list[str] = []
    reasons: dict[str, str] = {}
    cites: set[str] = set()

    for m in snap_unit_members:
        # 1. Higher-ed student exclusion (7 CFR sec. 273.5 & sec. 273.11(d) - non-household member, 0% counted)
        stu_ok, stu_msg = is_person_eligible_higher_ed_student_for_snap(
            m,
            all_members,
            receives_tanf=receives_tanf,
            min_weekly_work_hours=stu_hrs,
        )
        if not stu_ok:
            student_excl_ids.append(m.person_id)
            reasons[m.person_id] = stu_msg
            cites.update({"7 CFR sec. 273.5(a)-(b)", "7 CFR sec. 273.11(d)"})
            continue

        # 2. IPV or work-requirement disqualification (7 CFR sec. 273.11(c)(1) - 100% counted, excluded from size!)
        if m.has_snap_ipv_or_work_sanction:
            sanctioned_ids.append(m.person_id)
            reasons[m.person_id] = "Disqualified for SNAP IPV or work sanction; 100% of income/expenses counted (7 CFR sec. 273.11(c)(1))."
            cites.add("7 CFR sec. 273.11(c)(1)")
            continue

        # 3. Immigration / 5-year waiting bar check (7 CFR sec. 273.4 & sec. 273.11(c)(2)/(3) - pro-rata!)
        imm_ok, imm_msg = is_person_immigrant_eligible_for_snap(m, five_year_bar_months=bar_mos)
        if not imm_ok:
            prorated_ids.append(m.person_id)
            reasons[m.person_id] = imm_msg
            cites.update({"7 CFR sec. 273.4", "7 CFR sec. 273.11(c)(2)", "8 U.S.C. sec. 1613(a)"})
            continue

        # 4. ABAWD 3-in-36-month clock check (7 CFR sec. 273.24 & sec. 273.11(c)(2) - pro-rata!)
        ab_ok, ab_msg = is_person_abawd_eligible_for_snap(
            m,
            snap_unit_members,
            abawd_geographic_waiver_active=abawd_geographic_waiver_active,
            min_age=abawd_amin,
            max_age=abawd_amax,
            dependent_child_max_age=abawd_kmax,
            min_monthly_hours=abawd_hrs,
            max_countable_months=abawd_max_m,
        )
        if not ab_ok:
            prorated_ids.append(m.person_id)
            reasons[m.person_id] = ab_msg
            cites.update({"7 CFR sec. 273.24(b)", "7 CFR sec. 273.11(c)(2)"})
            continue

        elig_ids.append(m.person_id)

    by_id = {m.person_id: m for m in snap_unit_members}
    n_elig = len(elig_ids)
    n_pro = len(prorated_ids)
    denom = max(1, n_elig + n_pro)

    if n_elig == 0:
        return SnapMixedStatusBudget(
            eligible_snap_member_ids=[],
            sanctioned_full_count_ids=sanctioned_ids,
            prorated_ineligible_ids=prorated_ids,
            excluded_student_ids=student_excl_ids,
            effective_snap_household_size=0,
            proration_numerator=0,
            proration_denominator=denom,
            ineligibility_reasons_by_person=reasons,
            citations=sorted(cites),
        )

    full_wages = sum((by_id[pid].monthly_wages_cents or 0) for pid in (*elig_ids, *sanctioned_ids))
    full_unearned = sum((by_id[pid].monthly_unearned_income_cents or 0) for pid in (*elig_ids, *sanctioned_ids))
    full_dep = sum(max(0, by_id[pid].monthly_dependent_care_cents) for pid in (*elig_ids, *sanctioned_ids))
    full_med = sum(
        max(0, by_id[pid].monthly_medical_expenses_cents)
        for pid in (*elig_ids, *sanctioned_ids)
        if by_id[pid].is_elderly_or_disabled
        or by_id[pid].is_permanently_totally_disabled
        or ((by_id[pid].age or 0) >= 60)
    )
    full_cs = sum(max(0, by_id[pid].monthly_child_support_paid_cents) for pid in (*elig_ids, *sanctioned_ids))

    pro_wages_raw = sum((by_id[pid].monthly_wages_cents or 0) for pid in prorated_ids)
    pro_unearned_raw = sum((by_id[pid].monthly_unearned_income_cents or 0) for pid in prorated_ids)
    pro_dep_raw = sum(max(0, by_id[pid].monthly_dependent_care_cents) for pid in prorated_ids)
    pro_cs_raw = sum(max(0, by_id[pid].monthly_child_support_paid_cents) for pid in prorated_ids)

    # 7 CFR sec. 273.11(c)(2)(ii)-(iii): pro-rata share = (amount * N_elig) // (N_elig + N_prorated)
    pro_wages = (pro_wages_raw * n_elig) // denom if n_pro > 0 else 0
    pro_unearned = (pro_unearned_raw * n_elig) // denom if n_pro > 0 else 0
    pro_dep = (pro_dep_raw * n_elig) // denom if n_pro > 0 else 0
    pro_cs = (pro_cs_raw * n_elig) // denom if n_pro > 0 else 0

    # Shared household rent proration when ineligible non-citizen/ABAWD co-residents share shelter cost
    # under 7 CFR sec. 273.11(c)(2)(iii) (note: IPV/sanctioned members retain 100% shelter deduction under (c)(1)!)
    if n_pro > 0:
        eff_rent = (max(0, verified_rent_cents) * (n_elig + len(sanctioned_ids))) // (
            n_elig + len(sanctioned_ids) + n_pro
        )
    else:
        eff_rent = max(0, verified_rent_cents)

    return SnapMixedStatusBudget(
        eligible_snap_member_ids=elig_ids,
        sanctioned_full_count_ids=sanctioned_ids,
        prorated_ineligible_ids=prorated_ids,
        excluded_student_ids=student_excl_ids,
        effective_snap_household_size=n_elig,
        proration_numerator=n_elig,
        proration_denominator=denom,
        countable_wages_cents=full_wages + pro_wages,
        countable_unearned_cents=full_unearned + pro_unearned,
        countable_rent_cents=eff_rent,
        countable_dependent_care_cents=full_dep + pro_dep,
        countable_medical_cents=full_med,
        countable_child_support_cents=full_cs + pro_cs,
        ineligibility_reasons_by_person=reasons,
        citations=sorted(cites),
    )


def evaluate_tanf_unit_and_time_limits(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    members: list[PersonFact],
    *,
    as_of_recorded: datetime | None = None,
) -> TanfNonFinancialUnitSummary:
    """
    Evaluates Title IV-A TANF assistance-unit non-financial gates across all 61 jurisdictions:
      - PRWORA 8 U.S.C. sec. 1613 5-year bar on adults and children (allowing citizen children with
        ineligible non-citizen parents to form a child-only TANF assistance unit!)
      - State-specific TANF lifetime (12, 21, 24, 36, 45, 48, 60 mos, or 0 unlimited in VT/DC) and
        periodic rolling clocks, plus 20% hardship/FVO waivers (42 U.S.C. sec. 608(a)(7)(C)) and
        state child-only continuation rules (e.g. CA CalWORKs Safety Net).
      - Pregnant individual with no other minor child check.
    """
    chain = repo.jurisdiction_chain(jurisdiction)
    state_jur = next((c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}), jurisdiction)
    res = _resolve_params_with_us(
        repo,
        state_jur,
        as_of_date,
        [
            ("tanf_lifetime_limit_months", "default"),
            ("tanf_periodic_limit_months", "default"),
            ("tanf_child_only_continues_flag", "default"),
            ("federal_five_year_bar_months", "default"),
        ],
        as_of_recorded,
    )
    life_lim = res[("tanf_lifetime_limit_months", "default")].value_int if ("tanf_lifetime_limit_months", "default") in res else 60
    per_lim = res[("tanf_periodic_limit_months", "default")].value_int if ("tanf_periodic_limit_months", "default") in res else life_lim
    child_cont = res[("tanf_child_only_continues_flag", "default")].value_int if ("tanf_child_only_continues_flag", "default") in res else 0
    bar_mos = res[("federal_five_year_bar_months", "default")].value_int if ("federal_five_year_bar_months", "default") in res else 60
    cite = (
        res[("tanf_lifetime_limit_months", "default")].citation
        if ("tanf_lifetime_limit_months", "default") in res
        else "42 U.S.C. sec. 608(a)(7)"
    )

    elig_children: list[str] = []
    elig_adults: list[str] = []
    timed_out_adults: list[str] = []
    inelig_noncit: list[str] = []
    has_eligible_pregnancy = False
    max_adult_used = 0

    for m in members:
        status = m.immigration_status or "citizen_or_national"
        q_mos = _qualified_months(m)
        imm_ok = False
        if status in {"citizen_or_national", "refugee_asylee_humanitarian", "cofa_migrant", "cuban_haitian_entrant"}:
            imm_ok = True
        elif status == "lpr":
            if (
                m.has_40_qualifying_quarters
                or m.is_veteran_or_active_duty_family
                or m.entered_before_aug_22_1996
                or q_mos is None
                or q_mos >= bar_mos
            ):
                imm_ok = True

        is_minor = m.age is not None and m.age < 18
        if not imm_ok:
            inelig_noncit.append(m.person_id)
            continue

        if is_minor:
            elig_children.append(m.person_id)
        else:
            max_adult_used = max(max_adult_used, m.tanf_months_received_lifetime)
            clock_expired = False
            if not m.has_tanf_hardship_or_dv_waiver:
                if life_lim > 0 and m.tanf_months_received_lifetime >= life_lim:
                    clock_expired = True
                if per_lim > 0 and m.tanf_months_received_periodic >= per_lim:
                    clock_expired = True
            if clock_expired:
                timed_out_adults.append(m.person_id)
            else:
                elig_adults.append(m.person_id)
                if m.is_pregnant:
                    has_eligible_pregnancy = True

    rem_mos = None if life_lim == 0 else max(0, life_lim - max_adult_used)

    if not elig_children and not has_eligible_pregnancy:
        reason = "No eligible dependent child under 18 (or qualifying pregnancy) in the TANF assistance unit."
        if inelig_noncit and any((m.age is not None and m.age < 18) for m in members):
            reason = "Minor children do not meet Title IV-A TANF citizenship / 5-year PRWORA waiting-period requirements."
        return TanfNonFinancialUnitSummary(
            eligible_adult_ids=elig_adults,
            eligible_child_ids=[],
            timed_out_adult_ids=timed_out_adults,
            ineligible_noncitizen_ids=inelig_noncit,
            unit_eligible_for_tanf=False,
            effective_assistance_unit_size=0,
            lifetime_limit_months=life_lim,
            periodic_limit_months=per_lim,
            remaining_lifetime_months=rem_mos,
            denial_reason=reason,
            citations=[cite, "42 U.S.C. sec. 608(a)(1)", "8 U.S.C. sec. 1613(a)"],
        )

    # Whole-family termination vs child-only continuation when adults time out
    if timed_out_adults and not elig_adults:
        if child_cont == 1:
            return TanfNonFinancialUnitSummary(
                eligible_adult_ids=[],
                eligible_child_ids=elig_children,
                timed_out_adult_ids=timed_out_adults,
                ineligible_noncitizen_ids=inelig_noncit,
                is_child_only_unit=True,
                unit_eligible_for_tanf=len(elig_children) > 0,
                effective_assistance_unit_size=len(elig_children),
                lifetime_limit_months=life_lim,
                periodic_limit_months=per_lim,
                remaining_lifetime_months=0,
                citations=[cite, "42 U.S.C. sec. 608(a)(7)"],
            )
        return TanfNonFinancialUnitSummary(
            eligible_adult_ids=[],
            eligible_child_ids=elig_children,
            timed_out_adult_ids=timed_out_adults,
            ineligible_noncitizen_ids=inelig_noncit,
            is_child_only_unit=False,
            unit_eligible_for_tanf=False,
            effective_assistance_unit_size=0,
            lifetime_limit_months=life_lim,
            periodic_limit_months=per_lim,
            remaining_lifetime_months=0,
            denial_reason=f"Adult exceeded {state_jur.upper()} TANF time limit ({life_lim} lifetime / {per_lim} periodic months) with no hardship waiver.",
            citations=[cite, "42 U.S.C. sec. 608(a)(7)"],
        )

    is_child_only = len(elig_adults) == 0 and len(elig_children) > 0
    au_size = len(elig_adults) + len(elig_children)
    if au_size == 0 and has_eligible_pregnancy:
        au_size = 1
    return TanfNonFinancialUnitSummary(
        eligible_adult_ids=elig_adults,
        eligible_child_ids=elig_children,
        timed_out_adult_ids=timed_out_adults,
        ineligible_noncitizen_ids=inelig_noncit,
        is_child_only_unit=is_child_only,
        unit_eligible_for_tanf=au_size > 0,
        effective_assistance_unit_size=au_size,
        lifetime_limit_months=life_lim,
        periodic_limit_months=per_lim,
        remaining_lifetime_months=rem_mos,
        citations=[cite],
    )


def evaluate_maternal_and_healthcare_gates(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    members: list[PersonFact],
    *,
    as_of_recorded: datetime | None = None,
) -> MaternalAndHealthcareNonFinancialSummary:
    """
    Evaluates Medicaid/CHIP non-financial immigration, ICHIA, FCEP unborn-child CHIP, 12-month
    continuous postpartum Medicaid protection, and WIC categorical gates across all 61 jurisdictions.
    """
    chain = repo.jurisdiction_chain(jurisdiction)
    state_jur = next((c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}), jurisdiction)
    res = _resolve_params_with_us(
        repo,
        state_jur,
        as_of_date,
        [
            ("medicaid_postpartum_months", "default"),
            ("ichia_children_no_5yr_bar_flag", "default"),
            ("ichia_pregnant_no_5yr_bar_flag", "default"),
            ("fcep_unborn_chip_enabled", "default"),
            ("fcep_unborn_chip_magi_bps", "default"),
            ("federal_five_year_bar_months", "default"),
            ("wic_postpartum_breastfeeding_max_months", "default"),
            ("wic_postpartum_non_breastfeeding_max_months", "default"),
        ],
        as_of_recorded,
    )
    pp_mos = res[("medicaid_postpartum_months", "default")].value_int if ("medicaid_postpartum_months", "default") in res else 12
    ich_c = res[("ichia_children_no_5yr_bar_flag", "default")].value_int if ("ichia_children_no_5yr_bar_flag", "default") in res else 0
    ich_p = res[("ichia_pregnant_no_5yr_bar_flag", "default")].value_int if ("ichia_pregnant_no_5yr_bar_flag", "default") in res else 0
    fcep_on = res[("fcep_unborn_chip_enabled", "default")].value_int if ("fcep_unborn_chip_enabled", "default") in res else 0
    fcep_bps = res[("fcep_unborn_chip_magi_bps", "default")].value_int if ("fcep_unborn_chip_magi_bps", "default") in res else 0
    bar_mos = res[("federal_five_year_bar_months", "default")].value_int if ("federal_five_year_bar_months", "default") in res else 60
    wic_bf = res[("wic_postpartum_breastfeeding_max_months", "default")].value_int if ("wic_postpartum_breastfeeding_max_months", "default") in res else 12
    wic_nbf = res[("wic_postpartum_non_breastfeeding_max_months", "default")].value_int if ("wic_postpartum_non_breastfeeding_max_months", "default") in res else 6

    any_med_eligible = False
    any_undoc_only = False
    postpartum_protected = False
    fcep_active = False
    chip_or_fcep_cnt = 0
    wic_cnt = 0
    wic_unborn_add = 0
    notes: list[str] = []
    cites: set[str] = set()

    for m in members:
        status = m.immigration_status or "citizen_or_national"
        q_mos = _qualified_months(m)
        is_u19 = m.age is not None and m.age < 19
        is_u21 = m.age is not None and m.age < 21

        # WIC categorical eligibility (7 CFR sec. 246.7(c) - federal WIC has NO immigration bar unless state opts in, and zero states bar WIC!)
        if m.is_pregnant:
            wic_cnt += 1
            wic_unborn_add += max(1, m.expected_babies_count)
            cites.add("7 CFR sec. 246.7(c) & (d)(2)(vii)")
        elif m.months_postpartum is not None:
            max_w_pp = wic_bf if m.is_breastfeeding else wic_nbf
            if m.months_postpartum <= max_w_pp:
                wic_cnt += 1
                cites.add("7 CFR sec. 246.7(c)")
        elif m.age is not None and m.age < 5:
            wic_cnt += 1
            cites.add("7 CFR sec. 246.7(c)")

        # Continuous Postpartum Medicaid Protection (42 U.S.C. sec. 1396a(e)(16))
        if (
            m.months_postpartum is not None
            and m.months_postpartum <= pp_mos
            and m.was_enrolled_in_medicaid_during_pregnancy
        ):
            postpartum_protected = True
            any_med_eligible = True
            cites.add("42 U.S.C. sec. 1396a(e)(16)")
            notes.append(
                f"{m.person_id} is protected by {state_jur.upper()} {pp_mos}-month continuous postpartum Medicaid ({m.months_postpartum}/{pp_mos} months elapsed)."
            )

        # Standard Medicaid / ICHIA / FCEP Immigration Gates
        person_med_imm_ok = False
        if status in {"citizen_or_national", "refugee_asylee_humanitarian", "cofa_migrant", "cuban_haitian_entrant"}:
            person_med_imm_ok = True
        elif status == "lpr":
            if (
                m.has_40_qualifying_quarters
                or m.is_veteran_or_active_duty_family
                or m.entered_before_aug_22_1996
                or q_mos is None
                or q_mos >= bar_mos
            ):
                person_med_imm_ok = True
            elif is_u21 and ich_c == 1:
                person_med_imm_ok = True
                cites.add("42 U.S.C. sec. 1396b(v)(4)(A)(ii)")
                notes.append(f"{m.person_id} qualifies via {state_jur.upper()} ICHIA waiver (no 5-year wait for lawfully residing children).")
            elif m.is_pregnant and ich_p == 1:
                person_med_imm_ok = True
                cites.add("42 U.S.C. sec. 1396b(v)(4)(A)(i)")
                notes.append(f"{m.person_id} qualifies via {state_jur.upper()} ICHIA waiver (no 5-year wait for lawfully residing pregnant individuals).")
        elif status == "lawfully_present_nonqualified":
            if is_u21 and ich_c == 1:
                person_med_imm_ok = True
                cites.add("42 U.S.C. sec. 1396b(v)(4)(A)(ii)")
            elif m.is_pregnant and ich_p == 1:
                person_med_imm_ok = True
                cites.add("42 U.S.C. sec. 1396b(v)(4)(A)(i)")

        if person_med_imm_ok:
            any_med_eligible = True
            if is_u19:
                chip_or_fcep_cnt += 1
        else:
            any_undoc_only = True
            # Check 25-state CHIP From-Conception-to-End-of-Pregnancy (FCEP) unborn-child option!
            if m.is_pregnant and fcep_on == 1:
                fcep_active = True
                chip_or_fcep_cnt += max(1, m.expected_babies_count)
                cites.add("42 CFR sec. 457.10")
                notes.append(
                    f"{m.person_id} qualifies for prenatal coverage under {state_jur.upper()} CHIP FCEP unborn-child option up to {fcep_bps // 100}% FPL regardless of immigration status."
                )
            else:
                cites.add("42 U.S.C. sec. 1396b(v)(2)-(3) & 42 CFR sec. 440.255")

    return MaternalAndHealthcareNonFinancialSummary(
        has_medicaid_eligible_member=any_med_eligible,
        postpartum_continuous_protected=postpartum_protected,
        postpartum_protection_months=pp_mos,
        fcep_unborn_chip_active=fcep_active,
        fcep_unborn_chip_magi_bps=fcep_bps,
        emergency_medicaid_only=(not any_med_eligible and any_undoc_only),
        eligible_chip_or_fcep_count=chip_or_fcep_cnt,
        wic_categorical_member_count=wic_cnt,
        wic_unborn_addition_count=wic_unborn_add,
        notes=notes,
        citations=sorted(cites),
    )


__all__ = [
    "AccountCategory",
    "CompiledResourceLedger",
    "FinancialAccountAsset",
    "MaternalAndHealthcareNonFinancialSummary",
    "SnapMixedStatusBudget",
    "TanfNonFinancialUnitSummary",
    "VehicleAsset",
    "VehicleExemptUse",
    "_qualified_months",
    "_resolve_params_with_us",
    "compile_program_countable_resources",
    "compute_snap_mixed_status_and_sanction_budget",
    "evaluate_maternal_and_healthcare_gates",
    "evaluate_tanf_unit_and_time_limits",
    "is_person_abawd_eligible_for_snap",
    "is_person_eligible_higher_ed_student_for_snap",
    "is_person_immigrant_eligible_for_snap",
]
