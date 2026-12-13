from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from policy_system.interfaces.http_api import (
    EvaluationRequest,
    JointCliffRequest,
    NoticeGenerationRequest,
    PhlReliefCompareRequest,
    PolicyService,
    QCPreIssuanceRequest,
)
from policy_system.interfaces.policy_chat import (
    ChatRequest,
    RuleMapRequest,
    rank_chapters_over_stored_rules,
)
from policy_system.interfaces.web_ui_helpers import (
    _CANDIDATE_PROBE_DATES,
    _REPO_ROOT,
    _TEMPLATES_DIR,
    _VALID_AUDIENCES,
    _VECTORS_PATH,
    _base_template_context,
    _build_document_scenario,
    _build_jinja_env,
    _enrich_chapter_detail,
    _fmt_cents_usd,
    _fmt_param_value,
    _is_clerk_oidc_configured,
    _is_https_request,
    _is_walkthrough_auth_enabled,
    _load_vectors_safe,
    _normalize_audience,
    _preview_document_without_mutating_ledger,
    _sanitize_next_path,
    _set_oidc_session_cookie,
    _sha256_hex,
    _to_json_script,
    _try_resolve_browser_principal,
    _vector_to_roster_and_case,
)
from policy_system.interfaces.web_ui_staff_routes import register_web_intake_and_staff_routes
from policy_system.persistence.repository import (
    PolicyChapterRecord,
)
from policy_system.rules.evaluator import DwellingAndCaseFacts
from policy_system.rules.household_units import PersonFact
from policy_system.verification.prover import clone_case_with_updates

# The rule map builds one parent and up to seven children from the household size.
RULE_MAP_MAX_HOUSEHOLD_SIZE = 8


def create_web_router(service_provider: Callable[[], PolicyService]) -> APIRouter:
    """
    Server-rendered Jinja2 multi-page web application router.
    Every page renders live repository and evaluator state on the server and supports
    dynamic partial updates, deep-linkable URLs, inline SVG charts, and SSE streaming.
    """
    env = _build_jinja_env()
    router = APIRouter()

    def _render(template_name: str, context: dict[str, Any]) -> HTMLResponse:
        tmpl = env.get_template(template_name)
        return HTMLResponse(tmpl.render(**context))

    @router.get("/", response_class=HTMLResponse)
    def page_overview(
        request: Request,
        jurisdiction: str = Query("phl"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("caseworker"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "overview", jurisdiction, as_of, aud, request=request)
        parent_by_code = {j.code: j.parent_code for j in base["jurisdictions"]}
        chapter_counts = svc._repo.count_chapters_by_jurisdiction(as_of=as_of)
        jur_rows: list[dict[str, Any]] = []
        for jur in base["jurisdictions"]:
            chain: list[str] = []
            cursor: str | None = jur.code
            while cursor is not None and cursor not in chain:
                chain.append(cursor)
                cursor = parent_by_code.get(cursor)
            own_count = chapter_counts.get(jur.code, 0)
            inherited_count = sum(chapter_counts.get(code, 0) for code in chain)
            jur_rows.append(
                {
                    "record": jur,
                    "chain_str": " -> ".join(chain),
                    "inherited_chapter_count": inherited_count,
                    "own_chapter_count": own_count,
                }
            )
        vectors = _load_vectors_safe()
        audit_status = svc.verify_audit_chain()
        base.update(
            {
                "jurisdiction_rows": jur_rows,
                "vectors": vectors,
                "audit_status": audit_status,
            }
        )
        return _render("overview.html", base)

    @router.get("/navigator", response_class=HTMLResponse)
    def page_navigator(
        jurisdiction: str = Query("phl"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("caseworker"),
        program: str = Query(""),
        q: str = Query(""),
        slug: str = Query(""),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "navigator", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        all_for_jur = svc._repo.list_chapters(as_of=as_of, jurisdiction=jur)
        programs = sorted({c.program for c in all_for_jur})
        prog_filter = program.strip() or None

        if q.strip():
            ranked, _ = rank_chapters_over_stored_rules(
                svc._repo,
                query=q.strip(),
                as_of=as_of,
                jurisdiction=jur,
                program=prog_filter,
                limit=50,
            )
            chapters = ranked
        else:
            chapters = svc._repo.list_chapters(
                as_of=as_of, jurisdiction=jur, program=prog_filter
            )

        selected: PolicyChapterRecord | None = None
        if slug.strip():
            selected = svc._repo.get_chapter_by_slug(
                slug=slug.strip(), as_of=as_of, jurisdiction=jur
            )
        if selected is None and chapters:
            selected = chapters[0]

        detail = (
            _enrich_chapter_detail(svc, selected, as_of=as_of, jurisdiction=jur)
            if selected is not None
            else None
        )
        base.update(
            {
                "programs": programs,
                "filter_program": program.strip(),
                "filter_q": q.strip(),
                "chapters": chapters,
                "selected_slug": selected.slug if selected else "",
                "detail": detail,
            }
        )
        return _render("navigator.html", base)

    @router.get("/navigator/partial/chapter", response_class=HTMLResponse)
    def partial_navigator_chapter(
        slug: str = Query(..., min_length=1),
        jurisdiction: str = Query("phl"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("caseworker"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        ch = svc._repo.get_chapter_by_slug(slug=slug, as_of=as_of, jurisdiction=jurisdiction)
        if ch is None:
            raise HTTPException(
                status_code=404,
                detail=f"No active chapter '{slug}' in '{jurisdiction}' on {as_of.isoformat()}.",
            )
        detail = _enrich_chapter_detail(svc, ch, as_of=as_of, jurisdiction=jurisdiction)
        return _render(
            "partials/chapter_detail.html",
            {
                "ctx_jurisdiction": jurisdiction,
                "ctx_as_of": as_of.isoformat(),
                "ctx_audience": aud,
                "detail": detail,
            },
        )

    @router.get("/navigator/{path_jurisdiction}/{path_slug}", response_class=HTMLResponse)
    def page_navigator_deeplink(
        path_jurisdiction: str,
        path_slug: str,
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("caseworker"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        return page_navigator(
            jurisdiction=path_jurisdiction,
            as_of=as_of,
            audience=audience,
            program="",
            q="",
            slug=path_slug,
            svc=svc,
        )

    @router.get("/chat", response_class=HTMLResponse)
    def page_chat(
        jurisdiction: str = Query("phl"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("caseworker"),
        q: str = Query(""),
        preset: str = Query("snap_pa_bbce_working_family_3p_fy2027"),
        attach_case: bool = Query(True),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "chat", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        suggestions = svc.suggest_rules(query="", jurisdiction=jur, as_of=as_of)[:6]
        terms = svc.list_terms(jurisdiction=jur, as_of=as_of)[:12]
        vectors = _load_vectors_safe()
        chosen_vec = next((v for v in vectors if v.id == preset), vectors[0] if vectors else None)

        attached_members: list[PersonFact] | None = None
        attached_case: DwellingAndCaseFacts | None = None
        if chosen_vec is not None:
            m_list, c_obj = _vector_to_roster_and_case(chosen_vec)
            attached_members = m_list
            attached_case = clone_case_with_updates(c_obj, jurisdiction=jur, as_of_date=as_of)

        default_q = (
            q.strip()
            or "What is the SNAP maximum monthly allotment and gross income limit for 3 people?"
        )
        chat_req = ChatRequest(
            message=default_q,
            jurisdiction=jur,
            as_of_date=as_of,
            audience=aud,
            members=attached_members if attach_case else None,
            case=attached_case if attach_case else None,
        )
        initial_turn = svc.run_grounded_chat(chat_req)
        base.update(
            {
                "suggestions": suggestions,
                "terms": terms,
                "vectors": vectors,
                "selected_preset": chosen_vec.id if chosen_vec else "",
                "attach_case": attach_case,
                "initial_question": default_q,
                "initial_turn": initial_turn,
                "preset_members": attached_members or [],
                "preset_case": attached_case,
            }
        )
        return _render("chat.html", base)

    @router.post("/chat/turn", response_class=HTMLResponse)
    def partial_chat_turn(
        req: ChatRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        try:
            turn = svc.run_grounded_chat(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return _render(
            "partials/chat_turn.html",
            {
                "turn": turn,
                "ctx_as_of": req.as_of_date.isoformat(),
                "ctx_audience": req.audience,
            },
        )

    @router.get("/rule-map", response_class=HTMLResponse)
    def page_rule_map(
        jurisdiction: str = Query("pa"),
        as_of: date = Query(date(2026, 11, 29)),
        compare_as_of: date = Query(date(2026, 6, 15)),
        audience: str = Query("caseworker"),
        program: str = Query("SNAP"),
        wages_dollars: int = Query(2600, ge=0),
        rent_dollars: int = Query(1100, ge=0),
        household_size: int = Query(3, ge=1, le=RULE_MAP_MAX_HOUSEHOLD_SIZE),
        selected_node: str = Query(""),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "rule_map", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        members: list[PersonFact] = [
            PersonFact(
                person_id="parent",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=wages_dollars * 100,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
            )
        ]
        # Query() already limits the size; clamp again here so the loop bound never comes
        # straight from the address bar, even if the route is called another way.
        member_count = min(max(household_size, 1), RULE_MAP_MAX_HOUSEHOLD_SIZE)
        for idx in range(2, member_count + 1):
            members.append(
                PersonFact(
                    person_id=f"child_{idx - 1}",
                    age=max(2, 11 - idx * 2),
                    parent_ids=["parent"],
                    claimed_as_dependent_by="parent",
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                )
            )
        case = DwellingAndCaseFacts(
            jurisdiction=jur,
            as_of_date=as_of,
            monthly_rent_or_mortgage_cents=rent_dollars * 100,
            has_heating_cooling_or_liheap_gt_20=True,
            is_homeowner_primary_residence=True,
            years_owned_and_occupied=14,
            property_assessed_value_cents=32000000,
            assessment_increase_1yr_bps=6000,
            real_estate_taxes_current_or_in_payment_agreement=True,
            irc_7216_consent_signed=True,
        )
        rm_req = RuleMapRequest(
            program=program,
            jurisdiction=jur,
            as_of_date=as_of,
            compare_as_of_date=compare_as_of,
            members=members,
            case=case,
        )
        rule_map = svc.build_rule_map(rm_req)
        active_node = next(
            (n for n in rule_map.nodes if n.node_id == selected_node),
            rule_map.nodes[-1] if rule_map.nodes else None,
        )
        incoming_ids = (
            [e.from_id for e in rule_map.edges if e.to_id == active_node.node_id]
            if active_node
            else []
        )
        outgoing_ids = (
            [e.to_id for e in rule_map.edges if e.from_id == active_node.node_id]
            if active_node
            else []
        )
        all_programs = sorted(
            {c.program for c in svc._repo.list_chapters(as_of=as_of, jurisdiction=jur)}
        )
        base.update(
            {
                "programs": all_programs,
                "selected_program": program,
                "compare_as_of": compare_as_of.isoformat(),
                "wages_dollars": wages_dollars,
                "rent_dollars": rent_dollars,
                "household_size": household_size,
                "rule_map": rule_map,
                "active_node": active_node,
                "incoming_ids": incoming_ids,
                "outgoing_ids": outgoing_ids,
            }
        )
        return _render("rule_map.html", base)

    @router.get("/screener", response_class=HTMLResponse)
    def page_screener(
        jurisdiction: str = Query(""),
        as_of: date | None = Query(None),
        audience: str = Query("caseworker"),
        preset: str = Query("snap_pa_bbce_working_family_3p_fy2027"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        vectors = _load_vectors_safe()
        chosen_vec = next((v for v in vectors if v.id == preset), vectors[0] if vectors else None)

        if chosen_vec is not None:
            members, case = _vector_to_roster_and_case(chosen_vec)
            eff_jur = jurisdiction.strip() or chosen_vec.jurisdiction
            eff_date = as_of or chosen_vec.as_of_date
            case = clone_case_with_updates(case, jurisdiction=eff_jur, as_of_date=eff_date)
        else:
            eff_jur = jurisdiction.strip() or "pa"
            eff_date = as_of or date(2026, 11, 29)
            members = [
                PersonFact(
                    person_id="p1",
                    age=34,
                    is_primary_applicant=True,
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=260000,
                    monthly_unearned_income_cents=0,
                )
            ]
            case = DwellingAndCaseFacts(
                jurisdiction=eff_jur,
                as_of_date=eff_date,
                monthly_rent_or_mortgage_cents=110000,
                has_heating_cooling_or_liheap_gt_20=True,
                irc_7216_consent_signed=True,
            )

        with svc.parameter_snapshot_scope():
            base = _base_template_context(svc, "screener", eff_jur, eff_date, aud)
            eval_resp = svc.evaluate_household(
                EvaluationRequest(audience=aud, members=members, case=case)
            )

            qc_report = None
            if base["ctx_jurisdiction"] != "pr" and all(
                m.monthly_wages_cents is not None for m in members
            ):
                qc_report = svc.audit_pre_issuance(
                    QCPreIssuanceRequest(
                        members=members,
                        case=case,
                        # No outside wage match or fee check has been entered on this page, so the
                        # report lists those checks as not done instead of inventing their inputs.
                        external_wage_match_cents=None,
                        internet_fee_included_in_shelter_cents=None,
                    )
                )

            phl_compare = None
            if "phl" in base["ctx_chain"] and case.property_assessed_value_cents:
                prior_val = max(10000000, (case.property_assessed_value_cents * 100) // 160)
                phl_compare = svc.compare_phl_property_relief(
                    PhlReliefCompareRequest(
                        case=case,
                        prior_assessed_value_cents=prior_val,
                        members=members,
                    )
                )

        base.update(
            {
                "vectors": vectors,
                "selected_preset": chosen_vec.id if chosen_vec else "",
                "selected_vector": chosen_vec,
                "initial_members": members,
                "initial_case": case,
                "initial_eval": eval_resp,
                "initial_qc": qc_report,
                "initial_phl_compare": phl_compare,
            }
        )
        return _render("screener.html", base)

    @router.get("/cliffs", response_class=HTMLResponse)
    def page_cliffs(
        jurisdiction: str = Query("phl"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("caseworker"),
        preset: str = Query("snap_pa_bbce_working_family_3p_fy2027"),
        max_monthly_dollars: int = Query(5500, ge=1000, le=20000),
        step_dollars: int = Query(250, ge=50, le=2500),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "cliffs", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        vectors = _load_vectors_safe()
        chosen_vec = next((v for v in vectors if v.id == preset), vectors[0] if vectors else None)

        if chosen_vec is not None:
            members, case = _vector_to_roster_and_case(chosen_vec)
            case = clone_case_with_updates(case, jurisdiction=jur, as_of_date=as_of)
        else:
            members = [
                PersonFact(
                    person_id="p1",
                    age=34,
                    is_primary_applicant=True,
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=260000,
                    monthly_unearned_income_cents=0,
                )
            ]
            case = DwellingAndCaseFacts(
                jurisdiction=jur,
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=110000,
                has_heating_cooling_or_liheap_gt_20=True,
                irc_7216_consent_signed=True,
            )

        schedule = svc.analyze_joint_cliffs(
            JointCliffRequest(
                members=members,
                case=case,
                max_monthly_wages_cents=max_monthly_dollars * 100,
                coarse_step_cents=step_dollars * 100,
            )
        )
        base.update(
            {
                "vectors": vectors,
                "selected_preset": chosen_vec.id if chosen_vec else "",
                "max_monthly_dollars": max_monthly_dollars,
                "step_dollars": step_dollars,
                "schedule": schedule,
            }
        )
        return _render("cliffs.html", base)

    @router.get("/notices", response_class=HTMLResponse)
    def page_notices(
        jurisdiction: str = Query("phl"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("public"),
        preset: str = Query("snap_pa_bbce_working_family_3p_fy2027"),
        program: str = Query("SNAP"),
        lang: str = Query("en"),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "notices", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        vectors = _load_vectors_safe()
        chosen_vec = next((v for v in vectors if v.id == preset), vectors[0] if vectors else None)

        if chosen_vec is not None:
            members, case = _vector_to_roster_and_case(chosen_vec)
            case = clone_case_with_updates(case, jurisdiction=jur, as_of_date=as_of)
        else:
            members = [
                PersonFact(
                    person_id="p1",
                    age=34,
                    is_primary_applicant=True,
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=260000,
                    monthly_unearned_income_cents=0,
                )
            ]
            case = DwellingAndCaseFacts(
                jurisdiction=jur,
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=110000,
                has_heating_cooling_or_liheap_gt_20=True,
                irc_7216_consent_signed=True,
            )

        ev = svc._evaluator.evaluate_all(members, case)
        available_programs = [r.program for r in ev.results]
        eff_prog = program if program in available_programs else "SNAP"

        eff_lang = lang if lang in {"en", "es", "bilingual"} else "en"
        notice = svc.generate_notice(
            NoticeGenerationRequest(
                program=eff_prog,
                members=members,
                case=case,
                enforce_lint_gate=True,
                language=eff_lang,  # type: ignore[arg-type]
            )
        )
        base.update(
            {
                "vectors": vectors,
                "selected_preset": chosen_vec.id if chosen_vec else "",
                "available_programs": available_programs,
                "selected_program": eff_prog,
                "selected_lang": eff_lang,
                "notice": notice,
            }
        )
        return _render("notices.html", base)

    @router.get("/studio", response_class=HTMLResponse)
    def page_studio(
        jurisdiction: str = Query("pa"),
        as_of: date = Query(date(2026, 11, 29)),
        audience: str = Query("policy_editor"),
        slug: str = Query(""),
        svc: PolicyService = Depends(service_provider),
    ) -> HTMLResponse:
        aud = _normalize_audience(audience)
        base = _base_template_context(svc, "studio", jurisdiction, as_of, aud)
        jur = str(base["ctx_jurisdiction"])
        chapters = svc._repo.list_chapters(as_of=as_of, jurisdiction=jur)
        own_or_all = [c for c in chapters if c.jurisdiction_code == jur] or chapters

        target: PolicyChapterRecord | None = None
        if slug.strip():
            target = svc._repo.get_chapter_by_slug(
                slug=slug.strip(), as_of=as_of, jurisdiction=jur
            )
        if target is None and own_or_all:
            target = own_or_all[0]

        detail = (
            _enrich_chapter_detail(svc, target, as_of=as_of, jurisdiction=jur)
            if target is not None
            else None
        )
        window_audit = svc.audit_windows(as_of_date=as_of, warn_within_days=60)
        base.update(
            {
                "chapters": chapters,
                "selected_chapter": target,
                "detail": detail,
                "window_audit": window_audit,
            }
        )
        return _render("studio.html", base)


    register_web_intake_and_staff_routes(router, service_provider, _render, env)
    return router

__all__ = [
    "_CANDIDATE_PROBE_DATES",
    "_REPO_ROOT",
    "_TEMPLATES_DIR",
    "_VALID_AUDIENCES",
    "_VECTORS_PATH",
    "_base_template_context",
    "_build_document_scenario",
    "_build_jinja_env",
    "_enrich_chapter_detail",
    "_fmt_cents_usd",
    "_fmt_param_value",
    "_is_clerk_oidc_configured",
    "_is_https_request",
    "_is_walkthrough_auth_enabled",
    "_load_vectors_safe",
    "_normalize_audience",
    "_preview_document_without_mutating_ledger",
    "_sanitize_next_path",
    "_set_oidc_session_cookie",
    "_sha256_hex",
    "_to_json_script",
    "_try_resolve_browser_principal",
    "_vector_to_roster_and_case",
    "create_web_router",
]
