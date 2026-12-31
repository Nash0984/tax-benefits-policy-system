from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import jinja2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from policy_system.check_documents.agency_submission import list_agency_submission_adapters
from policy_system.check_documents.document_models import new_unlinked_upload_identifiers
from policy_system.check_documents.documents import (
    DOCTYPE_CROSS_PROGRAM_MAP,
    PreClassifiedDocument,
    ReviewAction,
    build_required_documents_checklist,
    map_confirmed_documents_to_case,
)
from policy_system.connect_software.http_api import (
    DocumentChecklistRequest,
    DocumentMapToCaseRequest,
    DocumentReviewDecisionRequest,
    PolicyService,
)
from policy_system.connect_software.tool_directory import load_tool_directory
from policy_system.decide_eligibility.rules.work_requirement_hours import check_form_entry
from policy_system.decide_eligibility.verification.prover_denial import clone_case_with_updates
from policy_system.read_and_change_rules.chapter_addresses import DEFAULT_AUDIENCE
from policy_system.read_and_change_rules.policy_chat import (
    enforce_no_ssn,
)
from policy_system.web_app.request_dates import as_of_or_today
from policy_system.web_app.site_pages import render_site_page
from policy_system.web_app.web_ui_helpers import (
    _base_template_context,
    _build_document_scenario,
    _normalize_audience,
    _preview_document_without_mutating_ledger,
    _sanitize_next_path,
)
from policy_system.work_a_case.staff_access import (
    DocumentUploaderPrincipal,
    StaffPrincipal,
    can_publish_policy,
    oidc_browser_config,
    optional_document_uploader,
    optional_oidc_staff_principal,
    require_document_review_staff,
)
from policy_system.work_a_case.tax_consent import (
    DEFAULT_DISCLOSURE_PURPOSE,
    REV_PROC_2013_14_MANDATORY_NOTICES,
    IRC7216ConsentRequest,
)


def _document_review_available(uploader: DocumentUploaderPrincipal | None) -> bool:
    return bool(
        uploader is not None
        and uploader.actor_type == "staff"
        and uploader.staff_role in {"caseworker", "reviewer", "supervisor", "owner"}
    )


def register_web_intake_and_staff_routes(
    router: APIRouter,
    service_provider: Callable[[], PolicyService],
    _render: Callable[[str, dict[str, Any]], HTMLResponse],
    env: jinja2.Environment,
) -> None:
    @router.get("/documents", response_class=HTMLResponse)
    def page_documents(
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query(DEFAULT_AUDIENCE),
        scenario: str = Query("phl_w2_wage_tax_refund"),
        uploader: DocumentUploaderPrincipal | None = Depends(optional_document_uploader),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "documents", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        scenarios, active_doc, members, case = _build_document_scenario(scenario, jur, as_of)

        # Read-only sufficiency evaluation on GET so opening /documents never mutates audit_events!
        eval_res = _preview_document_without_mutating_ledger(svc, active_doc)
        mapped = map_confirmed_documents_to_case(svc._repo, members, case, [active_doc])
        checklist = build_required_documents_checklist(svc._repo, members, case)

        base.update(
            {
                "scenarios": scenarios,
                "selected_scenario": scenario,
                "doc_types": sorted(DOCTYPE_CROSS_PROGRAM_MAP.keys()),
                "active_doc": active_doc,
                "eval_result": eval_res,
                "mapped_case": mapped,
                "checklist": checklist,
                "document_upload_signed_in": uploader is not None,
                "document_review_available": _document_review_available(uploader),
            }
        )
        return _render("documents.html", base)

    @router.post("/documents", response_class=HTMLResponse)
    async def page_documents_submit(
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query(DEFAULT_AUDIENCE),
        scenario: str = Form("phl_w2_wage_tax_refund"),
        document_type: str = Form("paystub"),
        application_stage: str = Form("initial"),
        document_effective_date: str = Form(""),
        expiration_date: str = Form(""),
        gross_pay_dollars: str = Form(""),
        pay_frequency: str = Form("biweekly"),
        verified_monthly_hours: str = Form(""),
        w2_box1_dollars: str = Form(""),
        w2_box19_dollars: str = Form(""),
        f1095a_slcsp_annual_dollars: str = Form(""),
        f13614c_dependent_care_annual_dollars: str = Form(""),
        f1098t_half_time_student: str | None = Form(None),
        confidence_bps: int = Form(9600),
        human_confirmed: str | None = Form(None),
        irc_7216_consent_signed: str | None = Form(None),
        upload_file: UploadFile | None = File(None),
        uploader: DocumentUploaderPrincipal | None = Depends(optional_document_uploader),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        has_uploaded_file = upload_file is not None and bool(upload_file.filename)
        if has_uploaded_file and uploader is None:
            raise HTTPException(
                status_code=401,
                detail="Sign in before uploading a document. Open /sign-in?next=%2Fdocuments.",
            )
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "documents", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        scenarios, _, members, case = _build_document_scenario(scenario, jur, as_of)

        eff_dt = date.fromisoformat(document_effective_date) if document_effective_date.strip() else None
        exp_dt = date.fromisoformat(expiration_date) if expiration_date.strip() else None
        gp_cents = int(round(float(gross_pay_dollars) * 100)) if gross_pay_dollars.strip() else None
        hrs_val = int(verified_monthly_hours) if verified_monthly_hours.strip() else None
        b1_cents = int(round(float(w2_box1_dollars) * 100)) if w2_box1_dollars.strip() else 0
        b19_cents = int(round(float(w2_box19_dollars) * 100)) if w2_box19_dollars.strip() else 0
        slcsp_yr_cents = (
            int(round(float(f1095a_slcsp_annual_dollars) * 100))
            if f1095a_slcsp_annual_dollars.strip()
            else 0
        )
        dep_care_yr_cents = (
            int(round(float(f13614c_dependent_care_annual_dollars) * 100))
            if f13614c_dependent_care_annual_dollars.strip()
            else 0
        )
        half_time_flag = f1098t_half_time_student == "1" 
        stage_val: Any = (
            application_stage
            if application_stage in {"initial", "renewal", "change", "expedited"}
            else "initial"
        )
        freq_val: Any = (
            pay_frequency
            if pay_frequency in {"weekly", "biweekly", "semimonthly", "monthly"}
            else "biweekly"
        )
        consent_flag = irc_7216_consent_signed == "1"
        confirmed_flag = human_confirmed == "1"

        submitted_doc = PreClassifiedDocument(
            jurisdiction=jur,
            as_of_date=as_of,
            application_stage=stage_val,
            document_type=document_type,
            confidence_bps=max(0, min(10000, confidence_bps)),
            human_confirmed=confirmed_flag,
            document_effective_date=eff_dt,
            expiration_date=exp_dt,
            gross_pay_cents=gp_cents,
            pay_frequency=freq_val,
            verified_monthly_hours=hrs_val,
            w2_box1_wages_cents=b1_cents,
            w2_box18_local_wages_cents=b1_cents,
            w2_box19_local_tax_cents=b19_cents,
            w2_box20_locality="PHL" if b19_cents > 0 else "",
            f1095a_slcsp_annual_cents=slcsp_yr_cents,
            f1098t_half_time_student=half_time_flag,
            f13614c_dependent_care_annual_cents=dep_care_yr_cents,
            irc_7216_consent_signed=consent_flag,
        )
        raw_bytes: bytes | None = None
        mime = "application/json"
        if has_uploaded_file and upload_file is not None:
            raw_bytes = await upload_file.read()
            mime = (upload_file.content_type or "application/pdf").strip()
            case_id, person_id = new_unlinked_upload_identifiers()
            submitted_doc = submitted_doc.model_copy(
                update={"case_id": case_id, "person_id": person_id}
            )

        eval_res = svc.evaluate_document(
            doc=submitted_doc,
            raw_bytes=raw_bytes,
            mime_type=mime,
            agency_id=uploader.organization_id if uploader else None,
            owner_sub=uploader.subject if uploader else None,
        )
        case_updated = clone_case_with_updates(
            case,
            application_stage=stage_val,
            irc_7216_consent_signed=consent_flag,
        )
        mapped = svc.map_documents_to_case(
            DocumentMapToCaseRequest(
                members=members,
                case=case_updated,
                documents=[submitted_doc],
            )
        )
        checklist = svc.build_document_checklist(
            DocumentChecklistRequest(members=members, case=case_updated)
        )
        base.update(
            {
                "scenarios": scenarios,
                "selected_scenario": scenario,
                "doc_types": sorted(DOCTYPE_CROSS_PROGRAM_MAP.keys()),
                "active_doc": submitted_doc,
                "eval_result": eval_res,
                "mapped_case": mapped,
                "checklist": checklist,
                "document_upload_signed_in": uploader is not None,
                "document_review_available": _document_review_available(uploader),
            }
        )
        return _render("documents.html", base)

    @router.get("/review-queue", response_class=HTMLResponse)
    def page_review_queue(
        request: Request,
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("caseworker"),
        verdict: str = Query("ALL"),
        inspect_id: str = Query(""),
        oidc_staff: StaffPrincipal = Depends(require_document_review_staff),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "review_queue", jurisdiction, as_of, aud)
        flt = verdict.upper() if verdict.upper() in {"ALL", "NEEDS_REVIEW", "UNSAT", "SAT"} else "ALL"
        if can_publish_policy(oidc_staff):
            agency_submissions = svc.documents.submissions
            agency_fti = svc.documents.fti_extractions
            telemetry = svc.document_telemetry()
        else:
            if not oidc_staff.organization_id:
                raise HTTPException(
                    status_code=403,
                    detail="An organization-bound account is required to open the review queue.",
                )
            agency_submissions = [
                item for item in svc.documents.submissions
                if item.agency_id == oidc_staff.organization_id
            ]
            agency_fti = [
                item for item in svc.documents.fti_extractions
                if item.agency_id == oidc_staff.organization_id
            ]
            telemetry = svc.document_telemetry(agency_id=oidc_staff.organization_id)
        subs = [
            s
            for s in agency_submissions
            if flt == "ALL" or s.sufficiency.overall_verdict == flt
        ]
        ftis = [
            f
            for f in agency_fti
            if flt == "ALL" or f.sufficiency.overall_verdict == flt
        ]
        inspected: Any = None
        inspected_id_val = ""
        if inspect_id.strip():
            inspected = next(
                (s for s in agency_submissions if s.submission_id == inspect_id.strip()),
                None,
            ) or next(
                (f for f in agency_fti if f.fti_extraction_id == inspect_id.strip()),
                None,
            )
            if inspected is not None:
                inspected_id_val = inspect_id.strip()
        if inspected is None and (subs or ftis):
            if subs:
                inspected = subs[0]
                inspected_id_val = subs[0].submission_id
            elif ftis:
                inspected = ftis[0]
                inspected_id_val = ftis[0].fti_extraction_id

        base.update(
            {
                "verdict_filter": flt,
                "telemetry": telemetry,
                "solver_telemetry": svc.solver_pool.telemetry(),
                "filtered_submissions": subs,
                "filtered_fti": ftis,
                "inspected_record": inspected,
                "inspected_id": inspected_id_val,
            }
        )
        return _render("review_queue.html", base)

    @router.post("/review-queue", response_class=HTMLResponse)
    def page_review_queue_action(
        request: Request,
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("caseworker"),
        verdict: str = Query("ALL"),
        record_id: str = Form(...),
        action: ReviewAction = Form("approve"),
        override_rationale_code: str = Form(""),
        oidc_staff: StaffPrincipal = Depends(require_document_review_staff),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        record = next(
            (item for item in svc.documents.submissions if item.submission_id == record_id),
            None,
        ) or next(
            (item for item in svc.documents.fti_extractions if item.fti_extraction_id == record_id),
            None,
        )
        if record is not None and not can_publish_policy(oidc_staff):
            if (
                not oidc_staff.organization_id
                or record.agency_id != oidc_staff.organization_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail="This document belongs to another agency.",
                )
        rat_val: Any = override_rationale_code.strip() or None
        svc.review_document_submission(
            DocumentReviewDecisionRequest(
                record_id=record_id,
                action=action,
                reviewer_role="caseworker",
                principal_sub=oidc_staff.subject,
                override_rationale_code=rat_val,
            )
        )
        return page_review_queue(
            request=request,
            jurisdiction=jurisdiction,
            as_of=as_of,
            audience=audience,
            verdict=verdict,
            inspect_id=record_id,
            oidc_staff=oidc_staff,
            svc=svc,
        )



    @router.get("/tax-consent", response_class=HTMLResponse)
    def page_tax_consent(
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("vita_preparer"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "tax_consent", jurisdiction, as_of, aud)
        form_data = IRC7216ConsentRequest.model_construct(
            taxpayer_name="",
            preparer_or_site_name="VITA / Tax-Prep Partner Site",
            recipient_name="State/Local Benefits Screening & Navigator Program",
            purpose=DEFAULT_DISCLOSURE_PURPOSE,
            jurisdiction_code=str(base["ctx_jurisdiction"]),
            tax_year=2026,
            consent_to_use=False,
            consent_to_disclose=False,
            duration_days=365,
            signed_date=as_of,
            taxpayer_electronic_signature="",
            standalone_after_8879_confirmed=False,
            action="grant",
        )
        base.update(
            {
                "mandatory_notices": list(REV_PROC_2013_14_MANDATORY_NOTICES),
                "form_data": form_data,
                "receipt": None,
                "error_message": None,
            }
        )
        return _render("tax_consent.html", base)

    @router.post("/tax-consent", response_class=HTMLResponse)
    def page_tax_consent_submit(
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("vita_preparer"),
        taxpayer_name: str = Form("Resident Taxpayer"),
        preparer_or_site_name: str = Form("VITA / Tax-Prep Partner Site"),
        recipient_name: str = Form("State/Local Benefits Screening & Navigator Program"),
        purpose: str = Form(DEFAULT_DISCLOSURE_PURPOSE),
        tax_year: int = Form(2026),
        duration_days: int = Form(365),
        consent_to_use: str | None = Form(None),
        consent_to_disclose: str | None = Form(None),
        taxpayer_electronic_signature: str = Form(""),
        standalone_after_8879_confirmed: str | None = Form(None),
        action: str = Form("grant"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "tax_consent", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        act_val: Any = "decline" if action == "decline" else "grant"
        req = IRC7216ConsentRequest(
            taxpayer_name=taxpayer_name.strip() or "Resident Taxpayer",
            preparer_or_site_name=preparer_or_site_name.strip() or "VITA / Tax-Prep Partner Site",
            recipient_name=recipient_name.strip() or "State/Local Benefits Screening & Navigator Program",
            purpose=purpose.strip() or DEFAULT_DISCLOSURE_PURPOSE,
            jurisdiction_code=jur,
            tax_year=tax_year,
            consent_to_use=(consent_to_use == "1"),
            consent_to_disclose=(consent_to_disclose == "1"),
            duration_days=duration_days,
            signed_date=as_of,
            taxpayer_electronic_signature=taxpayer_electronic_signature.strip(),
            standalone_after_8879_confirmed=(standalone_after_8879_confirmed == "1"),
            action=act_val,
        )
        receipt = None
        err_msg = None
        try:
            receipt = svc.issue_tax_consent(req)
        except ValueError as exc:
            err_msg = str(exc)

        base.update(
            {
                "mandatory_notices": list(REV_PROC_2013_14_MANDATORY_NOTICES),
                "form_data": req,
                "receipt": receipt,
                "error_message": err_msg,
            }
        )
        return _render("tax_consent.html", base)

    @router.get("/api/v1/workspaces")
    def api_list_workspace_capabilities(
        svc: PolicyService = Depends(service_provider),
    ) -> list[dict[str, Any]]:
        # The same tool cards as /api/v1/tasks, read from migration 014.
        return list(load_tool_directory(svc._repo).cards)

    @router.get("/glossary", response_class=HTMLResponse)
    def page_public_glossary(svc: PolicyService = Depends(service_provider)) -> HTMLResponse:
        return render_site_page(env, "glossary.html", {}, repo=svc._repo, active_path="/glossary")

    @router.get("/sign-in", response_class=HTMLResponse)
    def page_sign_in(
        request: Request,
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("caseworker"),
        next_path: str = Query("/staff", alias="next"),
        error: str = Query(""),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "sign_in", jurisdiction, as_of, aud, request=request)
        base.update(
            {
                "oidc_configured": _is_oidc_configured(request),
                "oidc_login_url": oidc_browser_config(request).get(
                    "login_url", "/auth/login"
                ),
                "next_path": _sanitize_next_path(next_path, "/staff"),
                "error_message": error.strip() or None,
            }
        )
        return _render("sign_in.html", base)

    @router.post("/sign-out")
    def submit_sign_out(request: Request) -> RedirectResponse:
        if "session" in request.scope:
            request.session.clear()
        redirect = RedirectResponse(url="/auth/logout?returnTo=/", status_code=303)
        redirect.delete_cookie(
            key="policy_oidc_auth_session",
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return redirect

    def _is_oidc_configured(request: Request) -> bool:
        return bool(oidc_browser_config(request).get("configured"))

    @router.get("/staff", response_model=None)
    def page_staff_workspace(
        request: Request,
        jurisdiction: str = Query("phl"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("caseworker"),
        oidc_staff: StaffPrincipal | None = Depends(optional_oidc_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse | RedirectResponse:
        if oidc_staff is None:
            if _is_oidc_configured(request):
                return RedirectResponse(url="/auth/login?returnTo=/staff", status_code=303)
            return render_site_page(
                env, "workspace_unavailable.html",
                {
                    "page_title": "Staff workspace unavailable",
                    "heading": "Staff Workspace Unavailable",
                    "message": (
                        "Staff sign-in stays closed because identity verification is not "
                        "set up for this environment. Public policy and screening tools "
                        "remain available."
                    ),
                },
                repo=svc._repo, active_path="/staff", status_code=503,
            )
        if oidc_staff.role == "partner":
            raise HTTPException(status_code=403, detail="Partner accounts cannot open the staff workspace.")
        if not can_publish_policy(oidc_staff) and not oidc_staff.organization_id:
            raise HTTPException(
                status_code=403,
                detail="An organization-bound account is required to open the staff workspace.",
            )

        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "staff", jurisdiction, as_of, aud, request=request)
        pending_docs: list[dict[str, Any]] = []
        for sub in svc.documents.submissions:
            if (
                not can_publish_policy(oidc_staff)
                and sub.agency_id != oidc_staff.organization_id
            ):
                continue
            if not sub.human_confirmed or sub.sufficiency.overall_verdict == "NEEDS_REVIEW":
                pending_docs.append(
                    {
                        "record_id": sub.submission_id,
                        "document_type": sub.document_type,
                        "jurisdiction": sub.jurisdiction_code,
                        "confidence_bps": sub.confidence_bps,
                    }
                )
        assert oidc_staff is not None
        staff_agency = oidc_staff.organization_id
        staff_operator_sub = oidc_staff.subject
        staff_role_code = oidc_staff.role
        agency_subs = svc._repo.list_agency_submissions(agency_id=staff_agency)
        adapters = list_agency_submission_adapters()
        base.update(
            {
                "staff_agency_id": staff_agency,
                "agency_submissions": agency_subs,
                "submission_adapters": adapters,
                "staff_operator_sub": staff_operator_sub,
                "staff_role_code": staff_role_code,
                "pending_docs": pending_docs,
                "doc_telemetry": (
                    svc.document_telemetry()
                    if can_publish_policy(oidc_staff)
                    else svc.document_telemetry(agency_id=oidc_staff.organization_id)
                ),
                "window_report": svc.audit_windows(as_of_date=as_of),
                "audit_status": svc.verify_audit_chain(),
            }
        )
        return _render("staff.html", base)

    @router.get("/partners", response_model=None)
    def page_partners_workspace(
        request: Request,
        jurisdiction: str = Query("pa"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("caseworker"),
        oidc_staff: StaffPrincipal | None = Depends(optional_oidc_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse | RedirectResponse:
        if oidc_staff is None:
            if _is_oidc_configured(request):
                return RedirectResponse(url="/auth/login?returnTo=/partners", status_code=303)
            return render_site_page(
                env, "workspace_unavailable.html",
                {
                    "page_title": "Partner workspace unavailable",
                    "heading": "Partner Workspace Unavailable",
                    "message": (
                        "Community partner sign-in stays closed because identity "
                        "verification is not set up for this environment."
                    ),
                },
                repo=svc._repo, active_path="/partners", status_code=503,
            )

        assert oidc_staff is not None
        partner_agency_id = oidc_staff.organization_id
        partner_operator_sub = oidc_staff.subject
        partner_role_code = oidc_staff.role
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "partners", jurisdiction, as_of, aud, request=request)
        base.update(
            {
                "partner_agency_id": partner_agency_id,
                "partner_operator_sub": partner_operator_sub,
                "partner_role_code": partner_role_code,
                "cert_result": None,
            }
        )
        return _render("partners.html", base)

    @router.post("/partners", response_model=None)
    def submit_partner_work_certification(
        request: Request,
        case_reference: str = Form(...),
        activity_month: str = Form(...),
        paid_work_hours: int = Form(0),
        training_or_service_hours: int = Form(0),
        monthly_wages_dollars: float = Form(0.0),
        half_time_student: str = Form(""),
        jurisdiction: str = Query("pa"),
        as_of: date = Depends(as_of_or_today),
        audience: str = Query("caseworker"),
        oidc_staff: StaffPrincipal | None = Depends(optional_oidc_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse | RedirectResponse:
        if oidc_staff is None:
            if _is_oidc_configured(request):
                raise HTTPException(
                    status_code=401,
                    detail="Sign in as a partner or staff member to submit certifications.",
                )
            raise HTTPException(
                status_code=503,
                detail="Community partner certification sign-in is fail-closed.",
            )
        partner_agency_id = oidc_staff.organization_id
        partner_operator_sub = oidc_staff.subject
        partner_role_code = oidc_staff.role
        clean_ref = case_reference.strip()
        enforce_no_ssn(clean_ref)
        wages_cents = max(0, round(float(monthly_wages_dollars) * 100))
        is_half_time = half_time_student.strip() == "1"
        try:
            form_check = check_form_entry(
                month=activity_month.strip(),
                jurisdiction=jurisdiction,
                paid_work_hours=int(paid_work_hours),
                work_program_or_service_hours=int(training_or_service_hours),
                half_time_student=is_half_time,
                monthly_wages_cents=wages_cents,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        total_hrs = form_check.total_hours
        meets_standard = form_check.meets_standard
        summary = (
            "Meets the 80-hour/month or $580.00/mo FLSA minimum-wage community-engagement threshold "
            "under 7 CFR sec. 273.24 and P.L. 119-21."
            if meets_standard
            else "Below 80 hours/mo and below $580.00/mo FLSA wage equivalent; screen household for dependent-care, medical frailty, pregnancy, or UI exemptions."
        )
        disclaimer = "Calculation is not authorization: official eligibility decisions remain with the administering public agency."
        audit_id = svc._repo.record_audit_event(
            workflow_role="caseworker",
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            as_of_recorded=datetime.now(UTC),
            input_payload={
                "partner_agency_id": partner_agency_id,
                "case_reference": clean_ref,
                "activity_month": activity_month.strip(),
                "total_verified_hours": total_hrs,
                "monthly_wages_cents": wages_cents,
                "half_time_student": is_half_time,
            },
            decision_output={
                "meets_80_hour_standard": meets_standard,
                "disclaimer": disclaimer,
            },
            citations_used=["7 CFR sec. 273.24", "42 U.S.C. sec. 1396a(e)(14)(L)"],
        )
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "partners", jurisdiction, as_of, aud, request=request)
        base.update(
            {
                "partner_agency_id": partner_agency_id,
                "partner_operator_sub": partner_operator_sub,
                "partner_role_code": partner_role_code,
                "cert_result": {
                    "case_reference": clean_ref,
                    "activity_month": activity_month.strip(),
                    "paid_work_hours": max(0, int(paid_work_hours)),
                    "training_or_service_hours": max(0, int(training_or_service_hours)),
                    "total_verified_hours": total_hrs,
                    "monthly_wages_cents": wages_cents,
                    "half_time_student": is_half_time,
                    "meets_80_hour_standard": meets_standard,
                    "statutory_summary": summary,
                    "disclaimer": disclaimer,
                    "audit_event_id": audit_id,
                },
            }
        )
        return _render("partners.html", base)
