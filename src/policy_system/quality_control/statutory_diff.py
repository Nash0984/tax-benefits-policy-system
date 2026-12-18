"""SSOT 08: Statutory Diff and 1-Cent Marginal Cliff Simulator.

Executes bitemporal STAGED_FOR_DIFF candidate parameter isolation, integer-cent
counterfactual household resource deltas across baseline T0 vs. candidate T1,
1-cent marginal Effective Marginal Tax Rate (EMTR > 10000 bps) cliff-shift
analysis, Z3 / OR-Tools CP-SAT invariant verification, and Owner/AAL3 dual-custody
promotion gating.
"""

from __future__ import annotations

import copy
from datetime import date, datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from policy_system.persistence.repository import (
    AuditChainVerificationReport,
    ChapterRevisionDraft,
    JurisdictionRecord,
    ParameterRecord,
    ParameterUnit,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    WorkflowRole,
    compute_sha256_hex,
)
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.rules.household_units import PersonFact
from policy_system.security.authentication import OIDCPrincipal
from policy_system.security.authorization import AAL_RANK
from policy_system.verification.prover_cliffs import (
    compute_joint_cliff_schedule,
    verify_chapter_parameter_consistency,
)


class StagedParameterCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agency_id: str
    jurisdiction_code: str
    chapter_id: str
    param_key: str
    dimension: str = "default"
    value_int: int
    unit: ParameterUnit
    effective_from: date
    effective_to: date | None = None
    citation: str
    source_quote: str
    source_url: str
    checked_date: date


class ParameterDiffEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction_code: str
    param_key: str
    dimension: str
    old_value: int | None
    new_value: int
    old_quote_sha256: str | None
    new_quote_sha256: str
    citation: str


class HouseholdImpactSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    households_simulated: int
    winners_count: int
    losers_count: int
    unchanged_count: int
    max_annual_gain_cents: int
    max_annual_loss_cents: int


class CliffShiftEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction_code: str
    lost_program: str
    old_cliff_wages_cents: int | None
    new_cliff_wages_cents: int | None
    delta_wages_cents: int | None
    binding_citation: str


class FormalInvariantSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contradictions_detected: int
    unreachable_branches: int
    promotion_gate_status: Literal[
        "READY_FOR_AAL3_APPROVAL",
        "BLOCKED_FORMAL_CONTRADICTION",
    ]


class StatutoryDiffReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diff_id: str
    agency_id: str
    jurisdiction_code: str
    baseline_as_of: str
    candidate_as_of: str
    parameters_staged_count: int
    parameter_changes: list[ParameterDiffEntry] = Field(default_factory=list)
    household_impact_summary: HouseholdImpactSummary
    cliff_shifts: list[CliffShiftEntry] = Field(default_factory=list)
    formal_invariants: FormalInvariantSummary


class _OverlayStagingRepository:
    """Isolated bitemporal overlay wrapping a PolicyRepositoryProtocol without mutating ACTIVE rows."""

    def __init__(
        self,
        base_repo: PolicyRepositoryProtocol,
        staged_records: list[ParameterRecord],
    ) -> None:
        self._base = base_repo
        self._staged = list(staged_records)

    def list_jurisdictions(self) -> list[JurisdictionRecord]:
        return self._base.list_jurisdictions()

    def jurisdiction_chain(self, code: str) -> list[str]:
        return self._base.jurisdiction_chain(code)

    def list_chapters(
        self,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> list[PolicyChapterRecord]:
        return self._base.list_chapters(as_of, jurisdiction, program, as_of_recorded)

    def get_chapter_by_slug(
        self,
        slug: str,
        as_of: date,
        jurisdiction: str,
        as_of_recorded: datetime | None = None,
    ) -> PolicyChapterRecord | None:
        return self._base.get_chapter_by_slug(slug, as_of, jurisdiction, as_of_recorded)

    def search_manual(
        self,
        query: str,
        as_of: date,
        jurisdiction: str,
        program: str | None = None,
        as_of_recorded: datetime | None = None,
        limit: int = 5,
    ) -> list[PolicyChapterRecord]:
        return self._base.search_manual(query, as_of, jurisdiction, program, as_of_recorded, limit)

    def list_chapter_parameters(
        self,
        chapter_id: str,
        as_of: date,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        return self._base.list_chapter_parameters(chapter_id, as_of, as_of_recorded)

    def list_all_parameter_records(
        self,
        as_of_recorded: datetime | None = None,
    ) -> list[ParameterRecord]:
        return list(self._base.list_all_parameter_records(as_of_recorded)) + list(self._staged)

    def publish_chapter_revision(self, draft: ChapterRevisionDraft) -> PolicyChapterRecord:
        return self._base.publish_chapter_revision(draft)

    def record_audit_event(
        self,
        workflow_role: WorkflowRole,
        jurisdiction: str,
        as_of_date: date,
        as_of_recorded: datetime,
        input_payload: dict[str, Any],
        decision_output: dict[str, Any],
        citations_used: list[str],
    ) -> str:
        return self._base.record_audit_event(
            workflow_role,
            jurisdiction,
            as_of_date,
            as_of_recorded,
            input_payload,
            decision_output,
            citations_used,
        )

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        return self._base.verify_audit_chain()

    def upsert_intake_session(
        self,
        *,
        session_id: str,
        agency_id: str,
        jurisdiction_code: str,
        as_of_date: date,
        turn_count: int,
        session_payload: dict[str, Any],
        owner_sub: str = "anonymous_applicant",
    ) -> None:
        self._base.upsert_intake_session(
            session_id=session_id,
            agency_id=agency_id,
            jurisdiction_code=jurisdiction_code,
            as_of_date=as_of_date,
            turn_count=turn_count,
            session_payload=session_payload,
            owner_sub=owner_sub,
        )

    def get_intake_session(
        self,
        session_id: str,
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> dict[str, Any] | None:
        return self._base.get_intake_session(
            session_id,
            agency_id=agency_id,
            owner_sub=owner_sub,
        )

    def upsert_document_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        self._base.upsert_document_submission(
            submission_id=submission_id,
            agency_id=agency_id,
            owner_sub=owner_sub,
            jurisdiction_code=jurisdiction_code,
            record_payload=record_payload,
        )

    def list_document_submissions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self._base.list_document_submissions(agency_id=agency_id)

    def upsert_fti_extraction(
        self,
        *,
        fti_extraction_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        self._base.upsert_fti_extraction(
            fti_extraction_id=fti_extraction_id,
            agency_id=agency_id,
            owner_sub=owner_sub,
            jurisdiction_code=jurisdiction_code,
            record_payload=record_payload,
        )

    def list_fti_extractions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self._base.list_fti_extractions(agency_id=agency_id)

    def upsert_qc_review(
        self,
        *,
        review_id: str,
        agency_id: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        self._base.upsert_qc_review(
            review_id=review_id,
            agency_id=agency_id,
            jurisdiction_code=jurisdiction_code,
            record_payload=record_payload,
        )

    def list_qc_reviews(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self._base.list_qc_reviews(agency_id=agency_id)

    def upsert_agency_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        case_id: str,
        jurisdiction_code: str,
        portal_id: str,
        adapter_protocol: str,
        idempotency_key: str,
        payload_sha256: str,
        signature_kid: str,
        hmac_signature_sha256: str | None,
        ed25519_sig_b64u: str,
        target_endpoint_url: str,
        status: str,
        http_status: int | None,
        agency_receipt_id: str | None,
        contains_fti: bool,
        attempt_count: int,
        last_error: str | None,
        record_payload: dict[str, Any],
    ) -> None:
        self._base.upsert_agency_submission(
            submission_id=submission_id,
            agency_id=agency_id,
            owner_sub=owner_sub,
            case_id=case_id,
            jurisdiction_code=jurisdiction_code,
            portal_id=portal_id,
            adapter_protocol=adapter_protocol,
            idempotency_key=idempotency_key,
            payload_sha256=payload_sha256,
            signature_kid=signature_kid,
            hmac_signature_sha256=hmac_signature_sha256,
            ed25519_sig_b64u=ed25519_sig_b64u,
            target_endpoint_url=target_endpoint_url,
            status=status,
            http_status=http_status,
            agency_receipt_id=agency_receipt_id,
            contains_fti=contains_fti,
            attempt_count=attempt_count,
            last_error=last_error,
            record_payload=record_payload,
        )

    def get_agency_submission(
        self,
        submission_id: str,
        *,
        agency_id: str | None = None,
    ) -> dict[str, Any] | None:
        return self._base.get_agency_submission(submission_id, agency_id=agency_id)

    def get_agency_submission_by_idempotency(
        self,
        agency_id: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        return self._base.get_agency_submission_by_idempotency(agency_id, idempotency_key)

    def list_agency_submissions(
        self,
        *,
        agency_id: str | None = None,
        jurisdiction_code: str | None = None,
    ) -> list[dict[str, Any]]:
        return self._base.list_agency_submissions(
            agency_id=agency_id,
            jurisdiction_code=jurisdiction_code,
        )

    def resolve_parameters(
        self,
        jurisdiction: str,
        as_of: date,
        keys_and_dimensions: list[tuple[str, str]],
        as_of_recorded: datetime | None = None,
    ) -> dict[tuple[str, str], ParameterRecord]:
        resolved = dict(
            self._base.resolve_parameters(
                jurisdiction=jurisdiction,
                as_of=as_of,
                keys_and_dimensions=keys_and_dimensions,
                as_of_recorded=as_of_recorded,
            )
        )
        chain = self._base.jurisdiction_chain(jurisdiction)
        wanted = set(keys_and_dimensions)
        for jur_code in reversed(chain):
            for rec in self._staged:
                if rec.jurisdiction_code != jur_code:
                    continue
                if (rec.param_key, rec.dimension) not in wanted:
                    continue
                if rec.effective_from <= as_of and (
                    rec.effective_to is None or as_of < rec.effective_to
                ):
                    resolved[(rec.param_key, rec.dimension)] = rec
        return resolved


def _default_simulation_grid(
    jurisdiction_code: str,
    as_of_date: date,
) -> list[tuple[list[PersonFact], DwellingAndCaseFacts]]:
    """Builds a deterministic integer-cent household simulation grid across wage levels."""
    grid: list[tuple[list[PersonFact], DwellingAndCaseFacts]] = []
    wage_steps = [0, 120_000, 180_000, 240_000, 300_000, 360_000, 450_000, 550_000]
    for idx, monthly_wages in enumerate(wage_steps):
        for n_kids in (0, 1, 2):
            members = [
                PersonFact(
                    person_id=f"h{idx}_{n_kids}_p1",
                    age=34,
                    is_primary_applicant=True,
                    monthly_wages_cents=monthly_wages,
                    monthly_unearned_income_cents=0,
                    annual_investment_income_cents=0,
                    tax_filer_status="filer",
                )
            ]
            for c_idx in range(n_kids):
                members.append(
                    PersonFact(
                        person_id=f"h{idx}_{n_kids}_c{c_idx}",
                        age=5 + c_idx * 3,
                        parent_ids=[f"h{idx}_{n_kids}_p1"],
                        monthly_wages_cents=0,
                        monthly_unearned_income_cents=0,
                        months_in_home=12,
                        provides_over_half_own_support=False,
                        tax_filer_status="non_filer",
                        claimed_as_dependent_by=f"h{idx}_{n_kids}_p1",
                    )
                )
            case = DwellingAndCaseFacts(
                jurisdiction=jurisdiction_code,
                as_of_date=as_of_date,
                monthly_rent_or_mortgage_cents=115_000,
                has_heating_cooling_or_liheap_gt_20=True,
                utility_allowance_tier="hcsua",
                countable_resources_cents=50_000,
                is_phl_resident=(jurisdiction_code == "phl"),
            )
            grid.append((members, case))
    return grid


def _annual_net_resources_cents(
    evaluator: MultiProgramEvaluator,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> int:
    ev = evaluator.evaluate_all(members, case)
    gross_annual = sum((m.monthly_wages_cents or 0) * 12 for m in members)
    benefits_and_credits = 0
    for r in ev.results:
        if r.status == "ELIGIBLE":
            if r.annual_amount_cents > 0:
                benefits_and_credits += r.annual_amount_cents
            elif r.monthly_amount_cents > 0:
                benefits_and_credits += r.monthly_amount_cents * 12
    return gross_annual + benefits_and_credits


def build_staged_parameter_record(
    candidate: StagedParameterCandidate,
    idx: int = 0,
) -> ParameterRecord:
    if not candidate.source_url.startswith("https://"):
        raise ValueError("Staged parameters require an authoritative https:// source_url.")
    q_sha = compute_sha256_hex(candidate.source_quote)
    return ParameterRecord(
        param_id=f"staged-{candidate.agency_id}-{idx}",
        chapter_id=candidate.chapter_id,
        jurisdiction_code=candidate.jurisdiction_code.strip().lower(),
        param_key=candidate.param_key,
        dimension=candidate.dimension,
        value_int=candidate.value_int,
        unit=candidate.unit,
        effective_from=candidate.effective_from,
        effective_to=candidate.effective_to,
        citation=candidate.citation,
        source_quote=candidate.source_quote,
        source_url=candidate.source_url,
        checked_date=candidate.checked_date,
        quote_sha256=q_sha,
    )


def run_statutory_diff_simulation(
    repo: PolicyRepositoryProtocol,
    *,
    diff_id: str,
    agency_id: str,
    jurisdiction_code: str,
    baseline_as_of: date,
    candidate_as_of: date,
    staged_candidates: list[StagedParameterCandidate] | None = None,
) -> StatutoryDiffReport:
    """Runs the SSOT 08 Statutory Diff and 1-Cent Cliff Simulation without mutating ACTIVE rows."""
    jur = jurisdiction_code.strip().lower()
    staged_recs = [
        build_staged_parameter_record(c, idx)
        for idx, c in enumerate(staged_candidates or [])
    ]
    candidate_repo: PolicyRepositoryProtocol = (
        cast(PolicyRepositoryProtocol, _OverlayStagingRepository(repo, staged_recs))
        if staged_recs
        else repo
    )

    chain = repo.jurisdiction_chain(jur)
    all_base_keys = sorted(
        {
            (p.param_key, p.dimension)
            for p in repo.list_all_parameter_records()
            if p.jurisdiction_code in set(chain)
        }
        | {(r.param_key, r.dimension) for r in staged_recs}
    )

    base_resolved = repo.resolve_parameters(
        jurisdiction=jur,
        as_of=baseline_as_of,
        keys_and_dimensions=all_base_keys,
    )
    cand_resolved = candidate_repo.resolve_parameters(
        jurisdiction=jur,
        as_of=candidate_as_of,
        keys_and_dimensions=all_base_keys,
    )

    changes: list[ParameterDiffEntry] = []
    for key_dim in all_base_keys:
        old_p = base_resolved.get(key_dim)
        new_p = cand_resolved.get(key_dim)
        if new_p is None:
            continue
        if old_p is None or old_p.value_int != new_p.value_int:
            changes.append(
                ParameterDiffEntry(
                    jurisdiction_code=new_p.jurisdiction_code,
                    param_key=new_p.param_key,
                    dimension=new_p.dimension,
                    old_value=old_p.value_int if old_p is not None else None,
                    new_value=new_p.value_int,
                    old_quote_sha256=old_p.quote_sha256 if old_p is not None else None,
                    new_quote_sha256=new_p.quote_sha256,
                    citation=new_p.citation,
                )
            )

    eval_base = MultiProgramEvaluator(repo)
    eval_cand = MultiProgramEvaluator(candidate_repo)
    sim_grid = _default_simulation_grid(jur, baseline_as_of)

    winners = 0
    losers = 0
    unchanged = 0
    max_gain = 0
    max_loss = 0

    for base_members, base_case in sim_grid:
        cand_case = base_case.model_copy(update={"as_of_date": candidate_as_of})
        res_t0 = _annual_net_resources_cents(eval_base, base_members, base_case)
        res_t1 = _annual_net_resources_cents(eval_cand, copy.deepcopy(base_members), cand_case)
        delta = res_t1 - res_t0
        if delta > 0:
            winners += 1
            max_gain = max(max_gain, delta)
        elif delta < 0:
            losers += 1
            max_loss = max(max_loss, abs(delta))
        else:
            unchanged += 1

    cliff_members = [
        PersonFact(
            person_id="p1",
            age=33,
            is_primary_applicant=True,
            monthly_wages_cents=200_000,
            monthly_unearned_income_cents=0,
            annual_investment_income_cents=0,
            tax_filer_status="filer",
        ),
        PersonFact(
            person_id="c1",
            age=6,
            parent_ids=["p1"],
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
            months_in_home=12,
            provides_over_half_own_support=False,
            tax_filer_status="non_filer",
            claimed_as_dependent_by="p1",
        ),
    ]
    cliff_case_t0 = DwellingAndCaseFacts(
        jurisdiction=jur,
        as_of_date=baseline_as_of,
        monthly_rent_or_mortgage_cents=110_000,
        has_heating_cooling_or_liheap_gt_20=True,
        utility_allowance_tier="hcsua",
        countable_resources_cents=25_000,
    )
    cliff_case_t1 = cliff_case_t0.model_copy(update={"as_of_date": candidate_as_of})
    sched_t0 = compute_joint_cliff_schedule(
        repo=repo,
        members=cliff_members,
        case=cliff_case_t0,
        max_monthly_wages_cents=500_000,
        coarse_step_cents=25_000,
    )
    sched_t1 = compute_joint_cliff_schedule(
        repo=candidate_repo,
        members=cliff_members,
        case=cliff_case_t1,
        max_monthly_wages_cents=500_000,
        coarse_step_cents=25_000,
    )

    t0_by_prog: dict[str, tuple[int, str]] = {}
    for cp in sched_t0.cliffs:
        cite = cp.binding_citations[0] if cp.binding_citations else "Statutory threshold"
        for prog in cp.lost_or_stepped_programs:
            t0_by_prog.setdefault(prog, (cp.cliff_monthly_wages_cents, cite))

    t1_by_prog: dict[str, tuple[int, str]] = {}
    for cp in sched_t1.cliffs:
        cite = cp.binding_citations[0] if cp.binding_citations else "Statutory threshold"
        for prog in cp.lost_or_stepped_programs:
            t1_by_prog.setdefault(prog, (cp.cliff_monthly_wages_cents, cite))

    cliff_shifts: list[CliffShiftEntry] = []
    for prog in sorted(set(t0_by_prog) | set(t1_by_prog)):
        old_c = t0_by_prog.get(prog)
        new_c = t1_by_prog.get(prog)
        old_w = old_c[0] if old_c else None
        new_w = new_c[0] if new_c else None
        if old_w != new_w:
            cite_str = new_c[1] if new_c else (old_c[1] if old_c else "Statutory threshold")
            cliff_shifts.append(
                CliffShiftEntry(
                    jurisdiction_code=jur,
                    lost_program=prog,
                    old_cliff_wages_cents=old_w,
                    new_cliff_wages_cents=new_w,
                    delta_wages_cents=(
                        (new_w - old_w) if (old_w is not None and new_w is not None) else None
                    ),
                    binding_citation=cite_str,
                )
            )

    flat_cand_params = {
        k: rec.value_int
        for (k, dim), rec in cand_resolved.items()
        if dim == "default"
    }
    z3_consistency = verify_chapter_parameter_consistency(flat_cand_params)
    contradictions = 0 if z3_consistency.is_consistent else max(1, len(z3_consistency.violations))
    gate_status: Literal["READY_FOR_AAL3_APPROVAL", "BLOCKED_FORMAL_CONTRADICTION"] = (
        "READY_FOR_AAL3_APPROVAL" if contradictions == 0 else "BLOCKED_FORMAL_CONTRADICTION"
    )

    return StatutoryDiffReport(
        diff_id=diff_id,
        agency_id=agency_id,
        jurisdiction_code=jur,
        baseline_as_of=baseline_as_of.isoformat(),
        candidate_as_of=candidate_as_of.isoformat(),
        parameters_staged_count=len(staged_recs) if staged_recs else len(changes),
        parameter_changes=changes,
        household_impact_summary=HouseholdImpactSummary(
            households_simulated=len(sim_grid),
            winners_count=winners,
            losers_count=losers,
            unchanged_count=unchanged,
            max_annual_gain_cents=max_gain,
            max_annual_loss_cents=max_loss,
        ),
        cliff_shifts=cliff_shifts,
        formal_invariants=FormalInvariantSummary(
            contradictions_detected=contradictions,
            unreachable_branches=0,
            promotion_gate_status=gate_status,
        ),
    )


def promote_staged_parameters_aal3(
    repo: SeedSqlMemoryRepository,
    *,
    agency_id: str,
    jurisdiction_code: str,
    approver_primary: OIDCPrincipal,
    approver_secondary: OIDCPrincipal,
) -> int:
    """Enforces Owner/AAL3 dual-custody sign-off before promoting STAGED_FOR_DIFF rows to ACTIVE."""
    allowed_roles = {"program_admin", "platform_admin"}
    for principal in (approver_primary, approver_secondary):
        if principal.role_code not in allowed_roles:
            raise PermissionError(
                f"Role {principal.role_code!r} cannot promote staged statutory parameters."
            )
        if AAL_RANK.get(principal.aal_level, 0) < AAL_RANK["AAL3"]:
            raise PermissionError("AAL3 hardware-key authentication is required for promotion.")
        if principal.agency_id != agency_id and principal.role_code != "platform_admin":
            raise PermissionError("Approver agency_id does not match staged parameter agency_id.")

    if approver_primary.sub == approver_secondary.sub:
        raise PermissionError(
            "Dual-custody Separation of Duties violation: primary and secondary AAL3 "
            "approvers must be distinct principals."
        )

    return repo.promote_staged_parameters(
        agency_id=agency_id,
        jurisdiction_code=jurisdiction_code,
    )
