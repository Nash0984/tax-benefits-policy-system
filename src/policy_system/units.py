from __future__ import annotations

from collections import deque
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, field_validator

FilingStatus = Literal["single", "head_of_household", "married_filing_jointly"]


class PersonFact(BaseModel):
    """Household roster member with tri-state facts (None != 0)."""

    person_id: str = Field(min_length=1, max_length=100)
    unresolved_facts: set[
        Literal[
            "spouse_id",
            "parent_ids",
            "claimed_as_dependent_by",
            "is_student",
            "is_elderly_or_disabled",
            "has_schedule_c_inventory_or_employees",
            "has_rental_or_k1_income",
        ]
    ] = Field(default_factory=set, exclude=True)
    age: int | None = Field(default=None, strict=True, ge=0)
    is_primary_applicant: bool = False
    spouse_id: str | None = None
    parent_ids: list[str] = Field(default_factory=list)
    claimed_as_dependent_by: str | None = None
    purchases_and_prepares_together: bool | None = True
    is_student: bool = False
    is_elderly_or_disabled: bool = False
    monthly_wages_cents: int | None = Field(default=None, strict=True, ge=0)
    monthly_unearned_income_cents: int | None = None
    annual_investment_income_cents: int | None = None
    schedule_c_net_profit_cents: int | None = None
    schedule_c_expenses_cents: int | None = None
    has_schedule_c_inventory_or_employees: bool = False
    has_rental_or_k1_income: bool = False

    @field_validator("person_id")
    @classmethod
    def person_id_must_be_trimmed_and_nonblank(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError("Person IDs must be nonblank and cannot start or end with spaces.")
        return value


def validate_household_roster(members: list[PersonFact]) -> list[PersonFact]:
    person_ids = [member.person_id for member in members]
    if len(person_ids) != len(set(person_ids)):
        raise ValueError("Each household member must have a unique person ID.")
    return members


PersonRoster = Annotated[list[PersonFact], AfterValidator(validate_household_roster)]


class LegalUnitPartition(BaseModel):
    """Separate statutory unit partitions derived from a single physical roster."""

    snap_member_ids: list[str]
    snap_missing_facts: list[str] = Field(default_factory=list)
    irs_filing_status: FilingStatus
    irs_filer_ids: list[str]
    irs_qualifying_child_ids: list[str] = Field(default_factory=list)
    irs_other_dependent_ids: list[str] = Field(default_factory=list)
    irs_missing_facts: list[str] = Field(default_factory=list)
    magi_member_ids: list[str]
    magi_missing_facts: list[str] = Field(default_factory=list)


def partition_household_units(members: list[PersonFact]) -> LegalUnitPartition:
    """
    Partitions one physical household roster into:
      1. SNAP Household (7 CFR § 273.1(a)-(b): purchase-and-prepare + spouse & under-22 graph)
      2. IRS Tax Unit (26 U.S.C. §§ 2(b), 152: filing status, spouse, & qualifying dependents)
      3. Medicaid / CHIP MAGI Household (42 CFR § 435.603: tax-filer + tax-dependent household)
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

    # 1. SNAP Unit (7 CFR § 273.1): connected component from primary applicant
    snap_missing: list[str] = []
    adj: dict[str, set[str]] = {m.person_id: set() for m in members}
    meal_group = [m.person_id for m in members if m.purchases_and_prepares_together is True]

    for m in members:
        if "spouse_id" in m.unresolved_facts:
            snap_missing.append(f"{m.person_id}.spouse_id")
        if "parent_ids" in m.unresolved_facts and (m.age is None or m.age < 22):
            snap_missing.append(f"{m.person_id}.parent_ids")
        if m.purchases_and_prepares_together is None:
            snap_missing.append(f"{m.person_id}.purchases_and_prepares_together")
        # 7 CFR § 273.1(b)(1)(i): Spouses living together cannot be separate SNAP units
        if m.spouse_id and m.spouse_id in by_id:
            adj[m.person_id].add(m.spouse_id)
            adj[m.spouse_id].add(m.person_id)
        # 7 CFR § 273.1(b)(1)(ii): Children under age 22 living with natural/adoptive/stepparents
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

    # 2. IRS Tax Unit (26 U.S.C. §§ 2(b), 152)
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
        for field_name in (
            "has_schedule_c_inventory_or_employees",
            "has_rental_or_k1_income",
        ):
            if field_name in filer.unresolved_facts:
                irs_missing.append(f"{pid}.{field_name}")

    qualifying_children: list[str] = []
    other_dependents: list[str] = []
    for m in members:
        if m.person_id in filer_set:
            continue
        if "claimed_as_dependent_by" in m.unresolved_facts:
            irs_missing.append(f"{m.person_id}.claimed_as_dependent_by")
            continue
        if m.claimed_as_dependent_by in filer_set:
            if m.age is None:
                irs_missing.append(f"{m.person_id}.age")
                continue
            if (
                19 <= m.age < 24
                and "is_student" in m.unresolved_facts
            ):
                irs_missing.append(f"{m.person_id}.is_student")
                continue
            if (
                m.age >= 19
                and "is_elderly_or_disabled" in m.unresolved_facts
            ):
                irs_missing.append(f"{m.person_id}.is_elderly_or_disabled")
                continue
            is_qc = (
                m.age < 19
                or (m.age < 24 and m.is_student)
                or m.is_elderly_or_disabled
            )
            if is_qc:
                qualifying_children.append(m.person_id)
            else:
                other_dependents.append(m.person_id)

    qualifying_children.sort()
    other_dependents.sort()

    if len(irs_filer_ids) >= 2:
        filing_status: FilingStatus = "married_filing_jointly"
    elif qualifying_children or other_dependents:
        filing_status = "head_of_household"
    else:
        filing_status = "single"

    # 3. Medicaid / CHIP MAGI Household (42 CFR § 435.603)
    magi_missing = list(irs_missing)
    magi_ids = sorted(set(irs_filer_ids) | set(qualifying_children) | set(other_dependents))

    return LegalUnitPartition(
        snap_member_ids=snap_ids,
        snap_missing_facts=sorted(set(snap_missing)),
        irs_filing_status=filing_status,
        irs_filer_ids=irs_filer_ids,
        irs_qualifying_child_ids=qualifying_children,
        irs_other_dependent_ids=other_dependents,
        irs_missing_facts=sorted(set(irs_missing)),
        magi_member_ids=magi_ids,
        magi_missing_facts=sorted(set(magi_missing)),
    )
