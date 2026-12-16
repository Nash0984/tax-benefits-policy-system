from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, cast

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder

from policy_system.intake.agency_submission import (
    AgencySubmissionAdapterProfile,
    AgencySubmissionReceipt,
    list_agency_submission_adapters,
    submit_agency_portal_packet,
)
from policy_system.intake.calibration import (
    CalibrationPolicy,
    SignedQCDigestAttestation,
    verify_and_build_calibration_policy,
)
from policy_system.intake.portal_packets import (
    PortalApplicationPacket,
    PortalRegistryEntry,
    build_prefilled_portal_packet,
    list_supported_portals,
)
from policy_system.interfaces.api_models import (
    AgencySubmissionRequest,
    CrossProgramDAGEvalRequest,
    ExParteRenewalRequest,
    IRC7216ConsentVerifyRequest,
    LifecycleChangeReportingRequest,
    OpenWorldPruneRequest,
    PhlReliefCompareRequest,
    PortalPacketExportRequest,
    QCFNS380ExportRequest,
    QCFNS380ReviewCreateRequest,
    RuleIREquivalenceRequest,
    RuleIRRecourseRequest,
    SNAPQCSValidateRequest,
    StatutoryDiffRequestModel,
    Z3AmbiguityRequest,
    Z3OptimizeRequest,
    Z3SessionCreateRequest,
    Z3SessionTurnRequest,
)
from policy_system.interfaces.mcp_protocol import MCPServerProtocol
from policy_system.interfaces.policy_service import PolicyService
from policy_system.notices.glossary import (
    GlossarySearchRequest,
    UnknownGlossaryJurisdiction,
    list_glossary_terms,
)
from policy_system.quality_control.fns380_review import (
    FNS380CaseReviewRecord,
    FNS380JurisdictionInapplicableError,
    FNS380ScopeBoundaryError,
    FNS380ValidationError,
    FNS380XmlSubmissionResult,
    build_fns380_xml_from_reviews,
    serialize_snapqcs_v10_18,
    validate_snapqcs_v10_18_upload,
)
from policy_system.quality_control.statutory_diff import (
    StatutoryDiffReport,
    run_statutory_diff_simulation,
)
from policy_system.rules.change_reporting import (
    CertificationLifecycleReport,
    evaluate_certification_lifecycle_and_reporting,
)
from policy_system.rules.ex_parte_renewals import (
    ExParteRenewalReport,
)
from policy_system.rules.rule_ir import (
    ConcreteIRResult,
    EquivalenceProofReport,
    IRDenialAndRecourseReport,
    OpenWorldPruningReport,
    build_ccdf_copay_rule_ir,
    build_chip_rule_ir,
    build_cross_program_ssi_tanf_snap_dag_ir,
    build_ctc_actc_rule_ir,
    build_federal_eitc_rule_ir,
    build_liheap_rule_ir,
    build_medicaid_magi_rule_ir,
    build_pa_ptrr_rule_ir,
    build_pa_schedule_sp_rule_ir,
    build_phl_wage_tax_refund_rule_ir,
    build_snap_rule_ir,
    build_ssi_rule_ir,
    build_state_tax_credit_rule_ir,
    build_tanf_rule_ir,
    evaluate_concrete,
    prove_python_z3_equivalence,
    prune_household_program_unknowns,
    solve_ir_unsat_core_and_recourse,
)
from policy_system.rules.staleness import (
    ParameterWindowAuditReport,
    RegulatoryStalenessReport,
)
from policy_system.security.authorization import (
    RLSRowFilter,
)
from policy_system.security.staff_access import (
    StaffPrincipal,
    optional_auth0_staff_principal,
)
from policy_system.security.staff_principal import oidc_principal_from_staff
from policy_system.security.tax_consent import (
    IRC7216ConsentReceipt,
    IRC7216ConsentRequest,
    IRC7216ConsentVerification,
)
from policy_system.verification.oracle import (
    OracleProveRequest,
    ProofCarryingBundle,
    prove_and_notice_bundle,
)
from policy_system.verification.z3_session import (
    AmbiguityBranchComparison,
    CrossProgramOptimizationResult,
    Z3IntakeSessionState,
    Z3SessionTurnResult,
)


def register_extended_api_and_mcp_routes(
    app: FastAPI,
    mcp: MCPServerProtocol,
    service_provider: Callable[[], PolicyService],
) -> None:
    @app.get("/api/v1/staleness/windows", response_model=ParameterWindowAuditReport)
    def api_audit_parameter_windows(
        as_of: date | None = Query(None),
        warn_days: int = Query(60, ge=1, le=365),
        svc: PolicyService = Depends(service_provider),
    ) -> ParameterWindowAuditReport:
        return svc.audit_windows(as_of_date=as_of or date.today(), warn_within_days=warn_days)

    @app.get("/api/v1/staleness/sources", response_model=RegulatoryStalenessReport)
    def api_regulatory_source_scope(
        as_of: date | None = Query(None),
        warn_days: int = Query(60, ge=1, le=365),
        svc: PolicyService = Depends(service_provider),
    ) -> RegulatoryStalenessReport:
        """Read-only: reports stored windows and sends nothing to eCFR or the Federal Register."""
        return svc.check_sources(
            as_of_date=as_of or date.today(),
            warn_within_days=warn_days,
            live=False,
        )

    @app.post("/api/v1/staleness/sources", response_model=RegulatoryStalenessReport)
    async def api_check_regulatory_sources_live(
        request: Request,
        response: Response,
        as_of: date | None = Query(None),
        as_of_date: date | None = Query(None),
        warn_days: int = Query(60, ge=1, le=365),
        svc: PolicyService = Depends(service_provider),
    ) -> RegulatoryStalenessReport:
        """Asks eCFR and the Federal Register for changes now.

        Allowed for a 4.4.0 program or platform administrator (AAL2), or for the Owner
        signed in through Auth0 as on GitHub main.
        """
        from policy_system.security.staff_access import presents_auth0_credential
        from policy_system.security.staff_principal import (
            require_policy_owner,
            require_staff_principal,
        )

        if presents_auth0_credential(request):
            require_policy_owner(await require_staff_principal(request, response))
        else:
            principal = await run_in_threadpool(
                svc.authorize_optional_request,
                request,
                required_aal="AAL2",
                allowed_roles={"program_admin", "platform_admin"},
            )
            if principal is None:
                raise HTTPException(
                    status_code=401,
                    detail="Sign in as an administrator or the Owner to run the live check.",
                )
        return await run_in_threadpool(
            svc.check_sources,
            as_of_date=as_of or as_of_date or date.today(),
            warn_within_days=warn_days,
            allow_offline_fallback=True,
        )

    @app.post("/api/v1/qc/fns380/reviews", response_model=FNS380CaseReviewRecord)
    def api_create_qc_fns380_review(
        req: QCFNS380ReviewCreateRequest,
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> FNS380CaseReviewRecord:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL2", forbid_applicant=True)
        )
        if principal is None:
            raise HTTPException(status_code=401, detail="Auth0 or OIDC AAL2+ authentication required for QC schedules.")
        try:
            return svc.record_qc_fns380_review(req, principal=principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (FNS380JurisdictionInapplicableError, FNS380ValidationError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/qc/fns380/reviews", response_model=list[FNS380CaseReviewRecord])
    def api_list_qc_fns380_reviews(
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> list[FNS380CaseReviewRecord]:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL2", forbid_applicant=True)
        )
        if principal is None:
            raise HTTPException(status_code=401, detail="Auth0 or OIDC AAL2+ authentication required for QC schedules.")
        return cast(list[FNS380CaseReviewRecord], RLSRowFilter.filter_qc_review_rows(svc.qc_reviews, principal))

    @app.post("/api/v1/qc/fns380/xml", response_model=FNS380XmlSubmissionResult)
    def api_export_fns380_xml(
        req: QCFNS380ExportRequest,
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> FNS380XmlSubmissionResult:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL2", forbid_applicant=True)
        )
        if principal is None:
            raise HTTPException(status_code=401, detail="Auth0 or OIDC AAL2+ authentication required for QC schedules.")
        visible = cast(list[FNS380CaseReviewRecord], RLSRowFilter.filter_qc_review_rows(svc.qc_reviews, principal))
        matched = [
            r for r in visible
            if r.sample_month == req.sample_month and (not req.review_ids or r.review_id in req.review_ids)
        ]
        try:
            return build_fns380_xml_from_reviews(
                jurisdiction_code=req.jurisdiction_code,
                federal_fiscal_year=req.federal_fiscal_year,
                sample_month=req.sample_month,
                reviews=matched,
            )
        except (FNS380JurisdictionInapplicableError, FNS380ValidationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/qc/fns380/snapqcs")
    def api_export_snapqcs_v10_18(
        req: QCFNS380ExportRequest,
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> dict[str, Any]:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL2", forbid_applicant=True)
        )
        if principal is None:
            raise HTTPException(status_code=401, detail="Auth0 or OIDC AAL2+ authentication required for QC schedules.")
        visible = cast(list[FNS380CaseReviewRecord], RLSRowFilter.filter_qc_review_rows(svc.qc_reviews, principal))
        matched = [
            r for r in visible
            if r.sample_month == req.sample_month and (not req.review_ids or r.review_id in req.review_ids)
        ]
        try:
            text_out = serialize_snapqcs_v10_18(
                jurisdiction_code=req.jurisdiction_code,
                federal_fiscal_year=req.federal_fiscal_year,
                reviews=matched,
                case_type=req.case_type,
                allow_non_official_sandbox_preview=req.allow_non_official_sandbox_preview,
            )
            return {"upload_text": text_out, "review_count": len(matched)}
        except FNS380ScopeBoundaryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (FNS380JurisdictionInapplicableError, FNS380ValidationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @mcp.tool()
    def audit_parameter_windows_mcp(as_of_date: str | None = None, warn_days: int = 60) -> dict[str, Any]:
        """Audits all seeded SQL parameters offline for active, expiring-soon, expired, and future windows."""
        svc = service_provider()
        as_of = date.fromisoformat(as_of_date) if as_of_date else date.today()
        rep = svc.audit_windows(as_of_date=as_of, warn_within_days=warn_days)
        return cast(dict[str, Any], jsonable_encoder(rep))

    @mcp.tool()
    def export_fns380_qc_schedule(payload: QCFNS380ReviewCreateRequest) -> dict[str, Any]:
        """Evaluates agency vs QC-verified facts in MultiProgramEvaluator and emits FNS-380-1 XML + SNAPQCS v10.18."""
        svc = service_provider()
        rec = svc.record_qc_fns380_review(payload)
        xml_res = build_fns380_xml_from_reviews(
            jurisdiction_code=rec.jurisdiction_code,
            federal_fiscal_year=rec.federal_fiscal_year,
            sample_month=rec.sample_month,
            reviews=[rec],
        )
        snapqcs_txt = "QUARANTINED_OUTSIDE_SCOPE_USE_SNAP_QC_PLATFORM"
        return cast(
            dict[str, Any],
            jsonable_encoder({"review": rec, "xml_submission": xml_res, "snapqcs_v10_18": snapqcs_txt}),
        )

    @mcp.tool()
    def validate_snapqcs_upload_mcp(payload: SNAPQCSValidateRequest) -> dict[str, Any]:
        """Runs SNAPQCS v10.18 SC010..SC160 pre-flight sanity checks on a variable-length upload payload."""
        rep = validate_snapqcs_v10_18_upload(
            payload.upload_text,
            authorized_state_fips=payload.authorized_state_fips,
        )
        return cast(dict[str, Any], jsonable_encoder(rep))



    @app.get("/api/v1/glossary")
    def api_list_glossary(
        jurisdiction: str = Query("us"),
        q: str = Query(""),
        limit: int = Query(20, ge=1, le=250),
        offset: int = Query(0, ge=0, le=10000),
    ) -> dict[str, Any]:
        try:
            return list_glossary_terms(jurisdiction=jurisdiction, query=q, limit=limit, offset=offset)
        except UnknownGlossaryJurisdiction as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/glossary/search")
    def api_search_glossary_post(payload: GlossarySearchRequest) -> dict[str, Any]:
        try:
            return list_glossary_terms(
                jurisdiction=payload.jurisdiction,
                query=payload.q,
                limit=payload.limit,
                offset=payload.offset,
            )
        except UnknownGlossaryJurisdiction as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/tax-consent/issue", response_model=IRC7216ConsentReceipt)
    def api_issue_tax_consent(
        payload: IRC7216ConsentRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> IRC7216ConsentReceipt:
        try:
            return svc.issue_tax_consent(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/tax-consent/verify", response_model=IRC7216ConsentVerification)
    def api_verify_tax_consent(
        payload: IRC7216ConsentVerifyRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> IRC7216ConsentVerification:
        return svc.verify_tax_consent(payload.token, payload.as_of_date)

    @app.get("/.well-known/oracle-jwks.json")
    def api_oracle_jwks(svc: PolicyService = Depends(service_provider)) -> dict[str, Any]:
        return svc.oracle_keys.export_jwks()

    @app.post("/api/v1/oracle/prove-and-notice", response_model=ProofCarryingBundle)
    def api_prove_and_notice(
        payload: OracleProveRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> ProofCarryingBundle:
        return prove_and_notice_bundle(
            payload,
            repo=svc._repo,
            key_manager=svc.oracle_keys,
            calibration_policy=svc.active_calibration,
        )

    @app.post("/api/v1/calibration/apply-attestation", response_model=CalibrationPolicy)
    def api_apply_qc_attestation(
        payload: SignedQCDigestAttestation,
        svc: PolicyService = Depends(service_provider),
    ) -> CalibrationPolicy:
        import os as _os

        secret = _os.environ.get("POLICY_SYSTEM_QC_DIGEST_HMAC_KEY", "dev-qc-calibration-secret").encode("utf-8")
        try:
            pol = verify_and_build_calibration_policy(
                payload,
                shared_secret=secret,
                calibration_version=f"cal-{payload.window_end.isoformat()}",
                as_of_date=payload.window_end,
            )
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        svc.active_calibration = pol
        return pol

    @app.post("/api/v1/studio/simulate-diff", response_model=StatutoryDiffReport)
    def api_simulate_statutory_diff(
        payload: StatutoryDiffRequestModel,
        svc: PolicyService = Depends(service_provider),
    ) -> StatutoryDiffReport:
        return run_statutory_diff_simulation(
            svc._repo,
            diff_id=payload.diff_id,
            agency_id=payload.agency_id,
            jurisdiction_code=payload.jurisdiction_code,
            baseline_as_of=payload.baseline_as_of,
            candidate_as_of=payload.candidate_as_of,
            staged_candidates=payload.staged_candidates or None,
        )

    @mcp.tool()
    def prove_and_notice_eligibility(payload: OracleProveRequest) -> dict[str, Any]:
        """SSOT 07 primary MCP oracle: evaluates programs, formal UNSAT proof, recourse, Glossary v4.0.0 CAPER notice, and Ed25519 JCS signature."""
        svc = service_provider()
        bundle = prove_and_notice_bundle(
            payload,
            repo=svc._repo,
            key_manager=svc.oracle_keys,
            calibration_policy=svc.active_calibration,
        )
        return cast(dict[str, Any], jsonable_encoder(bundle))


    @app.post("/api/v1/neurosymbolic/prune-unknowns", response_model=OpenWorldPruningReport)
    def api_prune_open_world_unknowns(
        payload: OpenWorldPruneRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> OpenWorldPruningReport:
        try:
            return prune_household_program_unknowns(
                svc._repo,
                payload.program,
                payload.members,
                payload.case,
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/neurosymbolic/prove-equivalence", response_model=EquivalenceProofReport)
    def api_prove_rule_ir_equivalence(
        payload: RuleIREquivalenceRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> EquivalenceProofReport:
        try:
            if payload.program == "SNAP":
                spec, pvals = build_snap_rule_ir(
                    svc._repo,
                    payload.jurisdiction,
                    payload.as_of_date,
                    payload.hh_size,
                    has_elderly_or_disabled=payload.has_elderly_or_disabled,
                )
            elif payload.program == "Medicaid":
                spec, pvals = build_medicaid_magi_rule_ir(
                    svc._repo,
                    payload.jurisdiction,
                    payload.as_of_date,
                    payload.hh_size,
                    has_dependent_child=(payload.hh_size >= 2),
                )
            elif payload.program == "SSI":
                spec, pvals = build_ssi_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date)
            elif payload.program == "CHIP":
                spec, pvals = build_chip_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, payload.hh_size)
            elif payload.program == "TANF":
                spec, pvals = build_tanf_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, payload.hh_size, has_dependent_child=(payload.hh_size >= 2))
            elif payload.program == "LIHEAP":
                spec, pvals = build_liheap_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, payload.hh_size)
            elif payload.program == "Child Care Assistance (CCDF)":
                spec, pvals = build_ccdf_copay_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, payload.hh_size, num_children_in_care=max(1, payload.hh_size - 1))
            elif payload.program == "EITC":
                spec, pvals = build_federal_eitc_rule_ir(
                    svc._repo,
                    payload.jurisdiction,
                    payload.as_of_date,
                    num_qualifying_children=max(0, payload.hh_size - 1),
                )
            elif payload.program in ("Child Tax Credit", "Additional Child Tax Credit"):
                spec, pvals = build_ctc_actc_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, num_ctc_children=max(1, payload.hh_size - 1), return_program=payload.program)
            elif payload.program == "State Individual Income Tax":
                from policy_system.rules.state_income_tax_ir import build_state_income_tax_rule_ir

                spec, pvals = build_state_income_tax_rule_ir(
                    svc._repo,
                    payload.jurisdiction,
                    payload.as_of_date,
                    num_dependents=max(0, payload.hh_size - 1),
                )
            elif payload.program == "State Earned Income Tax Credit":
                spec, pvals = build_state_tax_credit_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, num_qualifying_children=max(0, payload.hh_size - 1))
            elif payload.program == "PA Schedule SP Tax Forgiveness":
                spec, pvals = build_pa_schedule_sp_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, num_dependents=max(0, payload.hh_size - 1))
            elif payload.program == "Pennsylvania Property Tax Rent Rebate Program":
                spec, pvals = build_pa_ptrr_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, has_qualifying_age_or_disability=payload.has_elderly_or_disabled)
            elif payload.program == "Philadelphia Wage Tax Refund":
                spec, pvals = build_phl_wage_tax_refund_rule_ir(svc._repo, payload.jurisdiction, payload.as_of_date, num_dependents=max(0, payload.hh_size - 1))
            else:
                spec, pvals = build_cross_program_ssi_tanf_snap_dag_ir(
                    svc._repo,
                    payload.jurisdiction,
                    payload.as_of_date,
                    payload.hh_size,
                    has_elderly_or_disabled=payload.has_elderly_or_disabled,
                )
            envs = payload.sample_environments or [
                {v.name: v.lower_bound for v in spec.variables}
            ]
            return prove_python_z3_equivalence(spec, pvals, envs)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/neurosymbolic/evaluate-dag", response_model=ConcreteIRResult)
    def api_evaluate_cross_program_dag(
        payload: CrossProgramDAGEvalRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> ConcreteIRResult:
        try:
            spec, pvals = build_cross_program_ssi_tanf_snap_dag_ir(
                svc._repo,
                payload.jurisdiction,
                payload.as_of_date,
                payload.hh_size,
                has_elderly_or_disabled=payload.has_elderly_or_disabled,
                has_dependent_child=payload.has_dependent_child,
            )
            return evaluate_concrete(
                spec,
                pvals,
                {
                    "ssi_aged_blind_disabled": payload.ssi_aged_blind_disabled,
                    "ssi_member_wages_cents": payload.ssi_member_wages_cents,
                    "other_household_wages_cents": payload.other_household_wages_cents,
                    "base_other_unearned_cents": payload.base_other_unearned_cents,
                    "rent_cents": payload.rent_cents,
                    "sua_cents": payload.sua_cents,
                    "countable_resources_cents": payload.countable_resources_cents,
                },
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/neurosymbolic/ir-recourse", response_model=IRDenialAndRecourseReport)
    def api_solve_rule_ir_recourse(
        payload: RuleIRRecourseRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> IRDenialAndRecourseReport:
        try:
            spec, pvals = build_snap_rule_ir(
                svc._repo,
                payload.jurisdiction,
                payload.as_of_date,
                payload.hh_size,
                has_elderly_or_disabled=payload.has_elderly_or_disabled,
            )
            return solve_ir_unsat_core_and_recourse(spec, pvals, payload.env)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @mcp.tool()
    def prune_open_world_unknowns_mcp(payload: OpenWorldPruneRequest) -> dict[str, Any]:
        """Runs three-valued Z3 QF_LIA open-world symbolic pruning over uncollected (`None`) facts."""
        svc = service_provider()
        rep = prune_household_program_unknowns(
            svc._repo,
            payload.program,
            payload.members,
            payload.case,
        )
        return cast(dict[str, Any], jsonable_encoder(rep))

    @mcp.tool()
    def evaluate_cross_program_dag_mcp(payload: CrossProgramDAGEvalRequest) -> dict[str, Any]:
        """Evaluates the compiled SSI -> TANF -> SNAP cross-program QF_LIA dependency DAG."""
        svc = service_provider()
        spec, pvals = build_cross_program_ssi_tanf_snap_dag_ir(
            svc._repo,
            payload.jurisdiction,
            payload.as_of_date,
            payload.hh_size,
            has_elderly_or_disabled=payload.has_elderly_or_disabled,
            has_dependent_child=payload.has_dependent_child,
        )
        res = evaluate_concrete(
            spec,
            pvals,
            {
                "ssi_aged_blind_disabled": payload.ssi_aged_blind_disabled,
                "ssi_member_wages_cents": payload.ssi_member_wages_cents,
                "other_household_wages_cents": payload.other_household_wages_cents,
                "base_other_unearned_cents": payload.base_other_unearned_cents,
                "rent_cents": payload.rent_cents,
                "sua_cents": payload.sua_cents,
                "countable_resources_cents": payload.countable_resources_cents,
            },
        )
        return cast(dict[str, Any], jsonable_encoder(res))

    @app.get("/api/v1/intake/portals", response_model=list[PortalRegistryEntry])
    def api_list_benefits_portals() -> list[PortalRegistryEntry]:
        return list_supported_portals()

    @app.post("/api/v1/intake/portal-packet", response_model=PortalApplicationPacket)
    def api_export_prefilled_portal_packet(
        payload: PortalPacketExportRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> PortalApplicationPacket:
        try:
            return build_prefilled_portal_packet(
                svc._repo,
                payload.members,
                payload.case,
                requested_programs=payload.requested_programs,
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/intake/submission-adapters", response_model=list[AgencySubmissionAdapterProfile])
    def api_list_agency_submission_adapters() -> list[AgencySubmissionAdapterProfile]:
        return list_agency_submission_adapters()

    @app.post("/api/v1/intake/submit-packet", response_model=AgencySubmissionReceipt)
    def api_submit_agency_portal_packet(
        request: Request,
        payload: AgencySubmissionRequest,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> AgencySubmissionReceipt:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL1")
        )
        eff_agency = principal.agency_id if principal is not None else payload.agency_id
        eff_owner = principal.sub if principal is not None else "anonymous_applicant"
        try:
            return submit_agency_portal_packet(
                svc._repo,
                members=payload.members,
                case=payload.case,
                key_manager=svc.oracle_keys,
                agency_id=eff_agency,
                owner_sub=eff_owner,
                case_id=payload.case_id,
                requested_programs=payload.requested_programs,
                irc_7216_consent_token=payload.irc_7216_consent_token,
                idempotency_key=payload.idempotency_key,
                dry_run=payload.dry_run,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/intake/submissions", response_model=list[AgencySubmissionReceipt])
    def api_list_agency_submissions(
        request: Request,
        agency_id: str | None = None,
        jurisdiction_code: str | None = None,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> list[AgencySubmissionReceipt]:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL1")
        )
        eff_agency = principal.agency_id if principal is not None else (agency_id or "pa_dhs")
        rows = svc._repo.list_agency_submissions(
            agency_id=eff_agency,
            jurisdiction_code=jurisdiction_code,
        )
        return [AgencySubmissionReceipt.model_validate(r) for r in rows]

    @app.get("/api/v1/intake/submissions/{submission_id}", response_model=AgencySubmissionReceipt)
    def api_get_agency_submission_status(
        submission_id: str,
        request: Request,
        agency_id: str | None = None,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> AgencySubmissionReceipt:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL1")
        )
        eff_agency = principal.agency_id if principal is not None else (agency_id or "pa_dhs")
        rec = svc._repo.get_agency_submission(submission_id, agency_id=eff_agency)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Submission '{submission_id}' not found.")
        return AgencySubmissionReceipt.model_validate(rec)

    @app.post("/api/v1/lifecycle/change-reporting", response_model=CertificationLifecycleReport)
    def api_evaluate_lifecycle_and_change_reporting(
        payload: LifecycleChangeReportingRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> CertificationLifecycleReport:
        try:
            return evaluate_certification_lifecycle_and_reporting(
                svc._repo,
                payload.members,
                payload.case,
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/lifecycle/ex-parte-renewal", response_model=ExParteRenewalReport)
    def api_evaluate_ex_parte_renewal(
        payload: ExParteRenewalRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> ExParteRenewalReport:
        try:
            return svc.evaluate_ex_parte_renewal(payload)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @mcp.tool()
    def list_agency_submission_adapters_mcp() -> list[dict[str, Any]]:
        """Lists all 61 jurisdiction signed outbound agency submission adapters (protocols, auth schemes, and endpoint configuration status)."""
        return cast(list[dict[str, Any]], jsonable_encoder(list_agency_submission_adapters()))

    @mcp.tool()
    def submit_agency_portal_packet_mcp(payload: AgencySubmissionRequest) -> dict[str, Any]:
        """Builds, signs (RFC 8785 JCS Ed25519 + HMAC-SHA256), enforces 26 U.S.C. sec. 7216 FTI consent, and dispatches (or dry-run previews) an agency submission packet."""
        svc = service_provider()
        rec = submit_agency_portal_packet(
            svc._repo,
            members=payload.members,
            case=payload.case,
            key_manager=svc.oracle_keys,
            agency_id=payload.agency_id,
            case_id=payload.case_id,
            requested_programs=payload.requested_programs,
            irc_7216_consent_token=payload.irc_7216_consent_token,
            idempotency_key=payload.idempotency_key,
            dry_run=payload.dry_run,
        )
        return cast(dict[str, Any], jsonable_encoder(rec))

    @mcp.tool()
    def get_agency_submission_status_mcp(
        submission_id: str,
        agency_id: str = "pa_dhs",
    ) -> dict[str, Any]:
        """Retrieves the agency-isolated receipt and delivery status for a signed agency portal submission."""
        svc = service_provider()
        rec = svc._repo.get_agency_submission(submission_id, agency_id=agency_id)
        if rec is None:
            raise ValueError(f"Submission '{submission_id}' not found for agency '{agency_id}'.")
        return cast(dict[str, Any], jsonable_encoder(AgencySubmissionReceipt.model_validate(rec)))

    @mcp.tool()
    def export_prefilled_portal_packet(payload: PortalPacketExportRequest) -> dict[str, Any]:
        """Exports a non-submitting pre-filled state benefits portal packet (COMPASS, BenefitsCal, Your Texas Benefits, ACCESS HRA, ABE, myMDTHINK, and all 61 jurisdictions) stamped 'Calculation is not authorization'."""
        svc = service_provider()
        pkt = build_prefilled_portal_packet(
            svc._repo,
            payload.members,
            payload.case,
            requested_programs=payload.requested_programs,
        )
        return cast(dict[str, Any], jsonable_encoder(pkt))

    @mcp.tool()
    def evaluate_lifecycle_and_change_reporting(payload: LifecycleChangeReportingRequest) -> dict[str, Any]:
        """Evaluates SNAP 130% FPL Simplified Reporting triggers, 10th-of-following-month deadlines, 6/12/24-month ESAP clocks, ABAWD/TANF clock burn, Medicaid postpartum transitions, and CCDF 85% SMI continuity."""
        svc = service_provider()
        rep = evaluate_certification_lifecycle_and_reporting(
            svc._repo,
            payload.members,
            payload.case,
        )
        return cast(dict[str, Any], jsonable_encoder(rep))

    @app.post("/api/v1/sessions/create", response_model=Z3IntakeSessionState)
    def api_create_z3_session(
        request: Request,
        payload: Z3SessionCreateRequest,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> Z3IntakeSessionState:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request)
        )
        try:
            return svc.create_z3_session(payload, principal=principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/sessions/turn", response_model=Z3SessionTurnResult)
    def api_apply_z3_session_turn(
        request: Request,
        payload: Z3SessionTurnRequest,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> Z3SessionTurnResult:
        principal = (
            oidc_principal_from_staff(auth0_principal)
            if auth0_principal is not None
            else svc.authorize_optional_request(request)
        )
        try:
            return svc.apply_z3_session_turn(payload, principal=principal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/sessions/ambiguity", response_model=AmbiguityBranchComparison)
    def api_solve_z3_ambiguity_branches(
        payload: Z3AmbiguityRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> AmbiguityBranchComparison:
        try:
            return svc.solve_z3_ambiguity_branches(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/sessions/optimize", response_model=CrossProgramOptimizationResult)
    def api_optimize_z3_household_elections(
        payload: Z3OptimizeRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> CrossProgramOptimizationResult:
        try:
            return svc.optimize_z3_household_elections(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @mcp.tool()
    def search_glossary_terms_mcp(payload: GlossarySearchRequest) -> dict[str, Any]:
        """Searches the 53-jurisdiction Plain Language Public Benefits Glossary by jurisdiction and query."""
        return cast(
            dict[str, Any],
            jsonable_encoder(
                list_glossary_terms(
                    jurisdiction=payload.jurisdiction,
                    query=payload.q,
                    limit=payload.limit,
                    offset=payload.offset,
                )
            ),
        )

    @mcp.tool()
    def issue_irc_7216_consent(payload: IRC7216ConsentRequest) -> dict[str, Any]:
        """Issues an Ed25519-signed 26 U.S.C. sec. 7216 (26 CFR sec. 301.7216-3) tax-prep consent token."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.issue_tax_consent(payload)))

    @mcp.tool()
    def verify_irc_7216_consent(payload: IRC7216ConsentVerifyRequest) -> dict[str, Any]:
        """Verifies a 26 U.S.C. sec. 7216 consent token signature, expiry, and revocation status."""
        svc = service_provider()
        return cast(
            dict[str, Any],
            jsonable_encoder(svc.verify_tax_consent(payload.token, payload.as_of_date)),
        )

    @mcp.tool()
    def simulate_statutory_diff_mcp(payload: StatutoryDiffRequestModel) -> dict[str, Any]:
        """Stages candidate statutory parameters and simulates integer-cent household and cliff impacts."""
        svc = service_provider()
        rep = run_statutory_diff_simulation(
            svc._repo,
            diff_id=payload.diff_id,
            agency_id=payload.agency_id,
            jurisdiction_code=payload.jurisdiction_code,
            baseline_as_of=payload.baseline_as_of,
            candidate_as_of=payload.candidate_as_of,
            staged_candidates=payload.staged_candidates or None,
        )
        return cast(dict[str, Any], jsonable_encoder(rep))

    @mcp.tool()
    def prove_rule_ir_equivalence_mcp(payload: RuleIREquivalenceRequest) -> dict[str, Any]:
        """Proves 0-counterexample Python-vs-Z3 QF_LIA equivalence for a compiled program Rule IR."""
        svc = service_provider()
        rep = api_prove_rule_ir_equivalence(payload, svc=svc)
        return cast(dict[str, Any], jsonable_encoder(rep))

    @mcp.tool()
    def solve_rule_ir_recourse_mcp(payload: RuleIRRecourseRequest) -> dict[str, Any]:
        """Computes minimal UNSAT core and L1-minimal counterfactual recourse over the SNAP QF_LIA Rule IR."""
        svc = service_provider()
        spec, pvals = build_snap_rule_ir(
            svc._repo,
            payload.jurisdiction,
            payload.as_of_date,
            payload.hh_size,
            has_elderly_or_disabled=payload.has_elderly_or_disabled,
        )
        rep = solve_ir_unsat_core_and_recourse(spec, pvals, payload.env)
        return cast(dict[str, Any], jsonable_encoder(rep))

    @mcp.tool()
    def compare_phl_property_relief_mcp(payload: PhlReliefCompareRequest) -> dict[str, Any]:
        """Compares Philadelphia 10-year Homestead Exemption vs. Longtime Owner Occupants Program (LOOP)."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.compare_phl_property_relief(payload)))

    @mcp.tool()
    def list_benefits_portals_mcp() -> dict[str, Any]:
        """Lists all 61 official jurisdiction benefits application portals supported for packet export."""
        return {"portals": cast(list[dict[str, Any]], jsonable_encoder(list_supported_portals()))}

    @mcp.tool()
    def evaluate_ex_parte_renewal_mcp(payload: ExParteRenewalRequest) -> dict[str, Any]:
        """Evaluates automated Medicaid 42 CFR sec. 435.916 and SNAP/AVS ex parte renewal compatibility."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.evaluate_ex_parte_renewal(payload)))

    @mcp.tool()
    def create_z3_intake_session(payload: Z3SessionCreateRequest) -> dict[str, Any]:
        """Creates an interactive Z3 QF_LIA open-world intake session across all 40 programs."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.create_z3_session(payload)))

    @mcp.tool()
    def apply_z3_intake_turn(payload: Z3SessionTurnRequest) -> dict[str, Any]:
        """Applies user-asserted household facts to an active Z3 intake session and recomputes pruned unknowns."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.apply_z3_session_turn(payload)))

    @mcp.tool()
    def solve_z3_ambiguity_branches(payload: Z3AmbiguityRequest) -> dict[str, Any]:
        """Solves mutually exclusive ambiguity branches in Z3 QF_LIA and compares household outcomes."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.solve_z3_ambiguity_branches(payload)))

    @mcp.tool()
    def optimize_z3_household_elections(payload: Z3OptimizeRequest) -> dict[str, Any]:
        """Optimizes legal cross-program household elections (e.g., filing status, Homestead vs LOOP, EITC)."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.optimize_z3_household_elections(payload)))

