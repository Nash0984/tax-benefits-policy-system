from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal, cast

from fastapi.encoders import jsonable_encoder

from policy_system.persistence.repository import (
    ParameterRecord,
    PolicyChapterRecord,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.quality_control.pre_issuance import PayFrequency, convert_pay_to_monthly_cents
from policy_system.rules.household_units import PersonFact
from policy_system.settings import PolicySystemSettings, load_settings
from policy_system.verification.prover import (
    clone_case_with_updates,
    clone_person_with_updates,
)
from policy_system.verification.z3_session import (
    Z3ProofVerificationResult,
    Z3SessionTurnResult,
    verify_response_against_z3_proof,
)

if TYPE_CHECKING:
    from policy_system.interfaces.http_api import (
        AudienceLens,
        HumanCenteredEvaluationResponse,
        PolicyService,
    )
else:
    AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]


from policy_system.interfaces.chat_llm_clients import (
    EXTERNAL_PROVIDERS,
    MCP_CHAT_TOOLS_SPEC,
    AnthropicToolClient,
    GeminiToolClient,
    LLMClientProtocol,
    OpenAIToolClient,
    _HttpLLMClientBase,
    configured_provider_options,
    discover_env_llm_client,
    enforce_no_ssn,
    extract_quote_attested_numbers,
    verify_answer_entailment,
)
from policy_system.interfaces.chat_models import (
    _CITE_TAG_PATTERN,
    _DOLLAR_PATTERN,
    _FUNCTION_WORDS,
    _PERCENT_PATTERN,
    _SSN_PATTERN,
    ChatMessage,
    ChatProviderStatus,
    ChatRequest,
    ChatToolTrace,
    ChatTurnResponse,
    CitedSourceItem,
    EntailmentCheckResult,
    RuleMapEdge,
    RuleMapNode,
    RuleMapRequest,
    RuleMapResponse,
    RuleStepTrace,
    RuleSuggestionItem,
    TermHelpItem,
    _authority_tier_label,
    _build_corpus_index,
    _chapter_corpus_text,
    _fmt_cents,
    _fmt_cents_two_dec,
    _normalize_stem,
    _parse_dollar_to_cents,
    _short_citation_badge,
    _stem_in_corpus,
    _stem_matches_chapter,
    _tokenize_content_stems,
    detect_unanswered_clauses,
    find_nearest_background_chapters,
    rank_chapters_over_stored_rules,
)
from policy_system.interfaces.chat_rule_map import ChatRuleMapMixin


class GroundedPolicyChatOrchestrator(ChatRuleMapMixin):
    """
    Executes multi-step MCP tool retrieval + deterministic household evaluation
    and enforces post-generation primary-source quote + symbolic entailment checks.
    """

    def __init__(
        self,
        service: PolicyService,
        llm_client: LLMClientProtocol | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        self._svc = service
        self._repo = service._repo
        self._explicit_llm = llm_client
        self._settings = settings or load_settings()

    def _active_llm(self) -> LLMClientProtocol | None:
        """Only a client handed to the service; no provider is picked up from the environment."""
        return self._explicit_llm

    def _selected_llm(self, req: ChatRequest) -> LLMClientProtocol | None:
        if req.provider == "none":
            return self._active_llm()
        return discover_env_llm_client(
            provider=req.provider,
            settings=self._settings,
            model=req.model,
        )

    def resolve_selected_llm(self, req: ChatRequest) -> LLMClientProtocol | None:
        """Resolves only the named provider and requires per-request consent for an outside one."""
        if req.provider in EXTERNAL_PROVIDERS and not req.external_provider_consent:
            raise ValueError(
                "EXTERNAL_PROVIDER_CONSENT_REQUIRED: Confirm before this outside AI company "
                "receives your question, conversation history, or attached household results."
            )
        llm = self._selected_llm(req)
        if (
            llm is not None
            and llm.provider_name in EXTERNAL_PROVIDERS
            and not req.external_provider_consent
        ):
            raise ValueError(
                "EXTERNAL_PROVIDER_CONSENT_REQUIRED: Confirm before this outside AI company "
                "receives your question, conversation history, or attached household results."
            )
        if req.require_llm and llm is None:
            raise RuntimeError(
                "LLM_PROVIDER_UNCONFIGURED: Select a configured model provider to require "
                "model-assisted answers."
            )
        return llm

    def provider_status(self) -> ChatProviderStatus:
        providers = configured_provider_options(self._settings)
        llm = self._active_llm()
        return ChatProviderStatus(
            llm_configured=llm is not None or any(item.available for item in providers),
            active_provider=llm.provider_name if llm else None,
            active_model=llm.model_name if llm else None,
            default_claude_model=self._settings.default_claude_model,
            providers=providers,
        )

    def suggest_rules(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
    ) -> list[RuleSuggestionItem]:
        q = query.strip()
        if len(q) < 2:
            chapters = self._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)[:4]
        else:
            chapters, _ = rank_chapters_over_stored_rules(
                repo=self._repo,
                query=q,
                as_of=as_of,
                jurisdiction=jurisdiction,
                limit=4,
            )
        return [
            RuleSuggestionItem(
                slug=ch.slug,
                program=ch.program,
                jurisdiction_code=ch.jurisdiction_code,
                citation=ch.citation,
                short_badge=_short_citation_badge(ch.citation),
                title=ch.title,
            )
            for ch in chapters
        ]

    def list_terms(self, jurisdiction: str, as_of: date) -> list[TermHelpItem]:
        chapters = self._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)
        by_prog = {c.program: c for c in chapters}
        terms: list[TermHelpItem] = []
        mapping = [
            ("BBCE", "SNAP", "Broad-Based Categorical Eligibility"),
            ("excess shelter deduction", "SNAP", "SNAP Excess Shelter Deduction"),
            ("MAGI", "Medicaid", "Modified Adjusted Gross Income"),
            ("IRC 7216", "VITA", "Taxpayer Consent Firewall (26 U.S.C. sec. 7216)"),
            ("refund shield", "Cross Program", "12-Month Tax Refund Exclusion (26 U.S.C. sec. 6409)"),
        ]
        for key, prog, label in mapping:
            ch = by_prog.get(prog)
            if ch is not None:
                terms.append(
                    TermHelpItem(
                        term=key,
                        title=label,
                        plain_definition=ch.public_summary,
                        citation=ch.citation,
                        slug=ch.slug,
                    )
                )
        return terms

    def _build_source_item(
        self,
        ch: PolicyChapterRecord,
        as_of: date,
        compare_as_of: date | None,
        is_background: bool = False,
    ) -> CitedSourceItem:
        params = self._repo.list_chapter_parameters(chapter_id=ch.chapter_id, as_of=as_of)
        prior_params: list[ParameterRecord] = []
        if compare_as_of is not None:
            prior_ch = self._repo.get_chapter_by_slug(
                slug=ch.slug,
                as_of=compare_as_of,
                jurisdiction=ch.jurisdiction_code,
            )
            if prior_ch is not None:
                prior_params = self._repo.list_chapter_parameters(
                    chapter_id=prior_ch.chapter_id,
                    as_of=compare_as_of,
                )
        params_ok = all(verify_parameter_against_quote(p)[0] for p in params)
        has_verbatim = bool(ch.verbatim_authority and len(ch.verbatim_authority.strip()) >= 20)
        quote_ok = has_verbatim and params_ok
        return CitedSourceItem(
            slug=ch.slug,
            program=ch.program,
            jurisdiction_code=ch.jurisdiction_code,
            authority_label=_authority_tier_label(ch.jurisdiction_code),
            citation=ch.citation,
            short_badge=_short_citation_badge(ch.citation),
            title=ch.title,
            effective_from=ch.effective_from,
            effective_to=ch.effective_to,
            verbatim_authority=ch.verbatim_authority,
            verbatim_sha256=compute_sha256_hex(ch.verbatim_authority),
            public_summary=ch.public_summary,
            practitioner_guide=ch.practitioner_guide,
            source_url=ch.source_url,
            quote_check_passed=quote_ok,
            parameters=params,
            prior_parameters=prior_params,
            is_background_only=is_background,
        )

    def run_turn(self, req: ChatRequest) -> ChatTurnResponse:
        enforce_no_ssn(req.message)
        for h in req.history:
            enforce_no_ssn(h.content)

        llm = self.resolve_selected_llm(req)

        compare_dt = req.compare_as_of_date or (
            date(2025, 11, 15) if req.as_of_date >= date(2026, 10, 1) else date(2026, 11, 29)
        )
        tool_traces: list[ChatToolTrace] = []
        retrieved_chapters: dict[str, PolicyChapterRecord] = {}
        collected_params: list[ParameterRecord] = []
        collected_param_ids: set[str] = set()
        verbatim_passages: list[str] = []
        eval_resp: HumanCenteredEvaluationResponse | None = None
        rule_steps: list[RuleStepTrace] = []
        z3_turn_result: Z3SessionTurnResult | None = None

        case_derived_cents: set[int] = {0}
        case_derived_pcts: set[str] = set()

        def _collect_user_numbers(txt: str) -> None:
            for m in _DOLLAR_PATTERN.finditer(txt):
                case_derived_cents.add(_parse_dollar_to_cents(m.group(1)))
            for m in _PERCENT_PATTERN.finditer(txt):
                case_derived_pcts.add(f"{float(m.group(1)):g}%")
                case_derived_pcts.add(f"{m.group(1)}%")

        _collect_user_numbers(req.message)

        def _register_chapter(ch: PolicyChapterRecord) -> None:
            retrieved_chapters[ch.slug] = ch
            verbatim_passages.append(ch.verbatim_authority)
            for p in self._repo.list_chapter_parameters(ch.chapter_id, req.as_of_date):
                if p.param_id not in collected_param_ids:
                    collected_param_ids.add(p.param_id)
                    collected_params.append(p)
            if compare_dt:
                prior_ch = self._repo.get_chapter_by_slug(ch.slug, compare_dt, ch.jurisdiction_code)
                if prior_ch is not None:
                    verbatim_passages.append(prior_ch.verbatim_authority)
                    for p in self._repo.list_chapter_parameters(prior_ch.chapter_id, compare_dt):
                        if p.param_id not in collected_param_ids:
                            collected_param_ids.add(p.param_id)
                            collected_params.append(p)

        def _all_active_params_quote_valid() -> bool:
            for ch in self._repo.list_chapters(as_of=req.as_of_date, jurisdiction=req.jurisdiction):
                for p in self._repo.list_chapter_parameters(ch.chapter_id, req.as_of_date):
                    if not verify_parameter_against_quote(p)[0]:
                        return False
            return True

        def _run_attached_evaluation(extra_wages_cents: int = 0) -> dict[str, Any]:
            nonlocal eval_resp
            if not req.members or req.case is None:
                return {"status": "NO_CASE_ATTACHED"}
            from policy_system.interfaces.http_api import EvaluationRequest

            adj_members: list[PersonFact] = []
            for idx, m in enumerate(req.members):
                if idx == 0 and extra_wages_cents and m.monthly_wages_cents is not None:
                    adj_members.append(
                        clone_person_with_updates(
                            m, monthly_wages_cents=m.monthly_wages_cents + extra_wages_cents
                        )
                    )
                else:
                    adj_members.append(m)
            adj_case = clone_case_with_updates(
                req.case, jurisdiction=req.jurisdiction, as_of_date=req.as_of_date
            )
            ev_out = self._svc.evaluate_household(
                EvaluationRequest(audience="caseworker", members=adj_members, case=adj_case)
            )
            if extra_wages_cents == 0:
                eval_resp = ev_out
                nonlocal z3_turn_result
                sess_id = req.session_id or "chat_oneshot"
                existing_sess = self._svc.z3_sessions.get_session(sess_id)
                if req.session_id and existing_sess is None:
                    existing_sess = self._svc.z3_sessions.create_session(
                        agency_id="aps-policy-core",
                        members=adj_members,
                        case=adj_case,
                        session_id=req.session_id,
                    )
                z3_turn_result = self._svc.z3_sessions.evaluate_snapshot(
                    session_id=sess_id,
                    turn_count=(existing_sess.turn_count + 1) if existing_sess else 1,
                    agency_id="aps-policy-core",
                    members=adj_members,
                    case=adj_case,
                )

            if _all_active_params_quote_valid():
                case_derived_cents.add(ev_out.combined_monthly_support_cents)
                case_derived_cents.add(ev_out.combined_annual_tax_credits_cents)
                if ev_out.snap_cliff_proof:
                    cp = ev_out.snap_cliff_proof
                    if cp.current_monthly_wages_cents is not None:
                        case_derived_cents.add(cp.current_monthly_wages_cents)
                    if cp.max_safe_additional_wages_cents is not None:
                        case_derived_cents.add(cp.max_safe_additional_wages_cents)
                        case_derived_cents.add((cp.max_safe_additional_wages_cents // 100) * 100)
                    if cp.cliff_trigger_monthly_wages_cents is not None:
                        case_derived_cents.add(cp.cliff_trigger_monthly_wages_cents)
                        case_derived_cents.add((cp.cliff_trigger_monthly_wages_cents // 100) * 100)

            for card in ev_out.program_cards:
                for w in card.worksheet:
                    if _all_active_params_quote_valid():
                        case_derived_cents.add(w.amount_cents)
                        if w.amount_cents % 100 != 0:
                            case_derived_cents.add((w.amount_cents // 100) * 100)
                    if extra_wages_cents == 0:
                        rule_steps.append(
                            RuleStepTrace(
                                program=card.program,
                                step=w.step,
                                label=w.label,
                                display_value=_fmt_cents_two_dec(w.amount_cents),
                                amount_cents=w.amount_cents,
                                citation=w.citation,
                            )
                        )
            for ch in self._repo.list_chapters(as_of=req.as_of_date, jurisdiction=req.jurisdiction):
                if req.program is None or ch.program == req.program:
                    if len(retrieved_chapters) < 4:
                        _register_chapter(ch)
            encoded_ev: dict[str, Any] = jsonable_encoder(ev_out)
            return encoded_ev

        # 1. Corpus-indexed rule search over stored chapters and source quotes (no keyword lists)
        ranked_hits, uncovered_stems = rank_chapters_over_stored_rules(
            repo=self._repo,
            query=req.message,
            as_of=req.as_of_date,
            jurisdiction=req.jurisdiction,
            program=req.program,
            limit=5,
        )
        unanswered = detect_unanswered_clauses(
            self._repo,
            req.message,
            req.as_of_date,
            req.jurisdiction,
        )

        # Single-clause question with out-of-corpus subject terms fails closed
        if not unanswered and uncovered_stems:
            initial_hits: list[PolicyChapterRecord] = []
        else:
            initial_hits = ranked_hits

        for ch in initial_hits:
            _register_chapter(ch)

        tool_traces.append(
            ChatToolTrace(
                tool_name="search_living_policy_manual",
                arguments={
                    "query": req.message,
                    "jurisdiction": req.jurisdiction,
                    "as_of_date": req.as_of_date.isoformat(),
                },
                result_summary=f"Matched {len(initial_hits)} verified chapter(s)",
            )
        )

        if req.members and req.case is not None:
            _run_attached_evaluation(0)
            tool_traces.append(
                ChatToolTrace(
                    tool_name="evaluate_household_programs",
                    arguments={"jurisdiction": req.jurisdiction, "member_count": len(req.members)},
                    result_summary=(
                        f"Evaluated {len(eval_resp.program_cards)} programs "
                        f"({len(rule_steps)} worksheet steps)"
                        if eval_resp
                        else "No case attached"
                    ),
                )
            )

        is_covered_case_turn = bool(eval_resp is not None and not uncovered_stems)
        if not initial_hits and not is_covered_case_turn:
            nearest = find_nearest_background_chapters(
                self._repo, req.message, req.as_of_date, req.jurisdiction
            )
            bg_items = [
                self._build_source_item(c, req.as_of_date, compare_dt, is_background=True)
                for c in nearest
            ]
            msg = (
                f"I can't find a verified rule that answers this for '{req.jurisdiction.upper()}' "
                f"as of {req.as_of_date.isoformat()}. Neither the federal baseline nor your "
                "jurisdiction's manual on file covers this topic directly, so check with policy "
                "staff before deciding."
            )
            audit_id = self._repo.record_audit_event(
                workflow_role="mcp_client",
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                as_of_recorded=datetime.now(UTC),
                input_payload={"message": req.message, "status": "NO_VERIFIED_AUTHORITY"},
                decision_output={"status": "NO_VERIFIED_AUTHORITY"},
                citations_used=[],
            )
            return ChatTurnResponse(
                status="NO_VERIFIED_AUTHORITY",
                synthesis_mode="LLM_MCP_VERIFIED" if llm else "DETERMINISTIC_RULES_ONLY",
                llm_provider=llm.provider_name if llm else None,
                status_line="Searched manual | 0 governing rules found | failed closed",
                answer_paragraphs=[msg],
                answer_plain_text=msg,
                sources=[],
                nearest_background_sources=bg_items,
                unanswered_parts=unanswered,
                rule_steps=rule_steps,
                evaluation=eval_resp,
                tool_traces=tool_traces,
                entailment_check=EntailmentCheckResult(
                    passed=True,
                    notes=["Fail-closed guardrail triggered: no unverified rule claims emitted."],
                ),
                audit_event_id=audit_id,
            )

        def _execute_mcp_tool(name: str, args: dict[str, Any]) -> Any:
            if name == "search_living_policy_manual":
                q = str(args.get("query") or req.message)
                jur = str(args.get("jurisdiction") or req.jurisdiction)
                raw_dt = str(args.get("as_of_date") or req.as_of_date.isoformat())
                if jur != req.jurisdiction or raw_dt != req.as_of_date.isoformat():
                    return {
                        "error": "Search scope is fixed to the jurisdiction and date selected by "
                        "the user."
                    }
                dt_val = date.fromisoformat(raw_dt)
                prog = args.get("program")
                if req.program is not None and prog is not None and prog != req.program:
                    return {"error": "Search scope is fixed to the program selected by the user."}
                hits, _ = rank_chapters_over_stored_rules(
                    repo=self._repo,
                    query=q,
                    as_of=dt_val,
                    jurisdiction=jur,
                    program=str(prog) if prog else None,
                    limit=4,
                )
                for c in hits:
                    _register_chapter(c)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={
                            "query": q,
                            "jurisdiction": jur,
                            "as_of_date": dt_val.isoformat(),
                        },
                        result_summary=f"Returned {len(hits)} chapter(s)",
                    )
                )
                return jsonable_encoder(hits)

            if name == "read_policy_chapter":
                jur = str(args.get("jurisdiction") or req.jurisdiction)
                slug = str(args.get("slug") or "")
                raw_dt = str(args.get("as_of_date") or req.as_of_date.isoformat())
                if jur != req.jurisdiction or raw_dt != req.as_of_date.isoformat():
                    return {
                        "error": "Chapter scope is fixed to the jurisdiction and date selected by "
                        "the user."
                    }
                dt_val = date.fromisoformat(raw_dt)
                ch = self._repo.get_chapter_by_slug(slug=slug, as_of=dt_val, jurisdiction=jur)
                if ch is None:
                    return {"status": "NO_VERIFIED_AUTHORITY"}
                _register_chapter(ch)
                params = self._repo.list_chapter_parameters(ch.chapter_id, dt_val)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={"slug": slug, "jurisdiction": jur},
                        result_summary=f"Loaded {ch.citation} ({len(params)} parameter rows)",
                    )
                )
                return {
                    "chapter": jsonable_encoder(ch),
                    "parameters": jsonable_encoder(params),
                }

            if name == "evaluate_household_programs":
                extra = int(args.get("additional_monthly_wages_cents") or 0)
                res = _run_attached_evaluation(extra)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={"additional_monthly_wages_cents": extra},
                        result_summary="Executed deterministic 14-program + formal evaluation",
                    )
                )
                return res

            if name == "convert_pay_to_monthly_cents":
                raw_c = int(args.get("raw_pay_cents") or 0)
                freq = cast(PayFrequency, args.get("frequency", "biweekly"))
                conv = convert_pay_to_monthly_cents(raw_c, freq)
                case_derived_cents.add(conv.raw_pay_cents)
                case_derived_cents.add(conv.monthly_converted_cents)
                tool_traces.append(
                    ChatToolTrace(
                        tool_name=name,
                        arguments={"raw_pay_cents": raw_c, "frequency": freq},
                        result_summary=(
                            f"Converted to {_fmt_cents_two_dec(conv.monthly_converted_cents)}/mo"
                        ),
                    )
                )
                return jsonable_encoder(conv)

            return {"error": f"Unknown tool: {name}"}

        ordered_chapters: list[PolicyChapterRecord] = list(initial_hits)
        seen_slugs = {c.slug for c in ordered_chapters}
        for slug, ch in retrieved_chapters.items():
            if slug not in seen_slugs:
                ordered_chapters.append(ch)
                seen_slugs.add(slug)

        source_items = [
            self._build_source_item(ch, req.as_of_date, compare_dt, is_background=False)
            for ch in ordered_chapters[:5]
        ]
        authorized_slugs = {s.slug for s in source_items}

        det_paragraphs = self._compose_deterministic_paragraphs(
            req=req,
            sources=source_items,
            eval_resp=eval_resp,
            unanswered_parts=unanswered,
        )

        if llm is not None:
            context_bundle = {
                "jurisdiction": req.jurisdiction,
                "as_of_date": req.as_of_date.isoformat(),
                "audience": req.audience,
                "verified_chapters": jsonable_encoder(source_items),
                "household_evaluation_summary": (
                    {
                        "headline_summary": eval_resp.headline_summary,
                        "combined_monthly_support": _fmt_cents_two_dec(
                            eval_resp.combined_monthly_support_cents
                        ),
                        "combined_annual_tax_credits": _fmt_cents_two_dec(
                            eval_resp.combined_annual_tax_credits_cents
                        ),
                        "snap_cliff_proof": jsonable_encoder(eval_resp.snap_cliff_proof),
                        "snap_z3_proof": jsonable_encoder(eval_resp.snap_z3_proof),
                        "eligible_or_active_programs": [
                            {
                                "program": c.program,
                                "status": c.status,
                                "monthly": c.monthly_display,
                                "annual": c.annual_display,
                                "explanation": c.explanation,
                                "worksheet": jsonable_encoder(c.worksheet),
                            }
                            for c in eval_resp.program_cards
                        ],
                    }
                    if eval_resp is not None
                    else None
                ),
                "unanswered_clauses_to_decline": unanswered,
            }
            sys_prompt = (
                "You are a grounded public-benefits and VITA tax policy navigator. "
                "STRICT RULES:\n"
                "1. Never calculate arithmetic yourself; use ONLY exact dollar amounts and "
                "percentages attested in primary-source quotes and tool outputs.\n"
                "2. Cite supporting chapters inline at the end of sentences using [cite:SLUG] "
                "where SLUG is one of the verified chapter slugs.\n"
                "3. If a sub-question is listed in unanswered_clauses_to_decline or lacks a "
                "verified rule, state plainly that no stored rule covers that part and do not "
                "guess.\n"
                "4. Write concise, plain, direct paragraphs with no marketing language and no "
                "em dashes."
            )
            llm_messages = [
                *[{"role": m.role, "content": m.content} for m in req.history[-6:]],
                {
                    "role": "user",
                    "content": (
                        f"User question: {req.message}\n\n"
                        f"Verified ground-truth context JSON:\n{json.dumps(context_bundle)}"
                    ),
                },
            ]
            raw_llm_text = llm.run_with_tools(
                system_prompt=sys_prompt,
                messages=llm_messages,
                tools_spec=MCP_CHAT_TOOLS_SPEC,
                tool_executor=_execute_mcp_tool,
            )
            for slug, ch in retrieved_chapters.items():
                if slug not in authorized_slugs:
                    new_item = self._build_source_item(
                        ch, req.as_of_date, compare_dt, is_background=False
                    )
                    source_items.append(new_item)
                    authorized_slugs.add(slug)

            if not raw_llm_text.strip():
                no_answer = (
                    "No answer is shown because the selected model returned no sentence "
                    "that could be checked against the available source or calculation evidence."
                )
                audit_id = self._repo.record_audit_event(
                    workflow_role="mcp_client",
                    jurisdiction=req.jurisdiction,
                    as_of_date=req.as_of_date,
                    as_of_recorded=datetime.now(UTC),
                    input_payload={"message": req.message},
                    decision_output={"status": "NO_VERIFIED_AUTHORITY", "model_answer": "empty"},
                    citations_used=[source.citation for source in source_items],
                )
                return ChatTurnResponse(
                    status="NO_VERIFIED_AUTHORITY",
                    synthesis_mode="LLM_MCP_VERIFIED",
                    llm_provider=llm.provider_name,
                    status_line="No supported model answer | nothing shown as advice",
                    answer_paragraphs=[no_answer],
                    answer_plain_text=no_answer,
                    sources=source_items,
                    unanswered_parts=unanswered,
                    rule_steps=rule_steps,
                    evaluation=eval_resp,
                    tool_traces=tool_traces,
                    entailment_check=EntailmentCheckResult(
                        passed=True,
                        notes=["No model-written answer was accepted or shown."],
                    ),
                    audit_event_id=audit_id,
                )
            entailment = verify_answer_entailment(
                answer_text=raw_llm_text,
                authorized_cents=case_derived_cents,
                authorized_pct_strs=case_derived_pcts,
                authorized_slugs=authorized_slugs,
                parameters=collected_params,
                verbatim_texts=verbatim_passages,
            )
            if not entailment.passed:
                audit_id = self._repo.record_audit_event(
                    workflow_role="mcp_client",
                    jurisdiction=req.jurisdiction,
                    as_of_date=req.as_of_date,
                    as_of_recorded=datetime.now(UTC),
                    input_payload={"message": req.message},
                    decision_output={
                        "status": "ENTAILMENT_FAILED",
                        "unverified_figures": entailment.unverified_figures,
                        "unverified_citations": entailment.unverified_citations,
                        "quote_failed_parameters": entailment.quote_failed_parameters,
                    },
                    citations_used=[s.citation for s in source_items],
                )
                blocked_items = (
                    entailment.unverified_figures
                    + entailment.unverified_citations
                    + entailment.quote_failed_parameters
                )
                return ChatTurnResponse(
                    status="ENTAILMENT_FAILED",
                    synthesis_mode="LLM_MCP_VERIFIED",
                    llm_provider=llm.provider_name,
                    status_line=(
                        "Entailment check blocked unverified claim "
                        f"({', '.join(blocked_items[:3])})"
                    ),
                    answer_paragraphs=[],
                    answer_plain_text="",
                    sources=source_items,
                    unanswered_parts=unanswered,
                    rule_steps=rule_steps,
                    evaluation=eval_resp,
                    tool_traces=tool_traces,
                    entailment_check=entailment,
                    audit_event_id=audit_id,
                )

            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw_llm_text) if p.strip()]
            plain = _CITE_TAG_PATTERN.sub("", "\n\n".join(paragraphs)).strip()
            z3_proof_chk: Z3ProofVerificationResult | None = None
            if z3_turn_result is not None:
                z3_proof_chk = verify_response_against_z3_proof(plain, z3_turn_result)
                if not z3_proof_chk.passed:
                    audit_id = self._repo.record_audit_event(
                        workflow_role="mcp_client",
                        jurisdiction=req.jurisdiction,
                        as_of_date=req.as_of_date,
                        as_of_recorded=datetime.now(UTC),
                        input_payload={"message": req.message},
                        decision_output={
                            "status": "ENTAILMENT_FAILED",
                            "z3_proof_violations": z3_proof_chk.violations,
                        },
                        citations_used=[s.citation for s in source_items],
                    )
                    return ChatTurnResponse(
                        status="ENTAILMENT_FAILED",
                        synthesis_mode="LLM_MCP_VERIFIED",
                        llm_provider=llm.provider_name,
                        status_line=(
                            "Z3 proof verification blocked contradicted eligibility claim "
                            f"({'; '.join(z3_proof_chk.violations[:2])})"
                        ),
                        answer_paragraphs=[],
                        answer_plain_text="",
                        sources=source_items,
                        unanswered_parts=unanswered,
                        rule_steps=rule_steps,
                        evaluation=eval_resp,
                        tool_traces=tool_traces,
                        entailment_check=entailment,
                        z3_session_id=z3_turn_result.session_id,
                        remaining_unknowns=z3_turn_result.remaining_unknowns,
                        z3_proof_verification=z3_proof_chk,
                        audit_event_id=audit_id,
                    )
            audit_id = self._repo.record_audit_event(
                workflow_role="mcp_client",
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                as_of_recorded=datetime.now(UTC),
                input_payload={"message": req.message},
                decision_output={"status": "VERIFIED", "synthesis_mode": "LLM_MCP_VERIFIED"},
                citations_used=[s.citation for s in source_items],
            )
            return ChatTurnResponse(
                status="VERIFIED",
                synthesis_mode="LLM_MCP_VERIFIED",
                llm_provider=llm.provider_name,
                status_line=(
                    f"{'Read household case | ' if eval_resp else ''}"
                    f"matched {len(source_items)} rule(s) | "
                    f"quote-verified {len(entailment.checked_figures)} figure(s)"
                ),
                answer_paragraphs=paragraphs,
                answer_plain_text=plain,
                sources=source_items,
                unanswered_parts=unanswered,
                rule_steps=rule_steps,
                evaluation=eval_resp,
                tool_traces=tool_traces,
                entailment_check=entailment,
                z3_session_id=z3_turn_result.session_id if z3_turn_result else req.session_id,
                remaining_unknowns=z3_turn_result.remaining_unknowns if z3_turn_result else [],
                z3_proof_verification=z3_proof_chk,
                audit_event_id=audit_id,
            )

        det_joined = "\n\n".join(det_paragraphs)
        entailment = verify_answer_entailment(
            answer_text=det_joined,
            authorized_cents=case_derived_cents,
            authorized_pct_strs=case_derived_pcts,
            authorized_slugs=authorized_slugs,
            parameters=collected_params,
            verbatim_texts=verbatim_passages,
        )
        if not entailment.passed:
            audit_id = self._repo.record_audit_event(
                workflow_role="mcp_client",
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                as_of_recorded=datetime.now(UTC),
                input_payload={"message": req.message},
                decision_output={
                    "status": "ENTAILMENT_FAILED",
                    "unverified_figures": entailment.unverified_figures,
                    "quote_failed_parameters": entailment.quote_failed_parameters,
                },
                citations_used=[s.citation for s in source_items],
            )
            return ChatTurnResponse(
                status="ENTAILMENT_FAILED",
                synthesis_mode="DETERMINISTIC_RULES_ONLY",
                llm_provider=None,
                status_line="Entailment check blocked unverified summary figure",
                answer_paragraphs=[],
                answer_plain_text="",
                sources=source_items,
                unanswered_parts=unanswered,
                rule_steps=rule_steps,
                evaluation=eval_resp,
                tool_traces=tool_traces,
                entailment_check=entailment,
                audit_event_id=audit_id,
            )

        plain = _CITE_TAG_PATTERN.sub("", det_joined).strip()
        det_z3_chk = (
            verify_response_against_z3_proof(plain, z3_turn_result)
            if z3_turn_result is not None
            else None
        )
        audit_id = self._repo.record_audit_event(
            workflow_role="mcp_client",
            jurisdiction=req.jurisdiction,
            as_of_date=req.as_of_date,
            as_of_recorded=datetime.now(UTC),
            input_payload={"message": req.message},
            decision_output={"status": "VERIFIED", "synthesis_mode": "DETERMINISTIC_RULES_ONLY"},
            citations_used=[s.citation for s in source_items],
        )
        return ChatTurnResponse(
            status="VERIFIED",
            synthesis_mode="DETERMINISTIC_RULES_ONLY",
            llm_provider=None,
            status_line=(
                f"{'Evaluated household case | ' if eval_resp else ''}"
                f"matched {len(source_items)} rule(s) | quote-checked rules & manual"
            ),
            answer_paragraphs=det_paragraphs,
            answer_plain_text=plain,
            sources=source_items,
            unanswered_parts=unanswered,
            rule_steps=rule_steps,
            evaluation=eval_resp,
            tool_traces=tool_traces,
            entailment_check=entailment,
            z3_session_id=z3_turn_result.session_id if z3_turn_result else req.session_id,
            remaining_unknowns=z3_turn_result.remaining_unknowns if z3_turn_result else [],
            z3_proof_verification=det_z3_chk,
            audit_event_id=audit_id,
        )

    def _compose_deterministic_paragraphs(
        self,
        req: ChatRequest,
        sources: list[CitedSourceItem],
        eval_resp: HumanCenteredEvaluationResponse | None,
        unanswered_parts: list[str],
    ) -> list[str]:
        paras: list[str] = []
        q_stems = set(_tokenize_content_stems(req.message))

        if eval_resp is not None:
            snap_card = next((c for c in eval_resp.program_cards if c.program == "SNAP"), None)
            cite_suffix = f" [cite:{sources[0].slug}]" if sources else ""
            cliff_query = bool(q_stems & {"cliff", "ineligible", "raise", "increas", "stop"})
            if cliff_query and eval_resp.snap_cliff_proof:
                cp = eval_resp.snap_cliff_proof
                if (
                    cp.currently_eligible
                    and cp.max_safe_additional_wages_cents is not None
                    and cp.cliff_trigger_monthly_wages_cents is not None
                ):
                    paras.append(
                        f"Under {req.jurisdiction.upper()} rules on {req.as_of_date.isoformat()}, "
                        f"this household stays eligible for SNAP up to "
                        f"{_fmt_cents_two_dec(cp.max_safe_additional_wages_cents)} in additional "
                        f"monthly wages. SNAP eligibility stops when monthly earned income reaches "
                        f"{_fmt_cents_two_dec(cp.cliff_trigger_monthly_wages_cents)} "
                        f"({cp.binding_constraint or 'statutory ceiling'}).{cite_suffix}"
                    )
                elif eval_resp.snap_z3_proof and eval_resp.snap_z3_proof.violated_rule_ids:
                    violated = ", ".join(eval_resp.snap_z3_proof.violated_rule_ids)
                    paras.append(
                        "This household is currently ineligible for SNAP "
                        f"({violated}).{cite_suffix}"
                    )
            elif snap_card is not None and bool(
                q_stems & {"snap", "shelter", "benefit", "allotment"}
            ):
                paras.append(
                    f"For the attached {req.jurisdiction.upper()} household as of "
                    f"{req.as_of_date.isoformat()}, SNAP status is {snap_card.status} "
                    f"({snap_card.monthly_display}/mo). {snap_card.explanation}{cite_suffix}"
                )
            else:
                paras.append(
                    f"For the attached {req.jurisdiction.upper()} household as of "
                    f"{req.as_of_date.isoformat()}: {eval_resp.headline_summary}{cite_suffix}"
                )
            if eval_resp.next_best_action:
                paras.append(eval_resp.next_best_action)

        for src in sources[:3]:
            guidance = (
                src.public_summary
                if req.audience == "public"
                else (src.practitioner_guide or src.public_summary)
            )
            paras.append(f"{src.title}: {src.public_summary} [cite:{src.slug}]")
            if req.audience != "public" and src.practitioner_guide:
                paras.append(f"Practitioner verification rule: {guidance} [cite:{src.slug}]")

        if unanswered_parts:
            paras.append(
                f"No stored rule or source covers: {', '.join(repr(p) for p in unanswered_parts)}. "
                "Escalate that question to policy staff."
            )
        return paras

    def stream_turn_sse(self, req: ChatRequest) -> Iterator[str]:
        def _sse(event: str, data: dict[str, Any]) -> str:
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        yield _sse(
            "status",
            {
                "text": (
                    "Reading attached household case | searching manual | running rules engine"
                    if req.members and req.case
                    else "Searching verified manual | checking active rules"
                )
            },
        )
        turn = self.run_turn(req)
        for tr in turn.tool_traces:
            yield _sse("tool_trace", jsonable_encoder(tr))

        if turn.status == "VERIFIED":
            for p_idx, para in enumerate(turn.answer_paragraphs):
                words = para.split(" ")
                chunk_buf: list[str] = []
                for w in words:
                    chunk_buf.append(w)
                    if len(chunk_buf) >= 4:
                        yield _sse(
                            "token",
                            {"paragraph_index": p_idx, "delta": " ".join(chunk_buf) + " "},
                        )
                        chunk_buf = []
                if chunk_buf:
                    yield _sse(
                        "token",
                        {"paragraph_index": p_idx, "delta": " ".join(chunk_buf)},
                    )

        yield _sse("entailment", jsonable_encoder(turn.entailment_check))
        yield _sse("done", jsonable_encoder(turn))



__all__ = [
    "AnthropicToolClient",
    "AudienceLens",
    "ChatMessage",
    "ChatProviderStatus",
    "ChatRequest",
    "ChatToolTrace",
    "ChatTurnResponse",
    "CitedSourceItem",
    "EntailmentCheckResult",
    "GeminiToolClient",
    "GroundedPolicyChatOrchestrator",
    "LLMClientProtocol",
    "MCP_CHAT_TOOLS_SPEC",
    "OpenAIToolClient",
    "RuleMapEdge",
    "RuleMapNode",
    "RuleMapRequest",
    "RuleMapResponse",
    "RuleStepTrace",
    "RuleSuggestionItem",
    "TermHelpItem",
    "_CITE_TAG_PATTERN",
    "_DOLLAR_PATTERN",
    "_FUNCTION_WORDS",
    "_HttpLLMClientBase",
    "_PERCENT_PATTERN",
    "_SSN_PATTERN",
    "_authority_tier_label",
    "_build_corpus_index",
    "_chapter_corpus_text",
    "_fmt_cents",
    "_fmt_cents_two_dec",
    "_normalize_stem",
    "_parse_dollar_to_cents",
    "_short_citation_badge",
    "_stem_in_corpus",
    "_stem_matches_chapter",
    "_tokenize_content_stems",
    "detect_unanswered_clauses",
    "discover_env_llm_client",
    "enforce_no_ssn",
    "extract_quote_attested_numbers",
    "find_nearest_background_chapters",
    "rank_chapters_over_stored_rules",
    "verify_answer_entailment",
]
