from __future__ import annotations

from collections import deque
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, field_validator

FilingStatus = Literal["single", "head_of_household", "married_filing_jointly"]
TaxFilerIntent = Literal["filer", "non_filer"]
ImmigrationCategory = Literal[
    "citizen_or_national",
    "lpr",
    "refugee_asylee_humanitarian",
    "cofa_migrant",
    "cuban_haitian_entrant",
    "lawfully_present_nonqualified",
    "undocumented",
]
JobSeparationReason = Literal[
    "lack_of_work_layoff",
    "good_cause_quit",
    "voluntary_quit_without_good_cause",
    "misconduct",
]
UnresolvedFact = Literal[
    "spouse_id",
    "parent_ids",
    "claimed_as_dependent_by",
    "is_student",
    "is_elderly_or_disabled",
    "has_schedule_c_inventory_or_employees",
    "has_rental_or_k1_income",
]
LeaveEventReason = Literal[
    "own_serious_health",
    "bonding_new_child",
    "family_care",
    "military_exigency",
    "none",
]


class PersonFact(BaseModel):
    """Household roster member with tri-state facts (None != 0) and full non-financial intake attributes."""

    person_id: str = Field(min_length=1, max_length=100)
    # Facts the person or worker marked as not known yet. These fields have plain defaults (no
    # spouse, not a student), so without this set an unanswered question reads as "no".
    unresolved_facts: set[UnresolvedFact] = Field(default_factory=set, exclude=True)
    age: int | None = Field(default=None, strict=True, ge=0)
    age_months: int | None = None
    is_primary_applicant: bool = False
    spouse_id: str | None = None
    parent_ids: list[str] = Field(default_factory=list)
    related_to_ids: list[str] = Field(default_factory=list)
    claimed_as_dependent_by: str | None = None
    months_in_home: int | None = None
    provides_over_half_own_support: bool = False
    supported_over_half_by_id: str | None = None
    non_custodial_form_8332_release: bool = False
    claimed_by_outside_noncustodial_parent: bool = False
    tax_filer_status: TaxFilerIntent | None = None
    purchases_and_prepares_together: bool | None = True
    unable_to_purchase_and_prepare_separately_due_to_disability: bool = False
    is_student: bool = False
    is_permanently_totally_disabled: bool = False
    is_elderly_or_disabled: bool = False
    has_snap_ipv_or_work_sanction: bool = False

    # Layer 1: Immigration, 5-Year Waiting Bar, Student, ABAWD, and TANF Clock Attributes
    immigration_status: ImmigrationCategory | None = None
    years_in_qualified_status: int | None = None
    months_in_qualified_status: int | None = None
    has_40_qualifying_quarters: bool = False
    is_veteran_or_active_duty_family: bool = False
    entered_before_aug_22_1996: bool = False
    has_valid_ssn_or_itin_for_tax: Literal["ssn", "itin", "none"] | None = None

    is_higher_ed_half_time_or_more: bool = False
    weekly_paid_work_hours: int | None = None
    participates_in_work_study: bool = False
    enrolled_via_snap_et_or_wioa: bool = False
    single_parent_full_time_student_with_child_under_12: bool = False
    child_6_to_11_lacks_adequate_care: bool = False

    monthly_work_or_training_hours: int | None = None
    abawd_countable_months_used_in_36: int = 0
    is_medically_unfit_for_work: bool = False
    is_caring_for_incapacitated_person: bool = False
    is_receiving_ui_or_applied: bool = False
    in_substance_use_treatment: bool = False

    tanf_months_received_lifetime: int = 0
    tanf_months_received_periodic: int = 0
    has_tanf_hardship_or_dv_waiver: bool = False

    # Layer 2: Pregnancy, Postpartum, and Maternal/Child Categorical Attributes
    is_pregnant: bool = False
    expected_babies_count: int = 1
    months_postpartum: int | None = None
    was_enrolled_in_medicaid_during_pregnancy: bool = False
    is_breastfeeding: bool = False

    # Layer 4: 4-Quarter UI/PFML Base-Period Wages, Separation/Leave Reason, and Employer MEC
    base_period_q1_wages_cents: int | None = None
    base_period_q2_wages_cents: int | None = None
    base_period_q3_wages_cents: int | None = None
    base_period_q4_wages_cents: int | None = None
    alternate_base_period_recent_quarter_wages_cents: int | None = None
    job_separation_reason: JobSeparationReason | None = None
    qualifying_leave_reason: LeaveEventReason | None = None
    has_employer_mec_offer: bool = False
    lowest_employer_self_only_monthly_premium_cents: int | None = None

    # Financial & Expense Attributes
    monthly_wages_cents: int | None = Field(default=None, strict=True, ge=0)
    monthly_unearned_income_cents: int | None = None
    unearned_is_ss_or_pension_exempt_from_pa_sp: bool = True
    pa_nontaxable_sp_eligibility_income_cents: int = 0
    annual_investment_income_cents: int | None = None
    schedule_c_net_profit_cents: int | None = None
    schedule_c_expenses_cents: int | None = None
    has_schedule_c_inventory_or_employees: bool = False
    has_rental_or_k1_income: bool = False
    monthly_medical_expenses_cents: int = 0
    monthly_dependent_care_cents: int = 0
    monthly_child_support_paid_cents: int = 0

    @field_validator("person_id")
    @classmethod
    def person_id_must_be_trimmed_and_nonblank(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError("Person IDs must be nonblank and cannot start or end with spaces.")
        return value


def validate_household_roster(members: list[PersonFact]) -> list[PersonFact]:
    """Rejects a roster that repeats a person ID, which would merge two people's facts."""
    person_ids = [member.person_id for member in members]
    if len(person_ids) != len(set(person_ids)):
        raise ValueError("Each household member must have a unique person ID.")
    return members


PersonRoster = Annotated[list[PersonFact], AfterValidator(validate_household_roster)]


class LegalUnitPartition(BaseModel):
    """Separate statutory unit partitions derived from a single physical roster."""

    snap_member_ids: list[str]
    snap_other_coresident_ids: list[str] = Field(default_factory=list)
    snap_separate_elderly_disabled_candidate: bool = False
    snap_missing_facts: list[str] = Field(default_factory=list)
    irs_filing_status: FilingStatus
    irs_filer_ids: list[str]
    irs_qualifying_child_ids: list[str] = Field(default_factory=list)
    ctc_qualifying_child_ids: list[str] = Field(default_factory=list)
    irs_other_dependent_ids: list[str] = Field(default_factory=list)
    tiebreaker_winner_by_child_id: dict[str, str] = Field(default_factory=dict)
    irs_missing_facts: list[str] = Field(default_factory=list)
    magi_member_ids: list[str]
    magi_units_by_person_id: dict[str, list[str]] = Field(default_factory=dict)
    magi_unborn_additions_by_person_id: dict[str, int] = Field(default_factory=dict)
    magi_effective_size_by_person_id: dict[str, int] = Field(default_factory=dict)
    primary_magi_effective_size: int = 0
    magi_missing_facts: list[str] = Field(default_factory=list)


def _member_annual_agi_cents(m: PersonFact) -> int:
    wages = (m.monthly_wages_cents or 0) * 12
    sched_c = max(0, m.schedule_c_net_profit_cents or 0)
    unearned = (m.monthly_unearned_income_cents or 0) * 12
    inv = m.annual_investment_income_cents or 0
    return wages + sched_c + unearned + inv


def _is_ancestor_or_relative(
    candidate_id: str, child: PersonFact, by_id: dict[str, PersonFact]
) -> bool:
    if candidate_id in child.parent_ids or candidate_id in child.related_to_ids:
        return True
    for par_id in child.parent_ids:
        par = by_id.get(par_id)
        if par is None:
            continue
        if candidate_id in par.parent_ids or candidate_id in par.related_to_ids:
            return True
        cand = by_id.get(candidate_id)
        if cand is not None and set(cand.parent_ids) & set(par.parent_ids):
            return True
    return False


def _unresolved_qualifying_child_status(m: PersonFact) -> str | None:
    """26 U.S.C. 152(c)(3): a person 19 or older is a qualifying child only as a student under 24
    or when disabled, so an unanswered student or disability question is a missing fact."""
    if m.age is None or m.age < 19:
        return None
    if m.age < 24 and "is_student" in m.unresolved_facts:
        return f"{m.person_id}.is_student"
    if "is_elderly_or_disabled" in m.unresolved_facts:
        return f"{m.person_id}.is_elderly_or_disabled"
    return None


def partition_household_units(
    members: list[PersonFact],
    *,
    count_unborn_for_all_magi_members: bool = True,
) -> LegalUnitPartition:
    """
    Partitions one physical household roster into:
      1. SNAP Household (7 CFR sec. 273.1(a)-(b): purchase-and-prepare + spouse & under-22 graph +
         7 CFR sec. 273.1(b)(2) separate elderly/disabled food unit candidate tracking)
      2. IRS Tax Unit (26 U.S.C. secs. 2(b), 152(c)-(d): relationship, residency >6 mos, support,
         Form 8332 non-custodial CTC release, and sec. 152(c)(4) AGI/residency tiebreakers)
      3. Medicaid / CHIP MAGI Households (42 CFR sec. 435.603(b) & (f)(1)-(3): per-person tax-filer vs
         non-filer household construction, plus unborn child count added to family size for pregnant
         members and household members under 42 CFR sec. 435.603(b))
    """
    validate_household_roster(members)
    if not members:
        return LegalUnitPartition(
            snap_member_ids=[],
            irs_filing_status="single",
            irs_filer_ids=[],
            magi_member_ids=[],
        )

    by_id = {m.person_id: m for m in members}
    primary = next((m for m in members if m.is_primary_applicant), members[0])

    # 1. SNAP Unit (7 CFR sec. 273.1)
    snap_missing: list[str] = []
    adj: dict[str, set[str]] = {m.person_id: set() for m in members}
    separate_ed_candidate = (
        (primary.is_elderly_or_disabled or (primary.age is not None and primary.age >= 60))
        and primary.unable_to_purchase_and_prepare_separately_due_to_disability
    )

    meal_group = [
        m.person_id
        for m in members
        if m.purchases_and_prepares_together is True
        and not (
            separate_ed_candidate
            and m.person_id != primary.person_id
            and m.person_id != primary.spouse_id
        )
    ]

    for m in members:
        if "spouse_id" in m.unresolved_facts:
            snap_missing.append(f"{m.person_id}.spouse_id")
        if "parent_ids" in m.unresolved_facts and (m.age is None or m.age < 22):
            snap_missing.append(f"{m.person_id}.parent_ids")
        if m.purchases_and_prepares_together is None:
            snap_missing.append(f"{m.person_id}.purchases_and_prepares_together")
        if m.spouse_id and m.spouse_id in by_id:
            adj[m.person_id].add(m.spouse_id)
            adj[m.spouse_id].add(m.person_id)
        if m.parent_ids:
            if m.age is None:
                snap_missing.append(f"{m.person_id}.age")
            elif m.age < 22:
                for par_id in m.parent_ids:
                    if par_id in by_id:
                        adj[m.person_id].add(par_id)
                        adj[par_id].add(m.person_id)

    for i, pid_a in enumerate(meal_group):
        for pid_b in meal_group[i + 1 :]:
            adj[pid_a].add(pid_b)
            adj[pid_b].add(pid_a)

    visited_snap: set[str] = {primary.person_id}
    queue: deque[str] = deque([primary.person_id])
    while queue:
        curr = queue.popleft()
        for nxt in adj[curr]:
            if nxt not in visited_snap:
                visited_snap.add(nxt)
                queue.append(nxt)
    snap_ids = sorted(visited_snap)
    other_coresidents = sorted(m.person_id for m in members if m.person_id not in visited_snap)

    # 2. IRS Tax Unit & 26 U.S.C. sec. 152(c)-(d) Tiebreakers
    irs_missing: list[str] = []
    filer_set: set[str] = {primary.person_id}
    if primary.spouse_id and primary.spouse_id in by_id:
        filer_set.add(primary.spouse_id)
    for m in members:
        if m.spouse_id == primary.person_id:
            filer_set.add(m.person_id)
    irs_filer_ids = sorted(filer_set)
    for pid in irs_filer_ids:
        filer = by_id[pid]
        if "spouse_id" in filer.unresolved_facts:
            irs_missing.append(f"{pid}.spouse_id")
        for field_name in ("has_schedule_c_inventory_or_employees", "has_rental_or_k1_income"):
            if field_name in filer.unresolved_facts:
                irs_missing.append(f"{pid}.{field_name}")

    adult_claimants = [
        m
        for m in members
        if (m.age is not None and m.age >= 18) or m.person_id in filer_set
    ]

    qualifying_children: list[str] = []
    ctc_qualifying_children: list[str] = []
    other_dependents: list[str] = []
    tiebreaker_winners: dict[str, str] = {}

    for m in members:
        if m.person_id in filer_set:
            continue

        if "claimed_as_dependent_by" in m.unresolved_facts:
            irs_missing.append(f"{m.person_id}.claimed_as_dependent_by")
            continue

        if m.claimed_as_dependent_by is not None:
            if m.age is None:
                if m.claimed_as_dependent_by in filer_set:
                    irs_missing.append(f"{m.person_id}.age")
                continue
            if m.claimed_as_dependent_by in filer_set:
                unresolved_status = _unresolved_qualifying_child_status(m)
                if unresolved_status is not None:
                    irs_missing.append(unresolved_status)
                    continue
            is_qc_age = (
                m.age < 19
                or (m.age < 24 and m.is_student)
                or m.is_permanently_totally_disabled
                or m.is_elderly_or_disabled
            )
            if m.claimed_as_dependent_by in filer_set:
                tiebreaker_winners[m.person_id] = m.claimed_as_dependent_by
                child_has_ctc_ssn = m.has_valid_ssn_or_itin_for_tax in (None, "ssn")
                if m.non_custodial_form_8332_release and (
                    m.months_in_home is not None and m.months_in_home <= 6
                ):
                    if m.age < 17 and child_has_ctc_ssn:
                        ctc_qualifying_children.append(m.person_id)
                elif is_qc_age and not m.provides_over_half_own_support:
                    if m.months_in_home is None or m.months_in_home > 6:
                        qualifying_children.append(m.person_id)
                        if m.age < 17 and not m.non_custodial_form_8332_release and child_has_ctc_ssn:
                            ctc_qualifying_children.append(m.person_id)
                    else:
                        other_dependents.append(m.person_id)
                else:
                    other_dependents.append(m.person_id)
            continue

        related_adults = [
            cand
            for cand in adult_claimants
            if cand.person_id != m.person_id and _is_ancestor_or_relative(cand.person_id, m, by_id)
        ]
        if not related_adults:
            continue

        if m.age is None:
            irs_missing.append(f"{m.person_id}.age")
            continue
        unresolved_status = _unresolved_qualifying_child_status(m)
        if unresolved_status is not None:
            irs_missing.append(unresolved_status)
            continue

        is_qc_age = (
            m.age < 19
            or (m.age < 24 and m.is_student)
            or m.is_permanently_totally_disabled
            or m.is_elderly_or_disabled
        )
        child_has_ctc_ssn = m.has_valid_ssn_or_itin_for_tax in (None, "ssn")
        if is_qc_age and not m.provides_over_half_own_support:
            if m.months_in_home is None:
                irs_missing.append(f"{m.person_id}.months_in_home")
                continue
            if m.months_in_home <= 6:
                if (
                    m.non_custodial_form_8332_release
                    and any(a.person_id in filer_set for a in related_adults)
                    and m.age < 17
                    and child_has_ctc_ssn
                ):
                    ctc_qualifying_children.append(m.person_id)
                continue

            parent_cands = [c for c in related_adults if c.person_id in m.parent_ids]
            non_parent_cands = [c for c in related_adults if c.person_id not in m.parent_ids]

            claiming_parents = [p for p in parent_cands if p.tax_filer_status != "non_filer"]
            winner: PersonFact | None = None
            if claiming_parents:
                claiming_parents.sort(
                    key=lambda p: (
                        p.months_in_home if p.months_in_home is not None else 12,
                        _member_annual_agi_cents(p),
                    ),
                    reverse=True,
                )
                winner = claiming_parents[0]
            elif non_parent_cands:
                max_parent_agi = max(
                    (_member_annual_agi_cents(p) for p in parent_cands),
                    default=-1,
                )
                eligible_non_parents = [
                    np
                    for np in non_parent_cands
                    if _member_annual_agi_cents(np) > max_parent_agi
                ]
                if eligible_non_parents:
                    eligible_non_parents.sort(key=_member_annual_agi_cents, reverse=True)
                    winner = eligible_non_parents[0]
                elif parent_cands:
                    parent_cands.sort(key=_member_annual_agi_cents, reverse=True)
                    winner = parent_cands[0]

            if winner is not None:
                tiebreaker_winners[m.person_id] = winner.person_id
                if winner.person_id in filer_set:
                    qualifying_children.append(m.person_id)
                    if m.age < 17 and not m.non_custodial_form_8332_release and child_has_ctc_ssn:
                        ctc_qualifying_children.append(m.person_id)
        elif m.supported_over_half_by_id in filer_set and _member_annual_agi_cents(m) <= 500_000:
            other_dependents.append(m.person_id)

    qualifying_children.sort()
    ctc_qualifying_children.sort()
    other_dependents.sort()

    if len(irs_filer_ids) >= 2:
        filing_status: FilingStatus = "married_filing_jointly"
    elif qualifying_children or other_dependents:
        filing_status = "head_of_household"
    else:
        filing_status = "single"

    # 3. Medicaid / CHIP Per-Person MAGI Households (42 CFR sec. 435.603(b) & (f)(1)-(3))
    magi_missing = list(irs_missing)
    magi_by_person: dict[str, list[str]] = {}

    primary_is_non_filer = primary.tax_filer_status == "non_filer"
    tax_household_ids = sorted(
        set(irs_filer_ids) | set(qualifying_children) | set(other_dependents)
    )

    for m in members:
        is_child_u19 = m.age is not None and m.age < 19
        use_non_filer_rules = (
            m.claimed_by_outside_noncustodial_parent
            or m.tax_filer_status == "non_filer"
            or (
                is_child_u19
                and m.person_id not in qualifying_children
                and (primary_is_non_filer or bool(m.parent_ids))
            )
        )
        if use_non_filer_rules:
            unit_set: set[str] = {m.person_id}
            if m.spouse_id and m.spouse_id in by_id:
                unit_set.add(m.spouse_id)
            if is_child_u19:
                in_home_parents = [pid for pid in m.parent_ids if pid in by_id]
                unit_set.update(in_home_parents)
                for par_id in in_home_parents:
                    par = by_id[par_id]
                    if par.spouse_id and par.spouse_id in by_id:
                        unit_set.add(par.spouse_id)
                for sib in members:
                    if (
                        sib.age is not None
                        and sib.age < 19
                        and (set(sib.parent_ids) & set(in_home_parents))
                    ):
                        unit_set.add(sib.person_id)
            else:
                for ch in members:
                    if ch.age is not None and ch.age < 19 and m.person_id in ch.parent_ids:
                        unit_set.add(ch.person_id)
            magi_by_person[m.person_id] = sorted(unit_set)
        elif m.person_id in tax_household_ids:
            magi_by_person[m.person_id] = list(tax_household_ids)
        else:
            own_unit: set[str] = {m.person_id}
            if m.spouse_id and m.spouse_id in by_id:
                own_unit.add(m.spouse_id)
            for cid, winner_id in tiebreaker_winners.items():
                if winner_id in own_unit:
                    own_unit.add(cid)
            magi_by_person[m.person_id] = sorted(own_unit)

    # 42 CFR sec. 435.603(b): Add expected unborn babies to family size of a pregnant person
    # (and to family members whose MAGI household includes the pregnant person under state option).
    unborn_by_person: dict[str, int] = {}
    eff_size_by_person: dict[str, int] = {}
    for pid, unit_pids in magi_by_person.items():
        self_m = by_id[pid]
        if count_unborn_for_all_magi_members:
            unborn_add = sum(
                max(1, by_id[uid].expected_babies_count)
                for uid in unit_pids
                if by_id[uid].is_pregnant
            )
        else:
            unborn_add = max(1, self_m.expected_babies_count) if self_m.is_pregnant else 0
        unborn_by_person[pid] = unborn_add
        eff_size_by_person[pid] = len(unit_pids) + unborn_add

    primary_magi_ids = magi_by_person.get(primary.person_id, tax_household_ids)
    primary_eff_sz = eff_size_by_person.get(
        primary.person_id,
        len(primary_magi_ids)
        + sum(max(1, by_id[uid].expected_babies_count) for uid in primary_magi_ids if by_id[uid].is_pregnant),
    )

    return LegalUnitPartition(
        snap_member_ids=snap_ids,
        snap_other_coresident_ids=other_coresidents,
        snap_separate_elderly_disabled_candidate=separate_ed_candidate,
        snap_missing_facts=sorted(set(snap_missing)),
        irs_filing_status=filing_status,
        irs_filer_ids=irs_filer_ids,
        irs_qualifying_child_ids=qualifying_children,
        ctc_qualifying_child_ids=ctc_qualifying_children,
        irs_other_dependent_ids=other_dependents,
        tiebreaker_winner_by_child_id=tiebreaker_winners,
        irs_missing_facts=sorted(set(irs_missing)),
        magi_member_ids=primary_magi_ids,
        magi_units_by_person_id=magi_by_person,
        magi_unborn_additions_by_person_id=unborn_by_person,
        magi_effective_size_by_person_id=eff_size_by_person,
        primary_magi_effective_size=primary_eff_sz,
        magi_missing_facts=sorted(set(magi_missing)),
    )
