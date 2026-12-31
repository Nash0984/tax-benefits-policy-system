from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, date, datetime
from typing import Any, cast

from fastapi.encoders import jsonable_encoder

from policy_system.check_documents.blob_storage import (
    ObjectStoragePort,
    build_object_storage_from_env,
)
from policy_system.check_documents.calibration import (
    CalibrationPolicy,
)
from policy_system.check_documents.documents import (
    DocumentSubmissionEvaluationResponse,
    DocumentSufficiencyLedger,
    MappedCaseEvaluationResponse,
    PreClassifiedDocument,
    RequiredDocumentChecklist,
    SufficiencyTelemetryReport,
)
from policy_system.check_documents.documents import (
    build_required_documents_checklist as _build_doc_checklist,
)
from policy_system.check_documents.documents import (
    map_confirmed_documents_to_case as _map_docs_to_case,
)
from policy_system.check_documents.ingestion_worker import (
    NeurosymbolicIngestionQueue,
)
from policy_system.connect_software.api_models import (
    _TAX_CREDIT_PROGRAMS,
    REFERENCE_TOPICS,
    AudienceLens,
    AuthorityDrawer,
    DenialProofRequest,
    DocumentChecklistRequest,
    DocumentMapToCaseRequest,
    DocumentReviewDecisionRequest,
    EvaluationRequest,
    ExParteRenewalRequest,
    HouseholdUnitExplainer,
    HumanCenteredEvaluationResponse,
    JointCliffRequest,
    ManualSearchResponse,
    NoticeGenerationRequest,
    PhlReliefCompareRequest,
    ProgramViewCard,
    ProrateInitialRequest,
    ProvenanceSummaryResponse,
    QCFNS380ReviewCreateRequest,
    QCPreIssuanceRequest,
    Z3AmbiguityRequest,
    Z3OptimizeRequest,
    Z3SessionCreateRequest,
    Z3SessionTurnRequest,
    format_cents_usd,
)
from policy_system.decide_eligibility.rules.evaluator import (
    MultiProgramEvaluation,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.ex_parte_renewals import (
    ExParteRenewalReport,
    evaluate_ex_parte_renewal,
)
from policy_system.decide_eligibility.rules.figure_years import figure_year_notes
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.decide_eligibility.rules.staleness import (
    ParameterWindowAuditReport,
    RegulatoryStalenessReport,
    audit_sql_parameter_windows,
    check_regulatory_sources,
)
from policy_system.decide_eligibility.verification.oracle import (
    OracleSigningKeyManager,
)
from policy_system.decide_eligibility.verification.prover_cliffs import (
    compare_phl_homestead_vs_loop_10yr,
    compute_joint_cliff_schedule,
    solve_snap_gross_income_cliff,
    verify_chapter_parameter_consistency,
)
from policy_system.decide_eligibility.verification.prover_denial import (
    JointCliffSchedule,
    PropertyReliefComparison,
    Z3DenialProof,
    prove_program_denial,
    prove_snap_denial_unsat_core,
)
from policy_system.decide_eligibility.verification.solver_pool import PreWarmedCpSatPool
from policy_system.decide_eligibility.verification.z3_session import (
    AmbiguityBranchComparison,
    CrossProgramOptimizationResult,
    Z3IntakeSessionState,
    Z3SessionManager,
    Z3SessionTurnResult,
    optimize_cross_program_elections,
    solve_ambiguity_branches,
)
from policy_system.read_and_change_rules.policy_chat import (
    ChatProviderStatus,
    ChatRequest,
    ChatTurnResponse,
    GroundedPolicyChatOrchestrator,
    LLMClientProtocol,
    RuleMapRequest,
    RuleMapResponse,
    RuleSuggestionItem,
    TermHelpItem,
)
from policy_system.read_and_change_rules.policy_sources.policy_authoring import (
    PolicyAuthoringService,
)
from policy_system.read_and_change_rules.policy_sources.source_evidence import SourceTextRetriever
from policy_system.settings import PolicySystemSettings, audit_logging_enabled_from_env
from policy_system.sign_in_and_access.authentication import (
    OIDCPrincipal,
)
from policy_system.sign_in_and_access.authorization import (
    HybridRBACEnforcer,
    verify_rls_catalog_coverage_from_sql,
)
from policy_system.stored_records.repository import (
    AuditChainVerificationReport,
    ChapterRevisionDraft,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    verify_parameter_against_quote,
)
from policy_system.work_a_case.notices.generator import (
    StatutoryNotice,
    generate_statutory_notice,
)
from policy_system.work_a_case.quality_control.application_result_checks import (
    run_application_qc_checks,
)
from policy_system.work_a_case.quality_control.fns380_models import (
    FNS380CaseReviewRecord,
    build_qc_case_review_from_evaluations,
)
from policy_system.work_a_case.quality_control.pre_issuance import (
    InitialProrationTrace,
    PayConversionMode,
    PayConversionTrace,
    PayFrequency,
    PreIssuanceQCReport,
    convert_pay_to_monthly_cents,
    prorate_initial_snap_allotment,
    run_pre_issuance_qc_check,
)
from policy_system.work_a_case.tax_consent import (
    IRC7216ConsentReceipt,
    IRC7216ConsentRequest,
    IRC7216ConsentVerification,
    issue_irc_7216_consent,
    verify_irc_7216_consent_token,
)

_CHAT_TURNS_AT_ONCE = threading.BoundedSemaphore(2)

class PolicyService:
    def __init__(
        self,
        repo: PolicyRepositoryProtocol,
        llm_client: LLMClientProtocol | None = None,
        settings: PolicySystemSettings | None = None,
        storage: ObjectStoragePort | None = None,
        source_retriever: SourceTextRetriever | None = None,
    ) -> None:
        rls_ddl_check = verify_rls_catalog_coverage_from_sql()
        if not rls_ddl_check.passed:
            raise RuntimeError(f"Fail-closed RLS DDL check failed: {rls_ddl_check.detail}")
        self._repo = repo
        self._evaluator = MultiProgramEvaluator(repo)
        self.z3_sessions = Z3SessionManager(repo, self._evaluator)
        self.storage: ObjectStoragePort = storage or build_object_storage_from_env()
        self.solver_pool = PreWarmedCpSatPool()
        self.oracle_keys = OracleSigningKeyManager()
        self.active_calibration: CalibrationPolicy | None = None
        self.documents = DocumentSufficiencyLedger(repo, settings=settings)
        self.ingestion_queue = NeurosymbolicIngestionQueue(
            repo=repo,
            storage=self.storage,
            ledger=self.documents,
            solver_pool=self.solver_pool,
        )
        self.rbac = HybridRBACEnforcer(repo=repo)
        self._chat = GroundedPolicyChatOrchestrator(
            self,
            llm_client=llm_client,
            settings=settings,
        )
        self.policy_authoring = PolicyAuthoringService(
            repo, settings=settings, source_retriever=source_retriever,
        )

    def evaluate_document(
        self,
        doc: PreClassifiedDocument,
        raw_bytes: bytes | None = None,
        mime_type: str = "application/json",
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> DocumentSubmissionEvaluationResponse:
        return self.documents.evaluate_and_record(
            doc=doc,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            agency_id=agency_id,
            owner_sub=owner_sub,
        )

    def build_document_checklist(
        self,
        req: DocumentChecklistRequest,
    ) -> RequiredDocumentChecklist:
        return _build_doc_checklist(
            repo=self._repo,
            members=req.members,
            case=req.case,
        )

    def map_documents_to_case(
        self,
        req: DocumentMapToCaseRequest,
    ) -> MappedCaseEvaluationResponse:
        return _map_docs_to_case(
            repo=self._repo,
            members=req.members,
            case=req.case,
            documents=req.documents,
        )

    def review_document_submission(
        self,
        req: DocumentReviewDecisionRequest,
    ) -> dict[str, Any]:
        if req.principal_sub:
            for sub in self.documents.submissions:
                if sub.submission_id == req.record_id:
                    self.rbac.record_case_participation(sub.agency_id, sub.case_id, req.principal_sub)
        return self.documents.apply_worker_review(
            record_id=req.record_id,
            action=req.action,
            reviewer_role=req.reviewer_role,
            principal_sub=req.principal_sub,
            override_rationale_code=req.override_rationale_code,
            is_vita_quality_review=req.is_vita_quality_review,
        )

    def issue_tax_consent(self, req: IRC7216ConsentRequest) -> IRC7216ConsentReceipt:
        receipt = issue_irc_7216_consent(
            req,
            key_manager=self.oracle_keys,
        )
        audit_sha = self._repo.record_audit_event(
            workflow_role="vita_preparer",
            jurisdiction=req.jurisdiction_code.strip().lower(),
            as_of_date=req.signed_date,
            as_of_recorded=datetime.now(UTC),
            input_payload={
                "action": req.action,
                "tax_year": req.tax_year,
                "consent_to_use": req.consent_to_use,
                "consent_to_disclose": req.consent_to_disclose,
                "duration_days": req.duration_days,
                "standalone_after_8879_confirmed": req.standalone_after_8879_confirmed,
            },
            decision_output={"status": receipt.status},
            citations_used=["26 U.S.C. sec. 7216", "26 CFR sec. 301.7216-3", "Rev. Proc. 2013-14"],
        )
        return receipt.model_copy(update={"audit_event_sha256": audit_sha})

    def verify_tax_consent(self, token: str, as_of_date: date) -> IRC7216ConsentVerification:
        return verify_irc_7216_consent_token(
            token,
            as_of_date=as_of_date,
            key_manager=self.oracle_keys,
        )

    def document_telemetry(
        self,
        *,
        agency_id: str | None = None,
    ) -> SufficiencyTelemetryReport:
        return self.documents.compute_telemetry(agency_id=agency_id)

    def chat_status(self) -> ChatProviderStatus:
        return self._chat.provider_status()

    def suggest_rules(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
    ) -> list[RuleSuggestionItem]:
        return self._chat.suggest_rules(query=query, jurisdiction=jurisdiction, as_of=as_of)

    def list_terms(self, jurisdiction: str, as_of: date) -> list[TermHelpItem]:
        return self._chat.list_terms(jurisdiction=jurisdiction, as_of=as_of)

    def run_grounded_chat(self, req: ChatRequest) -> ChatTurnResponse:
        # A chat turn holds a lot of memory while it works (its solver too), so two run at a
        # time and the rest wait, instead of pushing the process past its memory limit.
        with _CHAT_TURNS_AT_ONCE:
            return self._chat.run_turn(req)

    def check_chat_provider(self, req: ChatRequest) -> None:
        """Raises before any answer starts when the named provider is unusable or unconsented."""
        self._chat.resolve_selected_llm(req)

    def stream_grounded_chat(self, req: ChatRequest) -> Iterator[str]:
        return self._chat.stream_turn_sse(req)

    def build_rule_map(self, req: RuleMapRequest) -> RuleMapResponse:
        return self._chat.build_rule_map(req)

    def provenance_summary(self, as_of: date) -> ProvenanceSummaryResponse:
        jurisdictions = self._repo.list_jurisdictions()
        active_chapter_count, programs, active_params = self._repo.active_provenance_snapshot(
            as_of=as_of
        )

        total_params = len(active_params)
        verified_params = sum(1 for p in active_params if verify_parameter_against_quote(p)[0])

        status = self.chat_status()
        return ProvenanceSummaryResponse(
            as_of_date=as_of,
            jurisdiction_count=len(jurisdictions),
            active_chapter_count=active_chapter_count,
            active_parameter_count=total_params,
            quote_verified_parameter_count=verified_params,
            all_quotes_verified=(total_params == verified_params),
            default_claude_model=status.default_claude_model,
            programs_covered=[p for p in programs if p not in REFERENCE_TOPICS],
            reference_topics_covered=[p for p in programs if p in REFERENCE_TOPICS],
        )

    def search_living_manual(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
        audience: AudienceLens = "caseworker",
        program: str | None = None,
        as_of_recorded: datetime | None = None,
    ) -> ManualSearchResponse:
        hits = self._repo.search_manual(
            query=query,
            as_of=as_of,
            jurisdiction=jurisdiction,
            program=program,
            as_of_recorded=as_of_recorded,
        )
        if not hits:
            return ManualSearchResponse(
                status="NO_VERIFIED_AUTHORITY",
                audience=audience,
                jurisdiction=jurisdiction,
                as_of_date=as_of,
                message=(
                    "No verified statutory or policy manual section matched your query for "
                    f"'{jurisdiction}' on {as_of}. Escalate to a Policy Supervisor "
                    "rather than guessing."
                ),
            )

        formatted: list[dict[str, Any]] = [
            {
                "chapter_id": ch.chapter_id,
                "slug": ch.slug,
                "program": ch.program,
                "jurisdiction_code": ch.jurisdiction_code,
                "citation": ch.citation,
                "title": ch.title,
                "effective_from": ch.effective_from.isoformat(),
                "effective_to": ch.effective_to.isoformat() if ch.effective_to else None,
                "guidance": ch.public_summary if audience == "public" else ch.practitioner_guide,
                "public_summary": ch.public_summary,
                "practitioner_guide": ch.practitioner_guide if audience != "public" else None,
                "verbatim_authority": ch.verbatim_authority,
                "source_url": ch.source_url,
            }
            for ch in hits
        ]

        return ManualSearchResponse(
            status="VERIFIED",
            audience=audience,
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            chapters=formatted,
        )

    def evaluate_household(
        self,
        req: EvaluationRequest,
        *,
        record_audit: bool = True,
    ) -> HumanCenteredEvaluationResponse:
        explicit_recorded = req.case.as_of_recorded
        raw_eval, response = self._evaluate_household_view(req, explicit_recorded)
        if not record_audit or not audit_logging_enabled_from_env():
            return response
        audit_recorded_ts = explicit_recorded or datetime.now(UTC)
        all_citations = sorted({cite for det in raw_eval.results for cite in det.citations})
        audit_id = self._repo.record_audit_event(
            workflow_role=req.audience,
            jurisdiction=req.case.jurisdiction,
            as_of_date=req.case.as_of_date,
            as_of_recorded=audit_recorded_ts,
            input_payload=cast(
                dict[str, Any],
                jsonable_encoder(req, exclude={"case": {"published_rule_facts"}}),
            ),
            decision_output=cast(dict[str, Any], jsonable_encoder(response)),
            citations_used=all_citations,
        )
        response.audit_event_id = audit_id
        return response

    def parameter_snapshot_scope(
        self, recorded_ts: datetime | None = None
    ) -> AbstractContextManager[None]:
        cache_fn = getattr(self._repo, "parameter_snapshot_cache", None)
        if callable(cache_fn):
            return cast(AbstractContextManager[None], cache_fn(recorded_ts=recorded_ts))
        return nullcontext()

    def _evaluate_household_view(
        self, req: EvaluationRequest, recorded_ts: datetime | None,
    ) -> tuple[MultiProgramEvaluation, HumanCenteredEvaluationResponse]:
        # Pin one recorded time (or live snapshot) for the whole evaluation, so the result,
        # cited chapters, Z3 snapshot and proofs all read the same version of the rules.
        with self.parameter_snapshot_scope(recorded_ts=recorded_ts):
            case = (
                req.case.model_copy(update={"as_of_recorded": recorded_ts})
                if recorded_ts is not None
                else req.case
            )
            raw_eval = self._evaluator.evaluate_all(req.members, case)
            active_chapters = self._repo.list_chapters(
                as_of=req.case.as_of_date,
                jurisdiction=req.case.jurisdiction,
                as_of_recorded=recorded_ts,
            )
            chapters_by_program: dict[str, list[PolicyChapterRecord]] = {}
            for ch in active_chapters:
                chapters_by_program.setdefault(ch.program, []).append(ch)

            response = self._compose_view(req.audience, raw_eval, chapters_by_program)
            response.application_qc = run_application_qc_checks(raw_eval, chapters_by_program)
            z3_snap = self.z3_sessions.evaluate_snapshot(
                session_id="eval_oneshot",
                turn_count=1,
                agency_id=case.agency_id if hasattr(case, "agency_id") else "aps-policy-core",
                members=req.members,
                case=case,
            )
            response.remaining_unknown_fields = z3_snap.remaining_unknowns
            response.pruned_irrelevant_count = z3_snap.pruned_irrelevant_count
            response.snap_z3_proof = prove_snap_denial_unsat_core(self._repo, req.members, case)
            response.snap_cliff_proof = solve_snap_gross_income_cliff(
                self._repo, req.members, case
            )
            return raw_eval, response

    def evaluate_household_ephemeral(
        self,
        req: EvaluationRequest,
    ) -> HumanCenteredEvaluationResponse:
        """Runs the same evaluation without writing household data to the audit ledger."""
        return self.evaluate_household(req, record_audit=False)

    def create_z3_session(
        self,
        req: Z3SessionCreateRequest,
        principal: OIDCPrincipal | None = None,
    ) -> Z3IntakeSessionState:
        eff_agency = principal.agency_id if principal is not None else req.agency_id
        owner_sub = principal.sub if principal is not None else "anonymous_applicant"
        return self.z3_sessions.create_session(
            agency_id=eff_agency,
            members=req.members,
            case=req.case,
            session_id=req.session_id,
            owner_sub=owner_sub,
        )

    def apply_z3_session_turn(
        self,
        req: Z3SessionTurnRequest,
        principal: OIDCPrincipal | None = None,
    ) -> Z3SessionTurnResult:
        eff_agency = principal.agency_id if principal is not None else req.agency_id
        owner_sub = principal.sub if principal is not None else "anonymous_applicant"
        return self.z3_sessions.apply_turn_facts(
            session_id=req.session_id,
            assertions=req.assertions,
            programs=req.programs,
            agency_id=eff_agency,
            owner_sub=owner_sub,
        )

    def solve_z3_ambiguity_branches(self, req: Z3AmbiguityRequest) -> AmbiguityBranchComparison:
        return solve_ambiguity_branches(
            self._evaluator,
            req.members,
            req.case,
            req.branches,
        )

    def optimize_z3_household_elections(
        self, req: Z3OptimizeRequest
    ) -> CrossProgramOptimizationResult:
        return optimize_cross_program_elections(
            self._evaluator,
            req.members,
            req.case,
            req.options,
        )

    def evaluate_ex_parte_renewal(self, req: ExParteRenewalRequest) -> ExParteRenewalReport:
        return evaluate_ex_parte_renewal(
            self._repo,
            req.members,
            req.case,
            electronic_monthly_income_cents=req.electronic_monthly_income_cents,
            avs_electronic_account_balance_cents=req.avs_electronic_account_balance_cents,
            reasonable_compatibility_bps=req.reasonable_compatibility_bps,
            avs_proximity_buffer_cents=req.avs_proximity_buffer_cents,
            snap_certified_active=req.snap_certified_active,
            tanf_certified_active=req.tanf_certified_active,
            language=req.language,
        )

    def publish_revision(
        self,
        draft: ChapterRevisionDraft,
        candidate_params: dict[str, int] | None = None,
    ) -> PolicyChapterRecord:
        if candidate_params:
            check = verify_chapter_parameter_consistency(candidate_params)
            if not check.is_consistent:
                raise ValueError("; ".join(check.violations))
        return self._repo.publish_chapter_revision(draft)

    def convert_pay(
        self,
        raw_pay_cents: int,
        frequency: PayFrequency,
        jurisdiction: str = "us",
        as_of_date: date | None = None,
        conversion_mode: PayConversionMode = "strict_jurisdiction",
    ) -> PayConversionTrace:
        as_of_date = as_of_date or today_in(jurisdiction)
        return convert_pay_to_monthly_cents(
            raw_pay_cents=raw_pay_cents,
            frequency=frequency,
            repo=self._repo,
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            conversion_mode=conversion_mode,
        )

    def prorate_initial_snap(self, req: ProrateInitialRequest) -> InitialProrationTrace:
        return prorate_initial_snap_allotment(
            repo=self._repo,
            jurisdiction=req.jurisdiction,
            as_of_date=req.as_of_date,
            full_monthly_allotment_cents=req.full_monthly_allotment_cents,
            application_day_of_month=req.application_day_of_month,
            method=req.method,
        )

    def audit_pre_issuance(self, req: QCPreIssuanceRequest) -> PreIssuanceQCReport:
        with self.parameter_snapshot_scope(recorded_ts=req.case.as_of_recorded):
            ev = self._evaluator.evaluate_all(req.members, req.case)
            return run_pre_issuance_qc_check(
                repo=self._repo,
                evaluation=ev,
                external_wage_match_cents=req.external_wage_match_cents,
                internet_fee_included_in_shelter_cents=req.internet_fee_included_in_shelter_cents,
            )

    def analyze_joint_cliffs(self, req: JointCliffRequest) -> JointCliffSchedule:
        return compute_joint_cliff_schedule(
            repo=self._repo,
            members=req.members,
            case=req.case,
            max_monthly_wages_cents=req.max_monthly_wages_cents,
            coarse_step_cents=req.coarse_step_cents,
        )

    def generate_notice(self, req: NoticeGenerationRequest) -> StatutoryNotice:
        return generate_statutory_notice(
            repo=self._repo,
            program=req.program,
            members=req.members,
            case=req.case,
            enforce_lint_gate=req.enforce_lint_gate,
            language=req.language,
        )

    def audit_windows(self, as_of_date: date, warn_within_days: int = 60) -> ParameterWindowAuditReport:
        return audit_sql_parameter_windows(
            repo=self._repo,
            as_of_date=as_of_date,
            warn_within_days=warn_within_days,
        )

    def check_sources(
        self,
        as_of_date: date,
        warn_within_days: int = 60,
        allow_offline_fallback: bool = True,
        live: bool = True,
    ) -> RegulatoryStalenessReport:
        return check_regulatory_sources(
            repo=self._repo,
            as_of_date=as_of_date,
            warn_within_days=warn_within_days,
            allow_offline_fallback=allow_offline_fallback,
            live=live,
        )

    def record_qc_fns380_review(
        self,
        req: QCFNS380ReviewCreateRequest,
        principal: OIDCPrincipal | None = None,
    ) -> FNS380CaseReviewRecord:
        eff_reviewer = principal.sub if principal else req.qc_reviewer_sub
        eff_agency = principal.agency_id if principal else req.agency_id
        if principal is not None:
            self.rbac.enforce_qc_review_sod(
                principal,
                agency_id=eff_agency,
                original_caseworker_sub=req.original_caseworker_sub,
            )
        rec = build_qc_case_review_from_evaluations(
            repo=self._repo,
            review_id=req.review_id,
            review_number=req.review_number,
            sample_month=req.sample_month,
            case_id=req.case_id,
            agency_members=req.agency_members,
            agency_case=req.agency_case,
            qc_verified_members=req.qc_verified_members,
            qc_verified_case=req.qc_verified_case,
            original_caseworker_sub=req.original_caseworker_sub,
            qc_reviewer_sub=eff_reviewer,
            agency_id=eff_agency,
            hoh_name=req.hoh_name,
            contact_email=req.contact_email,
            section_e_case_narrative=req.section_e_case_narrative,
            section_f_worksheet_narrative=req.section_f_worksheet_narrative,
            completed_date=req.completed_date,
        )
        self._repo.upsert_qc_review(
            review_id=rec.review_id,
            agency_id=rec.agency_id,
            jurisdiction_code=rec.jurisdiction_code,
            record_payload=cast(dict[str, Any], jsonable_encoder(rec)),
        )
        return rec

    @property
    def qc_reviews(self) -> list[FNS380CaseReviewRecord]:
        return [
            FNS380CaseReviewRecord.model_validate(row)
            for row in self._repo.list_qc_reviews()
        ]

    def prove_denial(self, req: DenialProofRequest) -> Z3DenialProof:
        return prove_program_denial(
            repo=self._repo,
            program=req.program,
            members=req.members,
            case=req.case,
        )

    def verify_audit_chain(self) -> AuditChainVerificationReport:
        return self._repo.verify_audit_chain()

    def compare_phl_property_relief(
        self,
        req: PhlReliefCompareRequest,
    ) -> PropertyReliefComparison:
        return compare_phl_homestead_vs_loop_10yr(
            repo=self._repo,
            case=req.case,
            prior_assessed_value_cents=req.prior_assessed_value_cents,
            members=req.members,
        )

    def _compose_view(
        self,
        audience: AudienceLens,
        ev: MultiProgramEvaluation,
        chapters_by_program: dict[str, list[PolicyChapterRecord]],
    ) -> HumanCenteredEvaluationResponse:
        monthly_recurring = sum(
            d.monthly_amount_cents
            for d in ev.results
            if d.status == "ELIGIBLE" and d.program not in _TAX_CREDIT_PROGRAMS
        )
        annual_tax_credits = sum(
            d.annual_amount_cents
            for d in ev.results
            if d.status == "ELIGIBLE" and d.program in _TAX_CREDIT_PROGRAMS
        )

        core_missing: list[str] = []
        consent_needed = False
        for d in ev.results:
            if d.program in ("SNAP", "Medicaid", "CHIP", "EITC") and d.status == "MISSING_FACTS":
                core_missing.extend(d.missing_fields)
            if d.program == "VITA" and d.status == "CONSENT_REQUIRED":
                consent_needed = True

        dedup_missing = sorted(set(core_missing))
        next_action: str | None = None
        if dedup_missing:
            if audience == "public":
                next_action = (
                    "Please confirm these remaining household details so we can finish your exact "
                    f"estimate (we never assume blank answers are $0): {', '.join(dedup_missing)}."
                )
            else:
                next_action = (
                    "Verification hold (None != $0): confirm and document "
                    f"{', '.join(dedup_missing)} before authorizing benefits."
                )
        elif consent_needed:
            next_action = (
                "Obtain signed 26 U.S.C. sec. 7216 taxpayer consent before transferring VITA tax "
                "return facts into public benefit applications."
            )

        headline = (
            f"Estimated recurring monthly support: {format_cents_usd(monthly_recurring)}/mo "
            f"plus {format_cents_usd(annual_tax_credits)}/yr in tax credits and forgiveness."
        )

        cards: list[ProgramViewCard] = []
        for det in ev.results:
            prog_chapters = chapters_by_program.get(det.program, [])
            drawers = [
                AuthorityDrawer(
                    citation=ch.citation,
                    title=ch.title,
                    effective_from=ch.effective_from,
                    effective_to=ch.effective_to,
                    verbatim_authority=ch.verbatim_authority,
                    source_url=ch.source_url,
                )
                for ch in prog_chapters
            ]
            explanation = det.reason
            if audience == "public":
                # State-option chapters summarize themselves as a drafting note
                # ("Specifies whether ..."), which tells a resident nothing.
                summary = next(
                    (
                        ch.public_summary
                        for ch in prog_chapters
                        if not ch.public_summary.startswith("Specifies whether")
                    ),
                    "",
                )
                explanation = f"{det.reason} {summary}".strip()
            year_notes = figure_year_notes(
                [
                    row
                    for ch in prog_chapters
                    for row in self._repo.list_chapter_parameters(
                        chapter_id=ch.chapter_id, as_of=ev.as_of_date
                    )
                ],
                ev.as_of_date,
            )
            if year_notes:
                explanation = f"{explanation} {' '.join(year_notes)}"

            practitioner_note = (
                prog_chapters[0].practitioner_guide
                if (audience != "public" and prog_chapters)
                else None
            )

            badge = det.status.replace("_", " ")
            if (
                det.status == "ELIGIBLE"
                and det.monthly_amount_cents > 0
                and det.program not in _TAX_CREDIT_PROGRAMS
            ):
                badge = f"{format_cents_usd(det.monthly_amount_cents)} / mo"
            elif det.status == "ELIGIBLE" and det.annual_amount_cents > 0:
                badge = f"{format_cents_usd(det.annual_amount_cents)} / yr"

            cards.append(
                ProgramViewCard(
                    program=det.program,
                    status=det.status,
                    badge_text=badge,
                    monthly_display=format_cents_usd(det.monthly_amount_cents),
                    annual_display=format_cents_usd(det.annual_amount_cents),
                    explanation=explanation,
                    practitioner_checklist=practitioner_note,
                    worksheet=det.worksheet if audience != "public" else [],
                    authority_drawers=drawers,
                    figure_year_notes=year_notes,
                )
            )

        u = ev.units
        units_explainer = HouseholdUnitExplainer(
            snap_unit_summary=(
                f"{len(u.snap_member_ids)} member(s) ({', '.join(u.snap_member_ids)}) counted "
                "together under 7 CFR sec. 273.1 purchase-and-prepare and mandatory family rules."
            ),
            irs_tax_unit_summary=(
                f"Filing status '{u.irs_filing_status}' with filer(s) "
                f"{', '.join(u.irs_filer_ids)} and {len(u.irs_qualifying_child_ids)} "
                "qualifying child(ren) under 26 U.S.C. sec. 152."
            ),
            medicaid_magi_unit_summary=(
                f"{len(u.magi_member_ids)} member(s) ({', '.join(u.magi_member_ids)}) in the "
                "Medicaid and CHIP MAGI household under 42 CFR sec. 435.603."
            ),
        )

        narrative: str | None = None
        if audience != "public":
            lines = [
                (
                    f"CASE DETERMINATION SUMMARY ({ev.jurisdiction.upper()} | "
                    f"AS OF {ev.as_of_date.isoformat()})"
                ),
                f"JURISDICTION CHAIN: {' -> '.join(ev.jurisdiction_chain)}",
            ]
            for d in ev.results:
                cite_str = ", ".join(d.citations) if d.citations else "Pending"
                lines.append(
                    f"- {d.program}: {d.status} "
                    f"| Monthly={format_cents_usd(d.monthly_amount_cents)} "
                    f"| Annual={format_cents_usd(d.annual_amount_cents)} [{cite_str}]"
                )
            narrative = "\n".join(lines)

        return HumanCenteredEvaluationResponse(
            audience=audience,
            jurisdiction=ev.jurisdiction,
            jurisdiction_chain=ev.jurisdiction_chain,
            as_of_date=ev.as_of_date,
            headline_summary=headline,
            combined_monthly_support_cents=monthly_recurring,
            combined_annual_tax_credits_cents=annual_tax_credits,
            next_best_action=next_action,
            missing_fields_summary=dedup_missing,
            program_cards=cards,
            household_units=units_explainer,
            copy_ready_case_narrative=narrative,
            published_rule_evaluation=ev.published_rule_evaluation,
        )


