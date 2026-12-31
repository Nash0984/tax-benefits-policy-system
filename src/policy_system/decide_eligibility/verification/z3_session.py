from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal, cast

import z3
from pydantic import BaseModel, ConfigDict, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_ast import IRProgramName
from policy_system.decide_eligibility.rules.ir_household_bundle import (
    prune_household_program_unknowns,
)
from policy_system.decide_eligibility.verification.prover_denial import (
    clone_case_with_updates,
    clone_person_with_updates,
    prove_snap_denial_unsat_core,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol

AUTHORIZATION_NOTICE = (
    "Calculation is not authorization: official eligibility decisions remain with the "
    "administering public agency."
)

DEFAULT_SESSION_IR_PROGRAMS: tuple[IRProgramName, ...] = (
    "SNAP",
    "Medicaid",
    "CHIP",
    "SSI",
    "TANF",
    "LIHEAP",
    "Child Care Assistance (CCDF)",
    "EITC",
    "Child Tax Credit",
)


class FactAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str = Field(min_length=1, max_length=120)
    person_id: str | None = None
    value: int | bool | str
    source: Literal["user_nl", "document_ocr_vlm", "agency_record", "caseworker_override"] = (
        "user_nl"
    )
    confidence_bps: int = Field(default=10000, ge=0, le=10000)


class RemainingUnknownField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program: str
    field_name: str
    reason: str


class Z3SessionTurnResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    turn_count: int
    agency_id: str
    jurisdiction: str
    as_of_date: date
    evaluated_programs: list[str]
    eligible_programs: list[str]
    ineligible_programs: list[str]
    unknown_programs: list[str]
    remaining_unknowns: list[RemainingUnknownField]
    pruned_irrelevant_count: int
    combined_monthly_support_cents: int
    combined_annual_tax_credits_cents: int
    z3_witness_facts: dict[str, int]
    unsat_cores_by_program: dict[str, list[str]]
    requires_human_authorization: bool = True
    authorization_notice: str = AUTHORIZATION_NOTICE


class Z3IntakeSessionState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    agency_id: str
    jurisdiction: str
    as_of_date: date
    members: list[PersonFact]
    case: DwellingAndCaseFacts
    assertions: list[FactAssertion] = Field(default_factory=list)
    turn_count: int = 0
    created_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_turn_result: Z3SessionTurnResult | None = None


class AmbiguityBranchSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=200)
    person_updates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    case_updates: dict[str, Any] = Field(default_factory=dict)


class BranchOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: str
    label: str
    combined_monthly_support_cents: int
    combined_annual_tax_credits_cents: int
    program_statuses: dict[str, str]
    program_amounts_cents: dict[str, int]


class ProgramBranchDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program: str
    min_amount_cents: int
    max_amount_cents: int
    delta_cents: int
    status_by_branch: dict[str, str]


class AmbiguityBranchComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: str
    as_of_date: date
    branches: list[BranchOutcome]
    branches_agree: bool
    divergent_programs: list[ProgramBranchDelta]
    recommended_clarifying_question: str
    requires_human_authorization: bool = True
    authorization_notice: str = AUTHORIZATION_NOTICE


class ElectionOptionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=200)
    case_updates: dict[str, Any] = Field(default_factory=dict)
    person_updates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    feasible: bool = True
    infeasibility_reason: str | None = None


class ElectionCandidateOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: str
    label: str
    feasible: bool
    infeasibility_reason: str | None = None
    annual_wages_cents: int
    annual_benefits_cents: int
    annual_tax_credits_cents: int
    annual_taxes_cents: int
    net_resources_cents: int
    program_statuses: dict[str, str]


class CrossProgramOptimizationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: str
    as_of_date: date
    z3_optimizer_status: Literal["OPTIMAL", "SAT", "UNSAT"]
    optimal_option_id: str | None = None
    optimal_label: str | None = None
    optimal_net_resources_cents: int = 0
    baseline_net_resources_cents: int = 0
    net_gain_cents: int = 0
    candidate_outcomes: list[ElectionCandidateOutcome]
    witness_model: dict[str, int | str | bool] = Field(default_factory=dict)
    requires_human_authorization: bool = True
    authorization_notice: str = AUTHORIZATION_NOTICE


class Z3ProofVerificationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    checked_programs: list[str] = Field(default_factory=list)
    violations: list[str] = Field(default_factory=list)
    unsat_cores_referenced: dict[str, list[str]] = Field(default_factory=dict)


def _compute_eval_totals(eval_out: MultiProgramEvaluation) -> tuple[int, int]:
    monthly_support = sum(
        r.monthly_amount_cents
        for r in eval_out.results
        if r.status == "ELIGIBLE" and r.monthly_amount_cents > 0
    )
    annual_tax_credits = sum(
        r.annual_amount_cents
        for r in eval_out.results
        if r.status == "ELIGIBLE"
        and r.annual_amount_cents > 0
        and r.monthly_amount_cents == 0
        and r.program != "State Individual Income Tax"
    )
    return monthly_support, annual_tax_credits


def _apply_assertions_to_household(
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    assertions: list[FactAssertion],
) -> tuple[list[PersonFact], DwellingAndCaseFacts]:
    updated_members = list(members)
    updated_case = case
    person_fields = set(PersonFact.model_fields.keys())
    case_fields = set(DwellingAndCaseFacts.model_fields.keys())

    for assertion in assertions:
        if assertion.person_id is not None:
            if assertion.field_name not in person_fields:
                raise ValueError(f"Unknown PersonFact field: {assertion.field_name}")
            matched = False
            next_members: list[PersonFact] = []
            for m in updated_members:
                if m.person_id == assertion.person_id:
                    matched = True
                    next_members.append(
                        clone_person_with_updates(m, **{assertion.field_name: assertion.value})
                    )
                else:
                    next_members.append(m)
            if not matched:
                raise ValueError(f"Unknown person_id in assertion: {assertion.person_id}")
            updated_members = next_members
        elif assertion.field_name in case_fields:
            updated_case = clone_case_with_updates(
                updated_case, **{assertion.field_name: assertion.value}
            )
        elif assertion.field_name in person_fields and updated_members:
            updated_members[0] = clone_person_with_updates(
                updated_members[0], **{assertion.field_name: assertion.value}
            )
        else:
            raise ValueError(f"Unknown household or case field: {assertion.field_name}")
    return updated_members, updated_case


class Z3SessionManager:
    """
    Maintains stateful multi-turn RuleIR + Z3 intake sessions so conversational turns
    and API evaluations accumulate constraints monotonically and ask only for remaining
    OPEN-WORLD UNKNOWN variables that can still flip eligibility.
    """

    def __init__(
        self,
        repo: PolicyRepositoryProtocol,
        evaluator: MultiProgramEvaluator,
    ) -> None:
        self._repo = repo
        self._evaluator = evaluator

    def _persist_state(
        self,
        state: Z3IntakeSessionState,
        *,
        owner_sub: str = "anonymous_applicant",
    ) -> None:
        self._repo.upsert_intake_session(
            session_id=state.session_id,
            agency_id=state.agency_id,
            jurisdiction_code=state.jurisdiction,
            as_of_date=state.as_of_date,
            turn_count=state.turn_count,
            session_payload=state.model_dump(mode="json"),
            owner_sub=owner_sub,
        )

    def create_session(
        self,
        *,
        agency_id: str,
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
        session_id: str | None = None,
        owner_sub: str = "anonymous_applicant",
    ) -> Z3IntakeSessionState:
        sid = session_id or f"z3s_{uuid.uuid4().hex[:16]}"
        state = Z3IntakeSessionState(
            session_id=sid,
            agency_id=agency_id,
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            members=list(members),
            case=case,
        )
        self._persist_state(state, owner_sub=owner_sub)
        return state

    def get_session(
        self,
        session_id: str,
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> Z3IntakeSessionState | None:
        raw = self._repo.get_intake_session(
            session_id,
            agency_id=agency_id,
            owner_sub=owner_sub,
        )
        if raw is None:
            return None
        return Z3IntakeSessionState.model_validate(raw)

    def evaluate_snapshot(
        self,
        *,
        session_id: str,
        turn_count: int,
        agency_id: str,
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
        programs: tuple[IRProgramName, ...] | list[IRProgramName] | None = None,
    ) -> Z3SessionTurnResult:
        eval_out = self._evaluator.evaluate_all(members, case)
        target_programs: tuple[IRProgramName, ...] = (
            tuple(programs) if programs else DEFAULT_SESSION_IR_PROGRAMS
        )

        remaining_unknowns: list[RemainingUnknownField] = []
        seen_pairs: set[tuple[str, str]] = set()
        pruned_total = 0

        for prog in target_programs:
            try:
                report = prune_household_program_unknowns(self._repo, prog, members, case)
            except ValueError:
                continue
            pruned_total += len(report.pruned_irrelevant_unknowns)
            for fld in report.relevant_unknowns:
                pair = (prog, fld)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    remaining_unknowns.append(
                        RemainingUnknownField(
                            program=prog,
                            field_name=fld,
                            reason=f"Z3 open-world check shows {fld} can alter {prog} eligibility or amount.",
                        )
                    )

        eligible_programs: list[str] = []
        ineligible_programs: list[str] = []
        unknown_programs: list[str] = []
        combined_monthly, combined_annual_credits = _compute_eval_totals(eval_out)
        witness_facts: dict[str, int] = {
            "combined_monthly_support_cents": combined_monthly,
            "combined_annual_tax_credits_cents": combined_annual_credits,
        }
        unsat_cores: dict[str, list[str]] = {}

        for det in eval_out.results:
            if det.status == "ELIGIBLE":
                eligible_programs.append(det.program)
            elif det.status == "INELIGIBLE":
                ineligible_programs.append(det.program)
                if det.program == "SNAP":
                    snap_proof = prove_snap_denial_unsat_core(self._repo, members, case)
                    if snap_proof.violated_rule_ids:
                        unsat_cores["SNAP"] = list(snap_proof.violated_rule_ids)
            elif det.status in ("MISSING_FACTS", "INSUFFICIENT_FACTS"):
                unknown_programs.append(det.program)
            witness_facts[f"{det.program}:monthly_cents"] = det.monthly_amount_cents
            witness_facts[f"{det.program}:annual_cents"] = det.annual_amount_cents

        return Z3SessionTurnResult(
            session_id=session_id,
            turn_count=turn_count,
            agency_id=agency_id,
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            evaluated_programs=[r.program for r in eval_out.results],
            eligible_programs=eligible_programs,
            ineligible_programs=ineligible_programs,
            unknown_programs=unknown_programs,
            remaining_unknowns=remaining_unknowns,
            pruned_irrelevant_count=pruned_total,
            combined_monthly_support_cents=combined_monthly,
            combined_annual_tax_credits_cents=combined_annual_credits,
            z3_witness_facts=witness_facts,
            unsat_cores_by_program=unsat_cores,
        )

    def apply_turn_facts(
        self,
        *,
        session_id: str,
        assertions: list[FactAssertion],
        programs: list[IRProgramName] | None = None,
        agency_id: str | None = None,
        owner_sub: str = "anonymous_applicant",
    ) -> Z3SessionTurnResult:
        state = self.get_session(session_id, agency_id=agency_id, owner_sub=owner_sub)
        if state is None:
            raise KeyError(f"Unknown Z3 session_id: {session_id}")
        next_members, next_case = _apply_assertions_to_household(
            state.members, state.case, assertions
        )
        state.members = next_members
        state.case = next_case
        state.assertions.extend(assertions)
        state.turn_count += 1
        state.updated_at_utc = datetime.now(UTC)

        result = self.evaluate_snapshot(
            session_id=state.session_id,
            turn_count=state.turn_count,
            agency_id=state.agency_id,
            members=state.members,
            case=state.case,
            programs=programs,
        )
        state.last_turn_result = result
        self._persist_state(state, owner_sub=owner_sub)
        return result


def solve_ambiguity_branches(
    evaluator: MultiProgramEvaluator,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    branches: list[AmbiguityBranchSpec],
) -> AmbiguityBranchComparison:
    """
    Evaluates multiple candidate interpretations of an ambiguous natural-language
    intake statement through the deterministic evaluator and reports whether all
    branches agree or diverge, with exact integer-cent deltas per program.
    """
    if len(branches) < 2:
        raise ValueError("Ambiguity branching requires at least 2 candidate branches.")

    outcomes: list[BranchOutcome] = []
    all_programs: list[str] = []
    seen_programs: set[str] = set()

    for br in branches:
        br_members = [
            clone_person_with_updates(m, **br.person_updates[m.person_id])
            if m.person_id in br.person_updates
            else m
            for m in members
        ]
        br_case = clone_case_with_updates(case, **br.case_updates) if br.case_updates else case
        ev = evaluator.evaluate_all(br_members, br_case)
        br_monthly, br_annual_credits = _compute_eval_totals(ev)
        statuses: dict[str, str] = {}
        amounts: dict[str, int] = {}
        for det in ev.results:
            statuses[det.program] = det.status
            amounts[det.program] = (
                det.annual_amount_cents if det.annual_amount_cents else det.monthly_amount_cents * 12
            )
            if det.program not in seen_programs:
                seen_programs.add(det.program)
                all_programs.append(det.program)
        outcomes.append(
            BranchOutcome(
                branch_id=br.branch_id,
                label=br.label,
                combined_monthly_support_cents=br_monthly,
                combined_annual_tax_credits_cents=br_annual_credits,
                program_statuses=statuses,
                program_amounts_cents=amounts,
            )
        )

    divergent: list[ProgramBranchDelta] = []
    for prog in all_programs:
        status_map = {o.branch_id: o.program_statuses.get(prog, "UNKNOWN") for o in outcomes}
        amt_vals = [o.program_amounts_cents.get(prog, 0) for o in outcomes]
        min_amt = min(amt_vals)
        max_amt = max(amt_vals)
        if len(set(status_map.values())) > 1 or min_amt != max_amt:
            divergent.append(
                ProgramBranchDelta(
                    program=prog,
                    min_amount_cents=min_amt,
                    max_amount_cents=max_amt,
                    delta_cents=max_amt - min_amt,
                    status_by_branch=status_map,
                )
            )

    branches_agree = len(divergent) == 0
    if branches_agree:
        question = (
            "All candidate interpretations produce identical eligibility and dollar outcomes "
            "across evaluated programs."
        )
    else:
        top = sorted(divergent, key=lambda d: d.delta_cents, reverse=True)[:3]
        summary = ", ".join(f"{d.program} (${d.delta_cents / 100:,.2f}/yr delta)" for d in top)
        labels = " vs. ".join(f"'{o.label}'" for o in outcomes)
        question = f"Please clarify {labels} because these interpretations diverge on: {summary}."

    return AmbiguityBranchComparison(
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date,
        branches=outcomes,
        branches_agree=branches_agree,
        divergent_programs=divergent,
        recommended_clarifying_question=question,
    )


def optimize_cross_program_elections(
    evaluator: MultiProgramEvaluator,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    options: list[ElectionOptionSpec] | None = None,
) -> CrossProgramOptimizationResult:
    """
    Uses z3.Optimize() over discrete household tax and benefit elections evaluated
    by MultiProgramEvaluator to maximize annual integer-cent NetResources subject
    to statutory feasibility constraints.
    """
    if options is None:
        has_dependents = any(
            m.age is not None and m.age < 19 for m in members
        ) or any(m.claimed_as_dependent_by is not None for m in members)
        options = [
            ElectionOptionSpec(
                option_id="single",
                label="File Single",
                case_updates={"filing_status": "single"},
                feasible=True,
            ),
            ElectionOptionSpec(
                option_id="hoh",
                label="File Head of Household",
                case_updates={"filing_status": "hoh"},
                feasible=has_dependents,
                infeasibility_reason=(
                    None if has_dependents else "Requires a qualifying dependent in the household."
                ),
            ),
        ]
        if case.jurisdiction == "phl":
            options.append(
                ElectionOptionSpec(
                    option_id="hoh_loop",
                    label="File Head of Household + Philadelphia LOOP",
                    case_updates={"filing_status": "hoh", "phl_loop_enrolled": True},
                    feasible=bool(has_dependents and case.is_homeowner_primary_residence),
                    infeasibility_reason=(
                        None
                        if (has_dependents and case.is_homeowner_primary_residence)
                        else "Requires qualifying dependent and Philadelphia homeowner status."
                    ),
                )
            )

    if not options:
        raise ValueError("At least one ElectionOptionSpec is required for optimization.")

    candidates: list[ElectionCandidateOutcome] = []
    for opt in options:
        opt_members = [
            clone_person_with_updates(m, **opt.person_updates[m.person_id])
            if m.person_id in opt.person_updates
            else m
            for m in members
        ]
        opt_case = clone_case_with_updates(case, **opt.case_updates) if opt.case_updates else case
        ev = evaluator.evaluate_all(opt_members, opt_case)
        opt_monthly, annual_credits = _compute_eval_totals(ev)
        annual_wages = sum((m.monthly_wages_cents or 0) * 12 for m in opt_members)
        annual_benefits = opt_monthly * 12
        annual_taxes = sum(
            det.annual_amount_cents
            for det in ev.results
            if det.program == "State Individual Income Tax"
        )
        net_resources = annual_wages + annual_benefits + annual_credits - annual_taxes
        candidates.append(
            ElectionCandidateOutcome(
                option_id=opt.option_id,
                label=opt.label,
                feasible=opt.feasible,
                infeasibility_reason=opt.infeasibility_reason,
                annual_wages_cents=annual_wages,
                annual_benefits_cents=annual_benefits,
                annual_tax_credits_cents=annual_credits,
                annual_taxes_cents=annual_taxes,
                net_resources_cents=net_resources,
                program_statuses={det.program: det.status for det in ev.results},
            )
        )

    ctx = z3.Context()
    opt_solver = z3.Optimize(ctx=ctx)
    choice_idx = z3.Int("choice_idx", ctx=ctx)
    net_res_var = z3.Int("net_resources_cents", ctx=ctx)
    opt_solver.add(choice_idx >= 0, choice_idx < len(candidates))

    feasible_clauses: list[z3.BoolRef] = []
    for idx, cand in enumerate(candidates):
        if cand.feasible:
            feasible_clauses.append(choice_idx == idx)
        opt_solver.add(z3.Implies(choice_idx == idx, net_res_var == cand.net_resources_cents))

    if not feasible_clauses:
        opt_solver.add(z3.BoolVal(False, ctx=ctx))
    else:
        opt_solver.add(z3.Or(*feasible_clauses))

    opt_solver.maximize(net_res_var)
    check_status = opt_solver.check()
    baseline_net = candidates[0].net_resources_cents

    if check_status != z3.sat:
        return CrossProgramOptimizationResult(
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            z3_optimizer_status="UNSAT",
            baseline_net_resources_cents=baseline_net,
            candidate_outcomes=candidates,
        )

    model = opt_solver.model()
    chosen_idx = int(cast(z3.IntNumRef, model.evaluate(choice_idx)).as_long())
    chosen = candidates[chosen_idx]
    return CrossProgramOptimizationResult(
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date,
        z3_optimizer_status="OPTIMAL",
        optimal_option_id=chosen.option_id,
        optimal_label=chosen.label,
        optimal_net_resources_cents=chosen.net_resources_cents,
        baseline_net_resources_cents=baseline_net,
        net_gain_cents=chosen.net_resources_cents - baseline_net,
        candidate_outcomes=candidates,
        witness_model={
            "choice_idx": chosen_idx,
            "optimal_option_id": chosen.option_id,
            "net_resources_cents": chosen.net_resources_cents,
            "feasible": chosen.feasible,
        },
    )


def verify_response_against_z3_proof(
    answer_text: str,
    session_result: Z3SessionTurnResult,
) -> Z3ProofVerificationResult:
    """
    Verifies that natural-language eligibility statements in an assistant response
    do not contradict the deterministic Z3 session witness or minimal UNSAT cores.
    """
    violations: list[str] = []
    checked_programs: list[str] = []
    unsat_referenced: dict[str, list[str]] = {}
    lower_text = answer_text.lower()

    negated_elig_rx = re.compile(
        r"\b(?:not|no\s+longer|ineligible|does\s+not|do\s+not|doesn't|don't)\s+"
        r"(?:eligible|qualify|qualifies|approved)\b"
    )
    pos_elig_rx = re.compile(r"\b(?:is\s+eligible|are\s+eligible|qualifies|approved)\b")

    for prog in session_result.eligible_programs:
        p_low = prog.lower()
        if p_low in lower_text:
            checked_programs.append(prog)
            for sentence in re.split(r"[.!?\n]+", lower_text):
                if p_low in sentence and negated_elig_rx.search(sentence):
                    violations.append(
                        f"Response states {prog} is ineligible, contradicting Z3 ELIGIBLE witness."
                    )

    for prog in session_result.ineligible_programs:
        p_low = prog.lower()
        if p_low in lower_text:
            checked_programs.append(prog)
            if prog in session_result.unsat_cores_by_program:
                unsat_referenced[prog] = list(session_result.unsat_cores_by_program[prog])
            for sentence in re.split(r"[.!?\n]+", lower_text):
                if (
                    p_low in sentence
                    and pos_elig_rx.search(sentence)
                    and not negated_elig_rx.search(sentence)
                ):
                    violations.append(
                        f"Response states {prog} is eligible, contradicting Z3 INELIGIBLE/UNSAT proof."
                    )

    return Z3ProofVerificationResult(
        passed=len(violations) == 0,
        checked_programs=checked_programs,
        violations=violations,
        unsat_cores_referenced=unsat_referenced,
    )
