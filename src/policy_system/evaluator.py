from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field

from policy_system.axiom_contracts import AxiomEvaluation, AxiomFact
from policy_system.axiom_evaluation import evaluate_published_axioms
from policy_system.repository import ParameterRecord, PolicyRepositoryProtocol
from policy_system.units import LegalUnitPartition, PersonFact, partition_household_units
from policy_system.work_requirement_hours import (
    ApprovedActivityRecord,
    Program,
    WorkRequirementResult,
    assess_work_requirement_hours,
)


class DwellingAndCaseFacts(BaseModel):
    jurisdiction: str
    as_of_date: date
    as_of_recorded: AwareDatetime | None = None
    monthly_rent_or_mortgage_cents: int | None = None
    has_heating_cooling_or_liheap_gt_20: bool | None = None
    countable_resources_cents: int | None = None
    federal_income_tax_liability_cents: int = 0
    is_homeowner_primary_residence: bool | None = None
    years_owned_and_occupied: int | None = None
    property_assessed_value_cents: int | None = None
    assessment_increase_1yr_bps: int | None = None
    assessment_increase_5yr_bps: int | None = None
    real_estate_taxes_current_or_in_payment_agreement: bool | None = None
    phl_wage_tax_withheld_cents: int | None = None
    federal_tax_refund_cents: int | None = None
    months_since_tax_refund_receipt: int | None = None
    irc_7216_consent_signed: bool = False
    axiom_facts: dict[
        Annotated[str, Field(min_length=1, max_length=120)],
        Annotated[
            dict[Annotated[str, Field(min_length=1, max_length=120)], AxiomFact],
            Field(max_length=128),
        ],
    ] = Field(default_factory=dict, max_length=128)


class WorksheetLine(BaseModel):
    step: str
    label: str
    amount_cents: int
    citation: str


class ProgramDetermination(BaseModel):
    program: str
    status: Literal[
        "ELIGIBLE",
        "INELIGIBLE",
        "MISSING_FACTS",
        "NO_VERIFIED_AUTHORITY",
        "CONSENT_REQUIRED",
        "OUT_OF_SCOPE",
        "RULE_REVIEW_REQUIRED",
    ]
    monthly_amount_cents: int = 0
    annual_amount_cents: int = 0
    reason: str
    missing_fields: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    worksheet: list[WorksheetLine] = Field(default_factory=list)


class MultiProgramEvaluation(BaseModel):
    jurisdiction: str
    jurisdiction_chain: list[str]
    as_of_date: date
    units: LegalUnitPartition
    results: list[ProgramDetermination]
    axiom_evaluation: AxiomEvaluation | None = None


def _require_params(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    specs: list[tuple[str, str]],
    as_of_recorded: datetime | None = None,
) -> tuple[dict[tuple[str, str], ParameterRecord] | None, str | None]:
    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=specs,
        as_of_recorded=as_of_recorded,
    )
    missing_keys = [f"{k} ({d})" for k, d in specs if (k, d) not in resolved]
    if missing_keys:
        return (
            None,
            f"No verified parameters in repository for '{jurisdiction}' on {as_of}: "
            f"{', '.join(missing_keys)}",
        )
    return resolved, None


def resolve_scaled_fpl_monthly_cents(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    hh_size: int,
    as_of_recorded: datetime | None = None,
) -> tuple[int | None, str | None, str | None]:
    """Resolves 100% monthly FPL for sizes 1..8 directly and 9+ via each_additional."""
    eff_size = max(1, hh_size)
    if eff_size <= 8:
        dim = f"hh_size:{eff_size}"
        params, err = _require_params(
            repo,
            jurisdiction,
            as_of,
            [("fpl_100_monthly_cents", dim)],
            as_of_recorded,
        )
        if err or params is None:
            return None, None, err
        rec = params[("fpl_100_monthly_cents", dim)]
        return rec.value_int, rec.citation, None

    params, err = _require_params(
        repo,
        jurisdiction,
        as_of,
        [
            ("fpl_100_monthly_cents", "hh_size:8"),
            ("fpl_100_monthly_cents", "each_additional"),
        ],
        as_of_recorded,
    )
    if err or params is None:
        return None, None, err
    base8 = params[("fpl_100_monthly_cents", "hh_size:8")]
    incr = params[("fpl_100_monthly_cents", "each_additional")]
    total = base8.value_int + (eff_size - 8) * incr.value_int
    return total, base8.citation, None


def resolve_snap_hcsua_param(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    hh_size: int,
    as_of_recorded: datetime | None = None,
) -> tuple[ParameterRecord | None, str | None]:
    """Resolves household-size SUA when defined (e.g. Virginia), otherwise default SUA."""
    hh_dim = f"hh_size:{min(6, max(1, hh_size))}"
    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=[("hcsua_cents", hh_dim), ("hcsua_cents", "default")],
        as_of_recorded=as_of_recorded,
    )
    if ("hcsua_cents", hh_dim) in resolved:
        return resolved[("hcsua_cents", hh_dim)], None
    if ("hcsua_cents", "default") in resolved:
        return resolved[("hcsua_cents", "default")], None
    return (
        None,
        f"No verified parameters in repository for '{jurisdiction}' on {as_of}: "
        "hcsua_cents (default)",
    )


def compute_irs_eic_table_credit_cents(
    income_cents: int,
    max_credit_cents: int,
    phase_in_bps: int,
    phase_out_bps: int,
    phase_out_start_cents: int,
    completed_phaseout_cents: int,
) -> int:
    """
    Computes federal EITC in whole dollars (returned as cents ending in 00) using the
    IRS Form 1040 / Publication 596 Earned Income Credit (EIC) Table method:
    1. Round countable income to the nearest Form 1040 whole dollar.
    2. Locate the $50 table bracket [low_d, min(low_d + 50, completed_d)) and evaluate
       the statutory credit formula at that bracket's midpoint.
    3. Round the resulting credit half-up to the nearest whole dollar.
    """
    income_dollars = (income_cents + 50) // 100
    completed_dollars = completed_phaseout_cents // 100
    if income_dollars <= 0 or income_dollars >= completed_dollars:
        return 0

    low_dollars = (income_dollars // 50) * 50
    high_dollars = min(low_dollars + 50, completed_dollars)
    midpoint_cents = ((low_dollars + high_dollars) * 100) // 2

    phased_in_1e4 = min(max_credit_cents * 10_000, midpoint_cents * phase_in_bps)
    excess_cents = max(0, midpoint_cents - phase_out_start_cents)
    raw_credit_1e4 = max(0, phased_in_1e4 - (excess_cents * phase_out_bps))
    whole_dollars = (raw_credit_1e4 + 500_000) // 1_000_000
    return whole_dollars * 100


def compute_nyc_eitc_rate_bps(
    nyagi_dollars: int,
    band_rates: dict[str, int],
    band_thresholds: dict[str, int],
    slope_per_dollar_1e6: int,
) -> int:
    """
    Computes the 4-decimal Form IT-215 Worksheet C NYC EIC rate (expressed in integer bps,
    where 1 bps = 0.0001) across all 9 statutory NYAGI bands and transition ramps.
    """
    t1 = band_thresholds["t1_5000"] // 100
    t2 = band_thresholds["t2_7500"] // 100
    t3 = band_thresholds["t3_15000"] // 100
    t4 = band_thresholds["t4_17500"] // 100
    t5 = band_thresholds["t5_20000"] // 100
    t6 = band_thresholds["t6_22500"] // 100
    t7 = band_thresholds["t7_40000"] // 100
    t8 = band_thresholds["t8_42500"] // 100

    r_30 = band_rates["under_5000"]
    r_25 = band_rates["7500_to_15000"]
    r_20 = band_rates["17500_to_20000"]
    r_15 = band_rates["22500_to_40000"]
    r_10 = band_rates["42500_plus"]

    def _ramp_reduction_bps(excess_d: int) -> int:
        # round(excess_d * (slope_per_dollar_1e6 / 1_000_000), 4) -> integer bps (1e-4)
        # Since 1 bps = 100 * 1e-6, divide by 100 with half-up rounding (+50).
        return (excess_d * slope_per_dollar_1e6 + 50) // 100

    if nyagi_dollars < t1:
        return r_30
    if nyagi_dollars < t2:
        return r_30 - _ramp_reduction_bps(nyagi_dollars - (t1 - 1))
    if nyagi_dollars < t3:
        return r_25
    if nyagi_dollars < t4:
        return r_25 - _ramp_reduction_bps(nyagi_dollars - (t3 - 1))
    if nyagi_dollars < t5:
        return r_20
    if nyagi_dollars < t6:
        return r_20 - _ramp_reduction_bps(nyagi_dollars - (t5 - 1))
    if nyagi_dollars < t7:
        return r_15
    if nyagi_dollars < t8:
        return r_15 - _ramp_reduction_bps(nyagi_dollars - (t7 - 1))
    return r_10


class MultiProgramEvaluator:
    """
    Pure, stateless rules-as-code evaluator.
    Every program and credit is evaluated explicitly by its canonical name with
    zero hardcoded thresholds, rates, or test scenarios inside runtime code.
    """

    def __init__(self, repo: PolicyRepositoryProtocol) -> None:
        self._repo = repo

    def evaluate_all(
        self,
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
    ) -> MultiProgramEvaluation:
        if case.as_of_recorded is None:
            case = case.model_copy(update={"as_of_recorded": datetime.now(UTC)})
        units = partition_household_units(members)
        chain = self._repo.jurisdiction_chain(case.jurisdiction)
        axiom_evaluation = evaluate_published_axioms(
            self._repo,
            jurisdiction=case.jurisdiction,
            policy_date=case.as_of_date,
            recorded_at=case.as_of_recorded or datetime.now(UTC),
            case_fields=case.model_dump(
                include=case.model_fields_set, exclude={"axiom_facts"},
            ),
            program_facts=case.axiom_facts,
            member_ids={member.person_id for member in members},
        )
        if not chain:
            return MultiProgramEvaluation(
                jurisdiction=case.jurisdiction,
                jurisdiction_chain=[],
                as_of_date=case.as_of_date,
                units=units,
                axiom_evaluation=axiom_evaluation,
                results=[
                    ProgramDetermination(
                        program="Cross Program",
                        status="NO_VERIFIED_AUTHORITY",
                        reason=f"Unknown jurisdiction code '{case.jurisdiction}'.",
                    )
                ],
            )

        by_id = {m.person_id: m for m in members}

        eitc_det = self._eval_eitc(by_id, units, case)
        ctc_det, actc_det = self._eval_ctc_and_actc(by_id, units, case)

        results: list[ProgramDetermination] = [
            self._eval_snap(by_id, units.snap_member_ids, units.snap_missing_facts, case),
            self._eval_medicaid(by_id, units, case),
            self._eval_chip(by_id, units.magi_member_ids, units.magi_missing_facts, case),
            self._eval_liheap(by_id, units.snap_member_ids, case),
            eitc_det,
            ctc_det,
            actc_det,
            self._eval_vita_scope(by_id, units, case),
            self._eval_cross_program_refund_shield(case),
        ]

        state_eitc = self._eval_state_eitc(by_id, units, eitc_det, case)
        if state_eitc is not None:
            results.append(state_eitc)

        if "pa" in chain:
            results.append(self._eval_pa_property_tax_rent_rebate(by_id, case))

        if "phl" in chain:
            results.append(self._eval_phl_homestead(case))
            results.append(self._eval_phl_loop(by_id, case))
            results.append(self._eval_phl_wage_tax_refund(case))

        for determination in results:
            checks = [
                check for check in axiom_evaluation.checks
                if check.calculation_program == determination.program
            ]
            blocked = [check for check in checks if check.status != "SAT"]
            if not blocked:
                continue
            # Do not issue an amount when a published rule check disagrees or is incomplete.
            determination.status = (
                "MISSING_FACTS"
                if all(check.status == "MISSING_FACT" for check in blocked)
                else "RULE_REVIEW_REQUIRED"
            )
            determination.monthly_amount_cents = 0
            determination.annual_amount_cents = 0
            determination.missing_fields.extend(
                fact for check in blocked for fact in check.missing_facts
            )
            determination.reason = (
                "Published imported-rule checks require resolution before this calculation "
                "can be used. " + " ".join(check.explanation for check in blocked)
            )
            determination.citations = sorted(set(
                determination.citations + [cite for check in checks for cite in check.citations]
            ))

        return MultiProgramEvaluation(
            jurisdiction=case.jurisdiction,
            jurisdiction_chain=chain,
            as_of_date=case.as_of_date,
            units=units,
            results=results,
            axiom_evaluation=axiom_evaluation,
        )

    def evaluate_work_requirement_hours(
        self,
        program: Program,
        month: str,
        records: list[ApprovedActivityRecord],
    ) -> WorkRequirementResult:
        """Count approved partner hours toward the monthly work requirement.

        Medicaid records from a partner in a territory do not count: community engagement
        applies to the 50 States and the District of Columbia (42 CFR 435.550).
        """
        levels = {j.code: j.level for j in self._repo.list_jurisdictions()}

        def in_territory(code: str) -> bool:
            return any(levels.get(c) == "territory" for c in self._repo.jurisdiction_chain(code))

        if program == "Medicaid":
            relevant = [r for r in records if r.program == "Medicaid" and r.month == month]
            reachable = [r for r in relevant if not in_territory(r.jurisdiction)]
            if relevant and not reachable:
                return assess_work_requirement_hours(
                    program, month, relevant, applies_in_jurisdiction=False
                )
            records = reachable
        return assess_work_requirement_hours(program, month, records)

    def _eval_snap(
        self,
        by_id: dict[str, PersonFact],
        snap_ids: list[str],
        unit_missing: list[str],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing = list(unit_missing)
        if case.monthly_rent_or_mortgage_cents is None:
            missing.append("monthly_rent_or_mortgage_cents")
        if case.has_heating_cooling_or_liheap_gt_20 is None:
            missing.append("has_heating_cooling_or_liheap_gt_20")

        wages = 0
        unearned = 0
        has_elderly_or_disabled = False
        for pid in snap_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                wages += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                unearned += p.monthly_unearned_income_cents
            if "is_elderly_or_disabled" in p.unresolved_facts:
                missing.append(f"{pid}.is_elderly_or_disabled")
            if p.is_elderly_or_disabled:
                has_elderly_or_disabled = True

        if missing:
            return ProgramDetermination(
                program="SNAP",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason=(
                    "Cannot adjudicate SNAP until unconfirmed household, income, and shelter "
                    "facts are verified (None != $0)."
                ),
            )

        raw_size = max(1, len(snap_ids))
        std_dim = f"hh_size:{min(6, raw_size)}"
        fpl_100, fpl_cite, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            raw_size,
            case.as_of_recorded,
        )
        if fpl_err or fpl_100 is None or fpl_cite is None:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing SNAP FPL parameters.",
            )

        hcsua_param, hcsua_err = resolve_snap_hcsua_param(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            raw_size,
            case.as_of_recorded,
        )
        if hcsua_err or hcsua_param is None:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=hcsua_err or "Missing SNAP utility allowance parameter.",
            )

        allot_specs: list[tuple[str, str]] = (
            [("max_allotment_cents", f"hh_size:{raw_size}")]
            if raw_size <= 8
            else [
                ("max_allotment_cents", "hh_size:8"),
                ("max_allotment_cents", "each_additional"),
            ]
        )
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("snap_gross_limit_bps", "default"),
                ("earned_income_deduction_bps", "default"),
                ("benefit_reduction_rate_bps", "default"),
                ("standard_deduction_cents", std_dim),
                ("excess_shelter_cap_cents", "default"),
                ("min_allotment_1_2_cents", "default"),
                *allot_specs,
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="SNAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing SNAP parameters.",
            )

        if raw_size <= 8:
            max_allot_rec = params[("max_allotment_cents", f"hh_size:{raw_size}")]
            max_allot_cents = max_allot_rec.value_int
            net_cite = max_allot_rec.citation
        else:
            base8_allot = params[("max_allotment_cents", "hh_size:8")]
            add_allot = params[("max_allotment_cents", "each_additional")]
            max_allot_cents = base8_allot.value_int + (raw_size - 8) * add_allot.value_int
            net_cite = base8_allot.citation

        gross_bps = params[("snap_gross_limit_bps", "default")].value_int
        gross_cite = params[("snap_gross_limit_bps", "default")].citation

        gross_income = wages + unearned
        max_gross = (fpl_100 * gross_bps) // 10_000
        worksheet = [
            WorksheetLine(
                step="gross_income",
                label="Countable Monthly Gross Income",
                amount_cents=gross_income,
                citation=gross_cite,
            ),
            WorksheetLine(
                step="gross_limit",
                label="Gross Monthly Income Ceiling",
                amount_cents=max_gross,
                citation=gross_cite,
            ),
        ]

        if not has_elderly_or_disabled and gross_income > max_gross:
            return ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                citations=sorted({gross_cite}),
                worksheet=worksheet,
                reason=(
                    "Countable gross monthly income exceeds the jurisdiction "
                    "gross income limit."
                ),
            )

        eid_bps = params[("earned_income_deduction_bps", "default")].value_int
        std_ded = params[("standard_deduction_cents", std_dim)].value_int
        earned_ded = (wages * eid_bps) // 10_000
        adjusted = max(0, (wages - earned_ded) + unearned - std_ded)

        sua = hcsua_param.value_int if case.has_heating_cooling_or_liheap_gt_20 else 0
        total_shelter = (case.monthly_rent_or_mortgage_cents or 0) + sua
        raw_excess = max(0, total_shelter - (adjusted // 2))
        excess_shelter = (
            raw_excess
            if has_elderly_or_disabled
            else min(raw_excess, params[("excess_shelter_cap_cents", "default")].value_int)
        )
        net_income = max(0, adjusted - excess_shelter)

        worksheet.extend(
            [
                WorksheetLine(
                    step="earned_income_deduction",
                    label="Earned Income Deduction",
                    amount_cents=earned_ded,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="standard_deduction",
                    label="Standard Deduction",
                    amount_cents=std_ded,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="excess_shelter_deduction",
                    label="Excess Shelter Deduction",
                    amount_cents=excess_shelter,
                    citation=hcsua_param.citation if sua > 0 else net_cite,
                ),
                WorksheetLine(
                    step="net_income",
                    label="Countable Monthly Net Income",
                    amount_cents=net_income,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="net_limit",
                    label="Net Monthly Income Limit (100% FPL)",
                    amount_cents=fpl_100,
                    citation=fpl_cite,
                ),
            ]
        )

        if net_income > fpl_100:
            return ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                citations=sorted({gross_cite, net_cite}),
                worksheet=worksheet,
                reason="Countable net monthly income exceeds 100% Federal Poverty Level.",
            )

        # 7 CFR § 273.10(e)(2)(ii)(A)(1): 30% of net income rounded up to next whole dollar
        brr_bps = params[("benefit_reduction_rate_bps", "default")].value_int
        expected_contrib = (
            0 if net_income <= 0 else ((net_income * brr_bps + 999_999) // 1_000_000) * 100
        )
        raw_allotment = max(0, max_allot_cents - expected_contrib)
        min_1_2 = params[("min_allotment_1_2_cents", "default")].value_int
        allotment = min_1_2 if (raw_size <= 2 and raw_allotment < min_1_2) else raw_allotment

        worksheet.extend(
            [
                WorksheetLine(
                    step="expected_contribution",
                    label="30% Household Contribution (Rounded Up)",
                    amount_cents=expected_contrib,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="max_allotment",
                    label="Maximum Monthly Allotment",
                    amount_cents=max_allot_cents,
                    citation=net_cite,
                ),
                WorksheetLine(
                    step="monthly_allotment",
                    label="Monthly SNAP Allotment",
                    amount_cents=allotment,
                    citation=net_cite,
                ),
            ]
        )

        return ProgramDetermination(
            program="SNAP",
            status="ELIGIBLE",
            monthly_amount_cents=allotment,
            annual_amount_cents=allotment * 12,
            citations=sorted({gross_cite, net_cite, hcsua_param.citation}),
            worksheet=worksheet,
            reason="Household meets SNAP gross and net income standards.",
        )

    def _eval_medicaid(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        magi_ids = units.magi_member_ids
        missing = list(units.magi_missing_facts)
        magi_monthly = 0
        adult_count = 0
        has_dependent_child = False
        for pid in magi_ids:
            p = by_id[pid]
            if p.age is None:
                missing.append(f"{pid}.age")
            else:
                if 19 <= p.age <= 64:
                    adult_count += 1
                if p.age < 19:
                    has_dependent_child = True
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                magi_monthly += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                magi_monthly += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="Medicaid",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing age or MAGI income facts for Medicaid evaluation.",
            )

        raw_size = max(1, len(magi_ids))
        fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            raw_size,
            case.as_of_recorded,
        )
        if fpl_err or fpl_100 is None:
            return ProgramDetermination(
                program="Medicaid",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing Medicaid FPL parameters.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("medicaid_adult_magi_limit_bps", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Medicaid",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing Medicaid parameters.",
            )

        limit_bps = params[("medicaid_adult_magi_limit_bps", "default")].value_int
        cite = params[("medicaid_adult_magi_limit_bps", "default")].citation

        # Non-expansion jurisdiction (e.g. Texas): check Parents & Caretaker Relatives (TP 08)
        if limit_bps == 0 and adult_count > 0 and has_dependent_child:
            parent_prefix = "two_parent_hh" if adult_count >= 2 else "one_parent_hh"
            min_hh = 2 if adult_count >= 2 else 1
            lookup_size = min(8, max(min_hh, raw_size))
            tp_specs: list[tuple[str, str]] = [
                ("medicaid_parent_caretaker_limit_cents", f"{parent_prefix}:{lookup_size}"),
                ("medicaid_magi_disregard_cents", f"hh_size:{min(8, raw_size)}"),
            ]
            if raw_size > 8:
                tp_specs.extend(
                    [
                        ("medicaid_parent_caretaker_limit_cents", "each_additional"),
                        ("medicaid_magi_disregard_cents", "each_additional"),
                    ]
                )
            tp_resolved = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                keys_and_dimensions=tp_specs,
                as_of_recorded=case.as_of_recorded,
            )
            lim_key = ("medicaid_parent_caretaker_limit_cents", f"{parent_prefix}:{lookup_size}")
            dis_key = ("medicaid_magi_disregard_cents", f"hh_size:{min(8, raw_size)}")
            if lim_key in tp_resolved and dis_key in tp_resolved:
                parent_lim_rec = tp_resolved[lim_key]
                dis_rec = tp_resolved[dis_key]
                parent_limit = parent_lim_rec.value_int
                disregard = dis_rec.value_int
                if raw_size > 8:
                    add_lim = tp_resolved[
                        ("medicaid_parent_caretaker_limit_cents", "each_additional")
                    ].value_int
                    add_dis = tp_resolved[
                        ("medicaid_magi_disregard_cents", "each_additional")
                    ].value_int
                    parent_limit += (raw_size - 8) * add_lim
                    disregard += (raw_size - 8) * add_dis
                countable_tp08 = max(0, magi_monthly - disregard)
                tp_eligible = countable_tp08 <= parent_limit
                cites = sorted({parent_lim_rec.citation, dis_rec.citation})
                return ProgramDetermination(
                    program="Medicaid",
                    status="ELIGIBLE" if tp_eligible else "INELIGIBLE",
                    citations=cites,
                    worksheet=[
                        WorksheetLine(
                            step="magi_income",
                            label="Gross Monthly MAGI",
                            amount_cents=magi_monthly,
                            citation=parent_lim_rec.citation,
                        ),
                        WorksheetLine(
                            step="magi_disregard",
                            label="5% FPL Standard MAGI Disregard",
                            amount_cents=disregard,
                            citation=dis_rec.citation,
                        ),
                        WorksheetLine(
                            step="countable_magi_income",
                            label="Countable MAGI After 5% FPL Disregard",
                            amount_cents=countable_tp08,
                            citation=dis_rec.citation,
                        ),
                        WorksheetLine(
                            step="adult_magi_limit",
                            label="Parent/Caretaker Medicaid Monthly Limit (TP 08)",
                            amount_cents=parent_limit,
                            citation=parent_lim_rec.citation,
                        ),
                    ],
                    reason=(
                        "Parent or caretaker relative meets the state Medicaid TP 08 monthly "
                        "income limit after the 5% FPL standard MAGI disregard."
                        if tp_eligible
                        else "Parent or caretaker countable MAGI exceeds the state Medicaid "
                        "TP 08 monthly dollar limit (and state lacks ACA adult expansion)."
                    ),
                )

        ceiling = (fpl_100 * limit_bps) // 10_000
        eligible = adult_count > 0 and limit_bps > 0 and magi_monthly <= ceiling
        return ProgramDetermination(
            program="Medicaid",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="magi_income",
                    label="Countable Monthly MAGI",
                    amount_cents=magi_monthly,
                    citation=cite,
                ),
                WorksheetLine(
                    step="adult_magi_limit",
                    label="Adult MAGI Ceiling",
                    amount_cents=ceiling,
                    citation=cite,
                ),
            ],
            reason=(
                "Adult MAGI household income is within the jurisdiction Medicaid ceiling."
                if eligible
                else "Household adults exceed MAGI limit or jurisdiction has not expanded "
                "Medicaid for childless non-disabled adults."
            ),
        )

    def _eval_chip(
        self,
        by_id: dict[str, PersonFact],
        magi_ids: list[str],
        unit_missing: list[str],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing = list(unit_missing)
        magi_monthly = 0
        has_children = False
        for pid in magi_ids:
            p = by_id[pid]
            if p.age is None:
                missing.append(f"{pid}.age")
            elif p.age < 19:
                has_children = True
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                magi_monthly += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                magi_monthly += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="CHIP",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing age or MAGI income facts for CHIP.",
            )

        if not has_children:
            return ProgramDetermination(
                program="CHIP",
                status="INELIGIBLE",
                reason="No children under age 19 in MAGI household.",
            )

        fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(magi_ids)),
            case.as_of_recorded,
        )
        if fpl_err or fpl_100 is None:
            return ProgramDetermination(
                program="CHIP",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing CHIP FPL parameters.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("chip_child_magi_limit_bps", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="CHIP",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing CHIP parameters.",
            )

        limit_bps = params[("chip_child_magi_limit_bps", "default")].value_int
        cite = params[("chip_child_magi_limit_bps", "default")].citation
        ceiling = (fpl_100 * limit_bps) // 10_000
        eligible = magi_monthly <= ceiling

        return ProgramDetermination(
            program="CHIP",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="magi_income",
                    label="Countable Monthly MAGI",
                    amount_cents=magi_monthly,
                    citation=cite,
                ),
                WorksheetLine(
                    step="chip_limit",
                    label="Children's CHIP MAGI Ceiling",
                    amount_cents=ceiling,
                    citation=cite,
                ),
            ],
            reason=(
                "Children under age 19 meet the jurisdiction CHIP MAGI income limit."
                if eligible
                else "Household MAGI exceeds CHIP ceiling."
            ),
        )

    def _eval_liheap(
        self,
        by_id: dict[str, PersonFact],
        snap_ids: list[str],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing: list[str] = []
        gross = 0
        for pid in snap_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                gross += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                gross += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="LIHEAP",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing income facts for LIHEAP.",
            )

        fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, len(snap_ids)),
            case.as_of_recorded,
        )
        if fpl_err or fpl_100 is None:
            return ProgramDetermination(
                program="LIHEAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing LIHEAP FPL parameters.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("liheap_income_limit_bps", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="LIHEAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing LIHEAP parameters.",
            )

        limit_bps = params[("liheap_income_limit_bps", "default")].value_int
        cite = params[("liheap_income_limit_bps", "default")].citation
        fpl_ceiling = (fpl_100 * limit_bps) // 10_000

        # 42 U.S.C. 8624(b)(2)(B): the ceiling is the greater of 150 percent of the poverty
        # level or 60 percent of the State median income. HHS publishes 60 percent of SMI by
        # household size 1 through 12 (LIHEAP IM Attachment 4). Larger households use the
        # 12-person figure.
        household_size = max(1, len(snap_ids))
        smi_key = ("liheap_smi_60pct_annual_cents", f"hh_size:{min(household_size, 12)}")
        smi_params = self._repo.resolve_parameters(
            jurisdiction=case.jurisdiction,
            as_of=case.as_of_date,
            keys_and_dimensions=[smi_key],
            as_of_recorded=case.as_of_recorded,
        )
        smi_param = smi_params.get(smi_key)
        worksheet = [
            WorksheetLine(
                step="gross_income",
                label="Countable Gross Monthly Income",
                amount_cents=gross,
                citation=cite,
            ),
            WorksheetLine(
                step="liheap_fpl_test",
                label="150% of the Poverty Guideline (monthly)",
                amount_cents=fpl_ceiling,
                citation=cite,
            ),
        ]
        citations = [cite]
        ceiling = fpl_ceiling
        limit_test = "150% of the poverty guideline"
        if smi_param is not None:
            smi_monthly = smi_param.value_int // 12
            worksheet.append(
                WorksheetLine(
                    step="liheap_smi_test",
                    label="60% of State Median Income (monthly)",
                    amount_cents=smi_monthly,
                    citation=smi_param.citation,
                )
            )
            citations.append(smi_param.citation)
            if smi_monthly > fpl_ceiling:
                ceiling = smi_monthly
                limit_test = "60% of state median income"
        worksheet.append(
            WorksheetLine(
                step="liheap_limit",
                label=f"LIHEAP Income Ceiling (set by {limit_test})",
                amount_cents=ceiling,
                citation=cite,
            )
        )
        eligible = gross <= ceiling
        return ProgramDetermination(
            program="LIHEAP",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=citations,
            worksheet=worksheet,
            reason=(
                f"Household meets the LIHEAP income ceiling set by {limit_test}."
                if eligible
                else f"Gross income exceeds the LIHEAP ceiling set by {limit_test}."
            ),
        )

    def _eval_eitc(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing = list(units.irs_missing_facts)
        annual_earned = 0
        annual_unearned = 0
        investment_cents = 0
        filer_ages: list[int] = []
        for pid in units.irs_filer_ids:
            p = by_id[pid]
            if p.age is not None:
                filer_ages.append(p.age)
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                annual_earned += p.monthly_wages_cents * 12 + max(
                    0, p.schedule_c_net_profit_cents or 0
                )
            if p.monthly_unearned_income_cents is not None:
                annual_unearned += p.monthly_unearned_income_cents * 12
            if p.annual_investment_income_cents is not None:
                investment_cents += p.annual_investment_income_cents

        if missing:
            return ProgramDetermination(
                program="EITC",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing earned income or dependent facts for EITC.",
            )

        num_kids = min(3, len(units.irs_qualifying_child_ids))
        has_children = num_kids > 0
        kids_key = f"children:{num_kids}"
        filing_dim = "mfj" if units.irs_filing_status == "married_filing_jointly" else "other"
        phaseout_param_key = (
            "eitc_phase_out_start_with_children_cents"
            if has_children
            else "eitc_phase_out_start_no_children_cents"
        )
        completed_dim = f"{filing_dim}:{kids_key}"

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("eitc_max_credit_cents", kids_key),
                ("eitc_phase_in_bps", kids_key),
                ("eitc_phase_out_bps", kids_key),
                (phaseout_param_key, filing_dim),
                ("eitc_completed_phaseout_cents", completed_dim),
                ("eitc_investment_cap_cents", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="EITC",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing EITC parameters.",
            )

        cite = params[("eitc_max_credit_cents", kids_key)].citation
        inv_cap = params[("eitc_investment_cap_cents", "default")].value_int
        if investment_cents > inv_cap or annual_earned <= 0:
            return ProgramDetermination(
                program="EITC",
                status="INELIGIBLE",
                citations=[cite],
                reason=(
                    "Tax unit has $0 earned income or exceeds the IRC § 32(i) investment "
                    "income limit."
                ),
            )

        if not has_children and filer_ages and not any(25 <= a < 65 for a in filer_ages):
            return ProgramDetermination(
                program="EITC",
                status="INELIGIBLE",
                citations=[cite],
                reason=(
                    "Childless EITC under 26 U.S.C. § 32(c)(1)(A)(ii)(II) requires at least "
                    "one filer at least age 25 and under age 65."
                ),
            )

        max_credit = params[("eitc_max_credit_cents", kids_key)].value_int
        phase_in_bps = params[("eitc_phase_in_bps", kids_key)].value_int
        phase_out_bps = params[("eitc_phase_out_bps", kids_key)].value_int
        phase_out_start = params[(phaseout_param_key, filing_dim)].value_int
        completed_phaseout = params[("eitc_completed_phaseout_cents", completed_dim)].value_int

        annual_agi = annual_earned + annual_unearned + investment_cents
        earned_credit = compute_irs_eic_table_credit_cents(
            income_cents=annual_earned,
            max_credit_cents=max_credit,
            phase_in_bps=phase_in_bps,
            phase_out_bps=phase_out_bps,
            phase_out_start_cents=phase_out_start,
            completed_phaseout_cents=completed_phaseout,
        )
        if annual_agi > annual_earned and ((annual_agi + 50) // 100) * 100 >= phase_out_start:
            agi_credit = compute_irs_eic_table_credit_cents(
                income_cents=annual_agi,
                max_credit_cents=max_credit,
                phase_in_bps=phase_in_bps,
                phase_out_bps=phase_out_bps,
                phase_out_start_cents=phase_out_start,
                completed_phaseout_cents=completed_phaseout,
            )
            credit = min(earned_credit, agi_credit)
        else:
            credit = earned_credit

        return ProgramDetermination(
            program="EITC",
            status="ELIGIBLE" if credit > 0 else "INELIGIBLE",
            annual_amount_cents=credit,
            monthly_amount_cents=credit // 12,
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="annual_earned_income",
                    label="Annual Earned Income",
                    amount_cents=annual_earned,
                    citation=cite,
                ),
                WorksheetLine(
                    step="phase_out_start",
                    label="Applicable EITC Phase-Out Threshold",
                    amount_cents=phase_out_start,
                    citation=cite,
                ),
                WorksheetLine(
                    step="eitc_credit",
                    label="Federal Earned Income Tax Credit (IRS EIC Table Whole Dollars)",
                    amount_cents=credit,
                    citation=cite,
                ),
            ],
            reason=(
                "Tax unit qualifies for refundable federal EITC under the IRS EIC Table method."
                if credit > 0
                else "Income exceeds the EITC completed phase-out ceiling."
            ),
        )

    def _eval_ctc_and_actc(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> tuple[ProgramDetermination, ProgramDetermination]:
        missing = list(units.irs_missing_facts)
        annual_earned = 0
        for pid in units.irs_filer_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                annual_earned += p.monthly_wages_cents * 12 + max(
                    0, p.schedule_c_net_profit_cents or 0
                )

        ctc_qualifying_kids = [
            cid
            for cid in units.irs_qualifying_child_ids
            if by_id[cid].age is not None and (by_id[cid].age or 0) < 17
        ]

        if missing:
            m_sorted = sorted(set(missing))
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="MISSING_FACTS",
                    missing_fields=m_sorted,
                    reason="Missing facts for Child Tax Credit.",
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="MISSING_FACTS",
                    missing_fields=m_sorted,
                    reason="Missing facts for Additional Child Tax Credit.",
                ),
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("ctc_max_per_child_cents", "default"),
                ("actc_refundable_cap_cents", "default"),
                ("actc_earned_income_floor_cents", "default"),
                ("actc_phase_in_bps", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            msg = err or "Missing Child Tax Credit parameters."
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="NO_VERIFIED_AUTHORITY",
                    reason=msg,
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="NO_VERIFIED_AUTHORITY",
                    reason=msg,
                ),
            )

        ctc_cite = params[("ctc_max_per_child_cents", "default")].citation
        actc_cite = params[("actc_refundable_cap_cents", "default")].citation
        num_kids = len(ctc_qualifying_kids)

        if num_kids == 0:
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="INELIGIBLE",
                    citations=[ctc_cite],
                    reason="No qualifying children under age 17.",
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="INELIGIBLE",
                    citations=[actc_cite],
                    reason="No qualifying children under age 17.",
                ),
            )

        max_total_ctc = num_kids * params[("ctc_max_per_child_cents", "default")].value_int
        nonrefundable_ctc = min(max_total_ctc, max(0, case.federal_income_tax_liability_cents))
        unused_ctc = max(0, max_total_ctc - nonrefundable_ctc)

        floor_cents = params[("actc_earned_income_floor_cents", "default")].value_int
        phase_bps = params[("actc_phase_in_bps", "default")].value_int
        per_child_cap = params[("actc_refundable_cap_cents", "default")].value_int

        earned_formula = (max(0, annual_earned - floor_cents) * phase_bps) // 10_000
        actc_amount = min(unused_ctc, num_kids * per_child_cap, earned_formula)

        ctc_det = ProgramDetermination(
            program="Child Tax Credit",
            status="ELIGIBLE" if max_total_ctc > 0 else "INELIGIBLE",
            annual_amount_cents=nonrefundable_ctc,
            monthly_amount_cents=nonrefundable_ctc // 12,
            citations=[ctc_cite],
            worksheet=[
                WorksheetLine(
                    step="max_ctc",
                    label="Maximum Child Tax Credit Potential",
                    amount_cents=max_total_ctc,
                    citation=ctc_cite,
                ),
                WorksheetLine(
                    step="nonrefundable_ctc",
                    label="Nonrefundable Child Tax Credit Applied to Tax",
                    amount_cents=nonrefundable_ctc,
                    citation=ctc_cite,
                ),
            ],
            reason="Qualifying children under age 17 eligible under 26 U.S.C. § 24(a).",
        )
        actc_det = ProgramDetermination(
            program="Additional Child Tax Credit",
            status="ELIGIBLE" if actc_amount > 0 else "INELIGIBLE",
            annual_amount_cents=actc_amount,
            monthly_amount_cents=actc_amount // 12,
            citations=[actc_cite],
            worksheet=[
                WorksheetLine(
                    step="unused_ctc",
                    label="Unused Child Tax Credit",
                    amount_cents=unused_ctc,
                    citation=actc_cite,
                ),
                WorksheetLine(
                    step="refundable_actc",
                    label="Refundable Additional Child Tax Credit",
                    amount_cents=actc_amount,
                    citation=actc_cite,
                ),
            ],
            reason=(
                "Refundable portion computed under 26 U.S.C. § 24(d)."
                if actc_amount > 0
                else "No refundable Additional Child Tax Credit available."
            ),
        )
        return ctc_det, actc_det

    def _eval_state_eitc(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        federal_eitc: ProgramDetermination,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination | None:
        nyc_specs = [
            ("nyc_eitc_rate_band_bps", "band:under_5000"),
            ("nyc_eitc_rate_band_bps", "band:7500_to_15000"),
            ("nyc_eitc_rate_band_bps", "band:17500_to_20000"),
            ("nyc_eitc_rate_band_bps", "band:22500_to_40000"),
            ("nyc_eitc_rate_band_bps", "band:42500_plus"),
            ("nyc_eitc_band_threshold_cents", "t1_5000"),
            ("nyc_eitc_band_threshold_cents", "t2_7500"),
            ("nyc_eitc_band_threshold_cents", "t3_15000"),
            ("nyc_eitc_band_threshold_cents", "t4_17500"),
            ("nyc_eitc_band_threshold_cents", "t5_20000"),
            ("nyc_eitc_band_threshold_cents", "t6_22500"),
            ("nyc_eitc_band_threshold_cents", "t7_40000"),
            ("nyc_eitc_band_threshold_cents", "t8_42500"),
            ("nyc_eitc_ramp_slope_ppm", "default"),
        ]
        resolved = self._repo.resolve_parameters(
            jurisdiction=case.jurisdiction,
            as_of=case.as_of_date,
            keys_and_dimensions=[
                ("state_eitc_match_bps", "default"),
                ("state_eitc_match_bps", "childless"),
                ("state_eitc_cap_cents", "default"),
                *nyc_specs,
            ],
            as_of_recorded=case.as_of_recorded,
        )
        if ("state_eitc_match_bps", "default") not in resolved:
            return None

        match_param = resolved[("state_eitc_match_bps", "default")]
        childless_param = resolved.get(("state_eitc_match_bps", "childless"))
        if (
            childless_param is not None
            and not units.irs_qualifying_child_ids
            and childless_param.jurisdiction_code == match_param.jurisdiction_code
        ):
            match_param = childless_param
        cap_rec = resolved.get(("state_eitc_cap_cents", "default"))

        if federal_eitc.status == "MISSING_FACTS":
            return ProgramDetermination(
                program="State Earned Income Tax Credit",
                status="MISSING_FACTS",
                missing_fields=federal_eitc.missing_fields,
                citations=[match_param.citation],
                reason="Awaiting federal EITC earned income and dependent facts.",
            )

        base_state_amount = (federal_eitc.annual_amount_cents * match_param.value_int) // 10_000
        if cap_rec is not None and cap_rec.jurisdiction_code == match_param.jurisdiction_code:
            base_state_amount = min(cap_rec.value_int, base_state_amount)

        # Check for municipal sliding-scale NYC EITC stacked on top of NYS 30% EITC
        has_nyc_schedule = all(spec in resolved for spec in nyc_specs)
        if has_nyc_schedule:
            annual_agi_cents = 0
            for pid in units.irs_filer_ids:
                p = by_id[pid]
                annual_agi_cents += (
                    (p.monthly_wages_cents or 0) * 12
                    + max(0, p.schedule_c_net_profit_cents or 0)
                    + (p.monthly_unearned_income_cents or 0) * 12
                    + (p.annual_investment_income_cents or 0)
                )
            nyagi_dollars = (annual_agi_cents + 50) // 100
            band_rates = {
                "under_5000": resolved[("nyc_eitc_rate_band_bps", "band:under_5000")].value_int,
                "7500_to_15000": resolved[
                    ("nyc_eitc_rate_band_bps", "band:7500_to_15000")
                ].value_int,
                "17500_to_20000": resolved[
                    ("nyc_eitc_rate_band_bps", "band:17500_to_20000")
                ].value_int,
                "22500_to_40000": resolved[
                    ("nyc_eitc_rate_band_bps", "band:22500_to_40000")
                ].value_int,
                "42500_plus": resolved[("nyc_eitc_rate_band_bps", "band:42500_plus")].value_int,
            }
            band_thresholds = {
                dim: resolved[("nyc_eitc_band_threshold_cents", dim)].value_int
                for _, dim in nyc_specs
                if _ == "nyc_eitc_band_threshold_cents"
            }
            slope_ppm = resolved[("nyc_eitc_ramp_slope_ppm", "default")].value_int
            nyc_cite = resolved[("nyc_eitc_rate_band_bps", "band:under_5000")].citation
            nyc_rate_bps = compute_nyc_eitc_rate_bps(
                nyagi_dollars=nyagi_dollars,
                band_rates=band_rates,
                band_thresholds=band_thresholds,
                slope_per_dollar_1e6=slope_ppm,
            )
            nyc_amount = (federal_eitc.annual_amount_cents * nyc_rate_bps) // 10_000
            total_ny_nyc = base_state_amount + nyc_amount
            cites = sorted({match_param.citation, nyc_cite})
            return ProgramDetermination(
                program="State Earned Income Tax Credit",
                status="ELIGIBLE" if total_ny_nyc > 0 else "INELIGIBLE",
                annual_amount_cents=total_ny_nyc,
                monthly_amount_cents=total_ny_nyc // 12,
                citations=cites,
                worksheet=[
                    WorksheetLine(
                        step="nys_eitc",
                        label="New York State Earned Income Credit (30%)",
                        amount_cents=base_state_amount,
                        citation=match_param.citation,
                    ),
                    WorksheetLine(
                        step="nyc_eitc",
                        label=(
                            f"New York City Earned Income Credit "
                            f"({nyc_rate_bps / 100:.2f}% at ${nyagi_dollars:,} NYAGI)"
                        ),
                        amount_cents=nyc_amount,
                        citation=nyc_cite,
                    ),
                    WorksheetLine(
                        step="state_eitc",
                        label="Combined State and Municipal Earned Income Credit",
                        amount_cents=total_ny_nyc,
                        citation=nyc_cite,
                    ),
                ],
                reason=(
                    f"Stacks 30% NYS EITC with {nyc_rate_bps / 100:.2f}% sliding-scale NYC EITC."
                    if total_ny_nyc > 0
                    else "No NYS or NYC EITC payable when federal EITC is $0."
                ),
            )

        return ProgramDetermination(
            program="State Earned Income Tax Credit",
            status="ELIGIBLE" if base_state_amount > 0 else "INELIGIBLE",
            annual_amount_cents=base_state_amount,
            monthly_amount_cents=base_state_amount // 12,
            citations=[match_param.citation],
            worksheet=[
                WorksheetLine(
                    step="state_eitc",
                    label="State/Local Earned Income Credit",
                    amount_cents=base_state_amount,
                    citation=match_param.citation,
                ),
            ],
            reason=(
                "Calculated as jurisdiction percentage match of federal EITC."
                if base_state_amount > 0
                else "No state EITC payable when federal EITC is $0."
            ),
        )

    def _eval_vita_scope(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("vita_schedule_c_expense_cap", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="VITA",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing VITA parameters.",
            )

        cap = params[("vita_schedule_c_expense_cap", "default")].value_int
        cite = params[("vita_schedule_c_expense_cap", "default")].citation

        for pid in units.irs_filer_ids:
            filer = by_id[pid]
            if filer.has_rental_or_k1_income:
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    reason="Rental or K-1 income is Out of Scope under IRS Publication 4012.",
                )
            if filer.has_schedule_c_inventory_or_employees:
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    reason=(
                        "Schedule C with inventory or employees is Out of Scope under "
                        "IRS Publication 4012."
                    ),
                )
            if (
                filer.schedule_c_net_profit_cents is not None
                and filer.schedule_c_net_profit_cents < 0
            ):
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    reason="Schedule C net loss is Out of Scope under IRS Publication 4012.",
                )
            if (
                filer.schedule_c_expenses_cents is not None
                and filer.schedule_c_expenses_cents > cap
            ):
                return ProgramDetermination(
                    program="VITA",
                    status="OUT_OF_SCOPE",
                    citations=[cite],
                    worksheet=[
                        WorksheetLine(
                            step="schedule_c_expenses",
                            label="Reported Schedule C Expenses",
                            amount_cents=filer.schedule_c_expenses_cents,
                            citation=cite,
                        ),
                        WorksheetLine(
                            step="vita_expense_cap",
                            label="IRS Pub. 4012 Schedule C Expense Limit",
                            amount_cents=cap,
                            citation=cite,
                        ),
                    ],
                    reason=(
                        "Schedule C business expenses exceed the IRS Publication 4012 "
                        "scope limit."
                    ),
                )

        if not case.irc_7216_consent_signed:
            return ProgramDetermination(
                program="VITA",
                status="CONSENT_REQUIRED",
                citations=[cite],
                reason=(
                    "Needs more information: confirm the client signed the consent form to use "
                    "their tax information (26 U.S.C. § 7216). The benefit results above do not "
                    "depend on it."
                ),
            )

        return ProgramDetermination(
            program="VITA",
            status="ELIGIBLE",
            citations=[cite],
            reason=(
                "Return is within IRS Publication 4012 VITA scope and IRC § 7216 "
                "consent is verified."
            ),
        )

    def _eval_cross_program_refund_shield(
        self,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        if case.federal_tax_refund_cents is None or case.months_since_tax_refund_receipt is None:
            return ProgramDetermination(
                program="Cross Program",
                status="MISSING_FACTS",
                missing_fields=["federal_tax_refund_cents", "months_since_tax_refund_receipt"],
                reason="Tax refund amount or receipt month not reported.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("tax_refund_resource_shield_mos", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Cross Program",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing 26 U.S.C. § 6409 parameter.",
            )

        shield_mos = params[("tax_refund_resource_shield_mos", "default")].value_int
        cite = params[("tax_refund_resource_shield_mos", "default")].citation
        excluded = case.months_since_tax_refund_receipt <= shield_mos
        countable_res = 0 if excluded else case.federal_tax_refund_cents

        return ProgramDetermination(
            program="Cross Program",
            status="ELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="countable_income",
                    label="Countable Income from Federal Tax Refund",
                    amount_cents=0,
                    citation=cite,
                ),
                WorksheetLine(
                    step="countable_resource",
                    label="Countable Resource from Federal Tax Refund",
                    amount_cents=countable_res,
                    citation=cite,
                ),
            ],
            reason=(
                "Federal tax refunds are excluded from income and excluded from resources for "
                "12 months under 26 U.S.C. § 6409."
            ),
        )

    def _eval_pa_property_tax_rent_rebate(
        self,
        by_id: dict[str, PersonFact],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("pa1000_max_base_rebate_cents", "default"),
                ("pa1000_income_limit_cents", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Pennsylvania Property Tax Rent Rebate Program",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing PA-1000 parameters.",
            )

        max_rebate = params[("pa1000_max_base_rebate_cents", "default")].value_int
        inc_limit = params[("pa1000_income_limit_cents", "default")].value_int
        cite = params[("pa1000_max_base_rebate_cents", "default")].citation

        qualifies_age_or_disability = any(
            (p.age is not None and p.age >= 65) or bool(p.is_elderly_or_disabled)
            for p in by_id.values()
        )
        if not qualifies_age_or_disability:
            return ProgramDetermination(
                program="Pennsylvania Property Tax Rent Rebate Program",
                status="INELIGIBLE",
                citations=[cite],
                reason="No claimant age 65+ or adult with disabilities in household.",
            )

        annual_countable = sum(
            ((p.monthly_wages_cents or 0) * 12)
            + (((p.monthly_unearned_income_cents or 0) * 12) // 2)
            for p in by_id.values()
        )
        eligible = annual_countable <= inc_limit
        return ProgramDetermination(
            program="Pennsylvania Property Tax Rent Rebate Program",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            annual_amount_cents=max_rebate if eligible else 0,
            monthly_amount_cents=(max_rebate // 12) if eligible else 0,
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="pa1000_income",
                    label="PA-1000 Countable Income (50% Social Security Excluded)",
                    amount_cents=annual_countable,
                    citation=cite,
                ),
                WorksheetLine(
                    step="pa1000_limit",
                    label="PA-1000 Income Ceiling",
                    amount_cents=inc_limit,
                    citation=cite,
                ),
            ],
            reason=(
                "Eligible for PA-1000 Property Tax/Rent Rebate."
                if eligible
                else "Countable income exceeds PA-1000 ceiling."
            ),
        )

    def _eval_phl_homestead(self, case: DwellingAndCaseFacts) -> ProgramDetermination:
        if case.is_homeowner_primary_residence is None:
            return ProgramDetermination(
                program="Philadelphia Homestead Exemption",
                status="MISSING_FACTS",
                missing_fields=["is_homeowner_primary_residence"],
                reason="Confirm whether property is owner-occupied primary residence.",
            )
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("phl_homestead_exemption_cents", "default"),
                ("phl_real_estate_tax_rate_ppm", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Philadelphia Homestead Exemption",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing Homestead parameters.",
            )

        exemption = params[("phl_homestead_exemption_cents", "default")].value_int
        tax_rate_ppm = params[("phl_real_estate_tax_rate_ppm", "default")].value_int
        cite = params[("phl_homestead_exemption_cents", "default")].citation
        eff_reduction = (
            min(case.property_assessed_value_cents, exemption)
            if case.property_assessed_value_cents is not None
            else exemption
        )
        annual_savings = (
            (eff_reduction * tax_rate_ppm) // 1_000_000
            if case.is_homeowner_primary_residence
            else 0
        )

        return ProgramDetermination(
            program="Philadelphia Homestead Exemption",
            status="ELIGIBLE" if case.is_homeowner_primary_residence else "INELIGIBLE",
            annual_amount_cents=annual_savings,
            monthly_amount_cents=annual_savings // 12,
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="assessment_reduction",
                    label="Assessed Value Reduction",
                    amount_cents=eff_reduction if case.is_homeowner_primary_residence else 0,
                    citation=cite,
                ),
                WorksheetLine(
                    step="estimated_tax_savings",
                    label="Estimated Annual Real Estate Tax Savings",
                    amount_cents=annual_savings,
                    citation=cite,
                ),
            ],
            reason=(
                "Owner-occupied Philadelphia primary residence qualifies "
                "(mutually exclusive with LOOP)."
                if case.is_homeowner_primary_residence
                else "Property is not an owner-occupied primary residence."
            ),
        )

    def _eval_phl_loop(
        self,
        by_id: dict[str, PersonFact],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing: list[str] = []
        if case.is_homeowner_primary_residence is None:
            missing.append("is_homeowner_primary_residence")
        if case.years_owned_and_occupied is None:
            missing.append("years_owned_and_occupied")
        if case.assessment_increase_1yr_bps is None and case.assessment_increase_5yr_bps is None:
            missing.extend(["assessment_increase_1yr_bps", "assessment_increase_5yr_bps"])
        if case.real_estate_taxes_current_or_in_payment_agreement is None:
            missing.append("real_estate_taxes_current_or_in_payment_agreement")

        annual_hh_income = 0
        for pid, p in by_id.items():
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                annual_hh_income += p.monthly_wages_cents * 12 + max(
                    0, p.schedule_c_net_profit_cents or 0
                )
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                annual_hh_income += p.monthly_unearned_income_cents * 12 + (
                    p.annual_investment_income_cents or 0
                )

        if missing:
            return ProgramDetermination(
                program="Philadelphia Longtime Owner Occupants Program",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason=(
                    "Missing homeowner tenure, assessment spike, tax-compliance status, or "
                    "household income facts for LOOP."
                ),
            )

        hh_dim = f"hh_size:{min(10, max(1, len(by_id)))}"
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("phl_loop_min_tenure_years", "default"),
                ("phl_loop_spike_1yr_bps", "default"),
                ("phl_loop_spike_5yr_bps", "default"),
                ("phl_loop_income_limit_cents", hh_dim),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Philadelphia Longtime Owner Occupants Program",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing LOOP parameters.",
            )

        min_yrs = params[("phl_loop_min_tenure_years", "default")].value_int
        spike_1yr = params[("phl_loop_spike_1yr_bps", "default")].value_int
        spike_5yr = params[("phl_loop_spike_5yr_bps", "default")].value_int
        inc_limit = params[("phl_loop_income_limit_cents", hh_dim)].value_int
        cite = params[("phl_loop_income_limit_cents", hh_dim)].citation

        assert case.years_owned_and_occupied is not None
        meets_owner = bool(case.is_homeowner_primary_residence)
        meets_tenure = case.years_owned_and_occupied >= min_yrs
        meets_spike = (
            (case.assessment_increase_1yr_bps or 0) >= spike_1yr
            or (case.assessment_increase_5yr_bps or 0) >= spike_5yr
        )
        meets_taxes = bool(case.real_estate_taxes_current_or_in_payment_agreement)
        meets_income = annual_hh_income <= inc_limit

        eligible = meets_owner and meets_tenure and meets_spike and meets_taxes and meets_income

        if not meets_taxes:
            reason = (
                "Ineligible for LOOP: property taxes must be current or in an "
                "Owner-Occupied Payment Agreement (OOPA) or installment plan."
            )
        elif not meets_income:
            reason = (
                "Ineligible for LOOP: household annual income exceeds the 120% AMI limit "
                "for family size."
            )
        elif eligible:
            reason = (
                "Meets 10-year owner-occupancy, assessment spike, tax-compliance, and 120% AMI "
                "income criteria for LOOP (mutually exclusive with Homestead Exemption)."
            )
        else:
            reason = "Does not meet primary-residence, 10-year tenure, or assessment spike rules."

        return ProgramDetermination(
            program="Philadelphia Longtime Owner Occupants Program",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="loop_household_income",
                    label="Annual Household Income",
                    amount_cents=annual_hh_income,
                    citation=cite,
                ),
                WorksheetLine(
                    step="loop_income_limit",
                    label="LOOP 120% AMI Income Ceiling",
                    amount_cents=inc_limit,
                    citation=cite,
                ),
            ],
            reason=reason,
        )

    def _eval_phl_wage_tax_refund(self, case: DwellingAndCaseFacts) -> ProgramDetermination:
        if case.phl_wage_tax_withheld_cents is None:
            return ProgramDetermination(
                program="Philadelphia Wage Tax Refund",
                status="MISSING_FACTS",
                missing_fields=["phl_wage_tax_withheld_cents"],
                reason="Missing Philadelphia Wage Tax withheld amount.",
            )
        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("phl_wage_tax_reduced_rate_bps", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Philadelphia Wage Tax Refund",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing Philadelphia Wage Tax Refund parameters.",
            )

        cite = params[("phl_wage_tax_reduced_rate_bps", "default")].citation
        eligible = case.phl_wage_tax_withheld_cents > 0
        return ProgramDetermination(
            program="Philadelphia Wage Tax Refund",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=[cite],
            reason=(
                "Eligible to petition for Schedule SP-linked Philadelphia Wage Tax refund."
                if eligible
                else "No Philadelphia Wage Tax withheld."
            ),
        )
