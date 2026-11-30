from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from policy_system.chat import (
    ChatProviderStatus,
    ChatRequest,
    ChatTurnResponse,
    GroundedPolicyChatOrchestrator,
    LLMClientProtocol,
    RuleMapRequest,
    RuleMapResponse,
    RuleSuggestionItem,
    TermHelpItem,
    enforce_no_ssn,
)
from policy_system.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
    WorksheetLine,
)
from policy_system.mcp_server import MCPServerProtocol, create_mcp_server
from policy_system.qc import (
    PayConversionTrace,
    PayFrequency,
    PreIssuanceQCReport,
    convert_pay_to_monthly_cents,
    run_pre_issuance_qc_check,
)
from policy_system.repository import (
    ChapterRevisionDraft,
    JurisdictionRecord,
    ParameterRecord,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    verify_parameter_against_quote,
)
from policy_system.settings import PolicySystemSettings, load_settings
from policy_system.units import PersonFact
from policy_system.verification import (
    BenefitCliffProof,
    ParameterConsistencyReport,
    PropertyReliefComparison,
    Z3DenialProof,
    compare_phl_homestead_vs_loop_10yr,
    prove_snap_denial_unsat_core,
    solve_snap_gross_income_cliff,
    verify_chapter_parameter_consistency,
)

AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]

_UI_DIR = Path(__file__).resolve().parent / "ui"
_STATIC_MIME_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


def format_cents_usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    dollars, rem = divmod(abs_cents, 100)
    return f"{sign}${dollars:,}.{rem:02d}"


class AuthorityDrawer(BaseModel):
    citation: str
    title: str
    effective_from: date
    effective_to: date | None = None
    verbatim_authority: str
    source_url: str


class ProgramViewCard(BaseModel):
    program: str
    status: str
    badge_text: str
    monthly_display: str
    annual_display: str
    explanation: str
    practitioner_checklist: str | None = None
    worksheet: list[WorksheetLine] = Field(default_factory=list)
    authority_drawers: list[AuthorityDrawer] = Field(default_factory=list)


class HouseholdUnitExplainer(BaseModel):
    snap_unit_summary: str
    irs_tax_unit_summary: str
    medicaid_magi_unit_summary: str


class HumanCenteredEvaluationResponse(BaseModel):
    audience: AudienceLens
    jurisdiction: str
    jurisdiction_chain: list[str]
    as_of_date: date
    headline_summary: str
    combined_monthly_support_cents: int
    combined_annual_tax_credits_cents: int
    next_best_action: str | None = None
    missing_fields_summary: list[str] = Field(default_factory=list)
    snap_z3_proof: Z3DenialProof | None = None
    snap_cliff_proof: BenefitCliffProof | None = None
    program_cards: list[ProgramViewCard]
    household_units: HouseholdUnitExplainer
    copy_ready_case_narrative: str | None = None
    audit_event_id: str | None = None


class EvaluationRequest(BaseModel):
    audience: AudienceLens = "caseworker"
    members: list[PersonFact]
    case: DwellingAndCaseFacts


class QCPreIssuanceRequest(BaseModel):
    members: list[PersonFact]
    case: DwellingAndCaseFacts
    external_wage_match_cents: int | None = None
    internet_fee_included_in_shelter_cents: int = 0


class PhlReliefCompareRequest(BaseModel):
    case: DwellingAndCaseFacts
    prior_assessed_value_cents: int
    members: list[PersonFact] | None = None


EDITS_TURNED_OFF_MESSAGE = "Proposing rule changes is turned off on this copy."


class EditsTurnedOffError(PermissionError):
    """Raised when a save is attempted while POLICY_SYSTEM_ALLOW_EDITS is off."""


class StudioPublishRequest(BaseModel):
    draft: ChapterRevisionDraft
    candidate_params: dict[str, int] | None = None


class StudioCheckRequest(BaseModel):
    candidate_params: dict[str, int]


class StudioStatusResponse(BaseModel):
    edits_allowed: bool
    message: str | None = None


class ManualSearchResponse(BaseModel):
    status: Literal["VERIFIED", "NO_VERIFIED_AUTHORITY"]
    audience: AudienceLens
    jurisdiction: str
    as_of_date: date
    chapters: list[dict[str, Any]] = Field(default_factory=list)
    message: str | None = None


class ProvenanceSummaryResponse(BaseModel):
    as_of_date: date
    jurisdiction_count: int
    active_chapter_count: int
    active_parameter_count: int
    quote_verified_parameter_count: int
    all_quotes_verified: bool
    default_claude_model: str
    programs_covered: list[str]


_TAX_CREDIT_PROGRAMS = frozenset(
    {
        "EITC",
        "Child Tax Credit",
        "Additional Child Tax Credit",
        "State Earned Income Tax Credit",
    }
)


class PolicyService:
    def __init__(
        self,
        repo: PolicyRepositoryProtocol,
        llm_client: LLMClientProtocol | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        self._repo = repo
        self._settings = settings or load_settings()
        self._evaluator = MultiProgramEvaluator(repo)
        self._chat = GroundedPolicyChatOrchestrator(
            self,
            llm_client=llm_client,
            settings=settings,
        )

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
        return self._chat.run_turn(req)

    def stream_grounded_chat(self, req: ChatRequest) -> Iterator[str]:
        return self._chat.stream_turn_sse(req)

    def build_rule_map(self, req: RuleMapRequest) -> RuleMapResponse:
        return self._chat.build_rule_map(req)

    def provenance_summary(self, as_of: date) -> ProvenanceSummaryResponse:
        jurisdictions = self._repo.list_jurisdictions()
        seen_chapters: dict[str, PolicyChapterRecord] = {}
        for jur in jurisdictions:
            for ch in self._repo.list_chapters(as_of=as_of, jurisdiction=jur.code):
                seen_chapters[ch.chapter_id] = ch

        total_params = 0
        verified_params = 0
        for ch_id in seen_chapters:
            for p in self._repo.list_chapter_parameters(chapter_id=ch_id, as_of=as_of):
                total_params += 1
                if verify_parameter_against_quote(p)[0]:
                    verified_params += 1

        programs = sorted({ch.program for ch in seen_chapters.values()})
        status = self.chat_status()
        return ProvenanceSummaryResponse(
            as_of_date=as_of,
            jurisdiction_count=len(jurisdictions),
            active_chapter_count=len(seen_chapters),
            active_parameter_count=total_params,
            quote_verified_parameter_count=verified_params,
            all_quotes_verified=(total_params == verified_params),
            default_claude_model=status.default_claude_model,
            programs_covered=programs,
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

    def evaluate_household(self, req: EvaluationRequest) -> HumanCenteredEvaluationResponse:
        recorded_ts = req.case.as_of_recorded or datetime.now(UTC)
        raw_eval = self._evaluator.evaluate_all(req.members, req.case)
        active_chapters = self._repo.list_chapters(
            as_of=req.case.as_of_date,
            jurisdiction=req.case.jurisdiction,
            as_of_recorded=recorded_ts,
        )
        chapters_by_program: dict[str, list[PolicyChapterRecord]] = {}
        for ch in active_chapters:
            chapters_by_program.setdefault(ch.program, []).append(ch)

        response = self._compose_view(req.audience, raw_eval, chapters_by_program)
        response.snap_z3_proof = prove_snap_denial_unsat_core(self._repo, req.members, req.case)
        response.snap_cliff_proof = solve_snap_gross_income_cliff(
            self._repo, req.members, req.case
        )

        all_citations = sorted({cite for det in raw_eval.results for cite in det.citations})
        audit_id = self._repo.record_audit_event(
            workflow_role=req.audience,
            jurisdiction=req.case.jurisdiction,
            as_of_date=req.case.as_of_date,
            as_of_recorded=recorded_ts,
            input_payload=cast(dict[str, Any], jsonable_encoder(req)),
            decision_output=cast(dict[str, Any], jsonable_encoder(response)),
            citations_used=all_citations,
        )
        response.audit_event_id = audit_id
        return response

    @property
    def edits_allowed(self) -> bool:
        return self._settings.allow_edits

    def studio_status(self) -> StudioStatusResponse:
        return StudioStatusResponse(
            edits_allowed=self.edits_allowed,
            message=None if self.edits_allowed else EDITS_TURNED_OFF_MESSAGE,
        )

    def check_parameters(self, candidate_params: dict[str, int]) -> ParameterConsistencyReport:
        """Runs the pre-save consistency check without saving anything."""
        return verify_chapter_parameter_consistency(candidate_params)

    def publish_revision(
        self,
        draft: ChapterRevisionDraft,
        candidate_params: dict[str, int] | None = None,
    ) -> PolicyChapterRecord:
        if not self.edits_allowed:
            raise EditsTurnedOffError(EDITS_TURNED_OFF_MESSAGE)
        if candidate_params:
            check = verify_chapter_parameter_consistency(candidate_params)
            if not check.is_consistent:
                raise ValueError("; ".join(check.violations))
        return self._repo.publish_chapter_revision(draft)

    def audit_pre_issuance(self, req: QCPreIssuanceRequest) -> PreIssuanceQCReport:
        ev = self._evaluator.evaluate_all(req.members, req.case)
        return run_pre_issuance_qc_check(
            repo=self._repo,
            evaluation=ev,
            external_wage_match_cents=req.external_wage_match_cents,
            internet_fee_included_in_shelter_cents=req.internet_fee_included_in_shelter_cents,
        )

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
                "Needs more information: confirm the client signed the IRS consent form "
                "(26 U.S.C. § 7216) before their tax information goes into a benefit application."
            )

        headline = (
            f"Estimated recurring monthly support: {format_cents_usd(monthly_recurring)}/mo "
            f"plus {format_cents_usd(annual_tax_credits)}/yr in tax credits."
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
            if audience == "public" and prog_chapters:
                explanation = f"{det.reason} {prog_chapters[0].public_summary}"

            practitioner_note = (
                prog_chapters[0].practitioner_guide
                if (audience != "public" and prog_chapters)
                else None
            )

            badge = det.status.replace("_", " ")
            if det.status == "CONSENT_REQUIRED":
                badge = "Needs more information"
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
                )
            )

        u = ev.units
        units_explainer = HouseholdUnitExplainer(
            snap_unit_summary=(
                f"{len(u.snap_member_ids)} member(s) ({', '.join(u.snap_member_ids)}) counted "
                "together under 7 CFR § 273.1 purchase-and-prepare and mandatory family rules."
            ),
            irs_tax_unit_summary=(
                f"Filing status '{u.irs_filing_status}' with filer(s) "
                f"{', '.join(u.irs_filer_ids)} and {len(u.irs_qualifying_child_ids)} "
                "qualifying child(ren) under 26 U.S.C. § 152."
            ),
            medicaid_magi_unit_summary=(
                f"{len(u.magi_member_ids)} member(s) ({', '.join(u.magi_member_ids)}) in the "
                "Medicaid and CHIP MAGI household under 42 CFR § 435.603."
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
        )


_EDITS_OFF_NOTICE_MARKER = "<!-- EDITS_OFF_NOTICE -->"
_EDITS_OFF_NOTICE_HTML = (
    '<div class="alert alert-info" id="edits-off-notice">'
    '<p class="alert-heading"><strong>Proposing rule changes is turned off on this copy.'
    "</strong> The form below does not save. You can still try the check with a figure "
    "that fails.</p>"
    "<details><summary>Turn saving on in your own copy</summary>"
    '<div class="details-body"><p>Set <code>POLICY_SYSTEM_ALLOW_EDITS=1</code> or start it '
    "with <code>policy-system serve --allow-edits</code>.</p></div></details>"
    "</div>"
)
_EDITS_ON_NOTICE_PATTERN = re.compile(r"<!-- EDITS_ON_NOTICE -->.*?<!-- /EDITS_ON_NOTICE -->", re.S)


def _render_ui_page(filename: str) -> HTMLResponse:
    page_path = (_UI_DIR / filename).resolve()
    if not page_path.is_relative_to(_UI_DIR.resolve()) or not page_path.exists():
        raise HTTPException(
            status_code=500,
            detail=f"UI page '{filename}' is missing; refusing static fallback.",
        )
    return HTMLResponse(page_path.read_text(encoding="utf-8"))


def get_policy_service(request: Request) -> PolicyService:
    """Returns the PolicyService for this request from the provider stored on the app."""
    provider = cast(Callable[[], PolicyService], request.app.state.service_provider)
    return provider()


PolicyServiceDep = Annotated[PolicyService, Depends(get_policy_service)]


def create_app_and_mcp(
    service_provider: Callable[[], PolicyService],
) -> tuple[FastAPI, MCPServerProtocol]:
    """
    Creates the multi-page FastAPI application and MCP server over one PolicyService.
    """
    app = FastAPI(
        title="Living Policy Manual & Multi-Program Rules Engine",
        version="2.0.0",
    )
    app.state.service_provider = service_provider
    mcp = create_mcp_server(
        name="Living Policy Manual MCP",
        instructions=(
            "Authoritative bi-temporal policy manual and deterministic multi-program "
            "evaluator. Never guess unverified rules; return NO_VERIFIED_AUTHORITY."
        ),
    )

    @app.get("/", response_class=HTMLResponse)
    def ui_overview() -> HTMLResponse:
        return _render_ui_page("index.html")

    @app.get("/chat", response_class=HTMLResponse)
    def ui_chat() -> HTMLResponse:
        return _render_ui_page("chat.html")

    @app.get("/navigator", response_class=HTMLResponse)
    def ui_navigator() -> HTMLResponse:
        return _render_ui_page("navigator.html")

    @app.get("/rule-map", response_class=HTMLResponse)
    def ui_rule_map() -> HTMLResponse:
        return _render_ui_page("rule_map.html")

    @app.get("/screener", response_class=HTMLResponse)
    def ui_screener() -> HTMLResponse:
        return _render_ui_page("screener.html")

    @app.get("/studio", response_class=HTMLResponse)
    def ui_studio(*, svc: PolicyServiceDep) -> HTMLResponse:
        page = _render_ui_page("studio.html")
        if svc.edits_allowed:
            return page
        html = bytes(page.body).decode("utf-8")
        html = html.replace(_EDITS_OFF_NOTICE_MARKER, _EDITS_OFF_NOTICE_HTML, 1)
        # Nothing saves on a read-only copy, so the warning about saved versions is not shown.
        html = _EDITS_ON_NOTICE_PATTERN.sub("", html, count=1)
        html = html.replace(
            'id="btn-publish">',
            'id="btn-publish" disabled aria-describedby="edits-off-notice">',
            1,
        )
        return HTMLResponse(html)

    @app.get("/static/{asset_name}")
    def ui_static_asset(asset_name: str) -> Response:
        static_root = (_UI_DIR / "static").resolve()
        asset_path = (static_root / asset_name).resolve()
        if not asset_path.is_relative_to(static_root) or not asset_path.is_file():
            raise HTTPException(status_code=404, detail=f"Asset not found: {asset_name}")
        media_type = _STATIC_MIME_TYPES.get(asset_path.suffix.lower(), "text/plain; charset=utf-8")
        return Response(content=asset_path.read_text(encoding="utf-8"), media_type=media_type)

    @app.get("/api/v1/jurisdictions", response_model=list[JurisdictionRecord])
    def api_list_jurisdictions(
        *,
        svc: PolicyServiceDep,
    ) -> list[JurisdictionRecord]:
        return svc._repo.list_jurisdictions()

    @app.get("/api/v1/manual/provenance", response_model=ProvenanceSummaryResponse)
    def api_provenance_summary(
        *,
        as_of: Annotated[date, Query()] = date(2026, 11, 29),
        svc: PolicyServiceDep,
    ) -> ProvenanceSummaryResponse:
        return svc.provenance_summary(as_of=as_of)

    @app.get("/api/v1/manual/chapters", response_model=list[PolicyChapterRecord])
    def api_list_chapters(
        *,
        jurisdiction: Annotated[str, Query()] = "phl",
        as_of: Annotated[date, Query(default_factory=date.today)],
        program: Annotated[str | None, Query()] = None,
        svc: PolicyServiceDep,
    ) -> list[PolicyChapterRecord]:
        return svc._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction, program=program)

    @app.get(
        "/api/v1/manual/chapters/{chapter_id}/parameters",
        response_model=list[ParameterRecord],
    )
    def api_list_chapter_parameters(
        *,
        chapter_id: str,
        as_of: Annotated[date, Query(default_factory=date.today)],
        svc: PolicyServiceDep,
    ) -> list[ParameterRecord]:
        return svc._repo.list_chapter_parameters(chapter_id=chapter_id, as_of=as_of)

    @app.get("/api/v1/manual/search", response_model=ManualSearchResponse)
    def api_search_manual(
        *,
        q: Annotated[str, Query(min_length=1)],
        jurisdiction: Annotated[str, Query()] = "pa",
        as_of: Annotated[date, Query(default_factory=date.today)],
        audience: Annotated[AudienceLens, Query()] = "caseworker",
        program: Annotated[str | None, Query()] = None,
        svc: PolicyServiceDep,
    ) -> ManualSearchResponse:
        return svc.search_living_manual(
            query=q,
            jurisdiction=jurisdiction,
            as_of=as_of,
            audience=audience,
            program=program,
        )

    @app.get("/api/v1/manual/suggest", response_model=list[RuleSuggestionItem])
    def api_suggest_rules(
        *,
        q: Annotated[str, Query()] = "",
        jurisdiction: Annotated[str, Query()] = "pa",
        as_of: Annotated[date, Query()] = date(2026, 11, 29),
        svc: PolicyServiceDep,
    ) -> list[RuleSuggestionItem]:
        return svc.suggest_rules(query=q, jurisdiction=jurisdiction, as_of=as_of)

    @app.get("/api/v1/manual/terms", response_model=list[TermHelpItem])
    def api_list_terms(
        *,
        jurisdiction: Annotated[str, Query()] = "pa",
        as_of: Annotated[date, Query()] = date(2026, 11, 29),
        svc: PolicyServiceDep,
    ) -> list[TermHelpItem]:
        return svc.list_terms(jurisdiction=jurisdiction, as_of=as_of)

    @app.post("/api/v1/manual/rule-map", response_model=RuleMapResponse)
    def api_build_rule_map(
        *,
        req: RuleMapRequest,
        svc: PolicyServiceDep,
    ) -> RuleMapResponse:
        return svc.build_rule_map(req)

    @app.get("/api/v1/chat/status", response_model=ChatProviderStatus)
    def api_chat_status(
        *,
        svc: PolicyServiceDep,
    ) -> ChatProviderStatus:
        return svc.chat_status()

    @app.post("/api/v1/chat", response_model=ChatTurnResponse)
    def api_grounded_chat(
        *,
        req: ChatRequest,
        svc: PolicyServiceDep,
    ) -> ChatTurnResponse:
        try:
            return svc.run_grounded_chat(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/v1/chat/stream")
    def api_grounded_chat_stream(
        *,
        req: ChatRequest,
        svc: PolicyServiceDep,
    ) -> StreamingResponse:
        try:
            enforce_no_ssn(req.message)
            for h in req.history:
                enforce_no_ssn(h.content)
            if req.require_llm and not svc.chat_status().llm_configured:
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "LLM_PROVIDER_UNCONFIGURED: Set ANTHROPIC_API_KEY, "
                        "GEMINI_API_KEY, or OPENAI_API_KEY."
                    ),
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return StreamingResponse(svc.stream_grounded_chat(req), media_type="text/event-stream")

    @app.post("/api/v1/evaluate", response_model=HumanCenteredEvaluationResponse)
    def api_evaluate_household(
        *,
        req: EvaluationRequest,
        svc: PolicyServiceDep,
    ) -> HumanCenteredEvaluationResponse:
        return svc.evaluate_household(req)

    @app.get("/api/v1/studio/status", response_model=StudioStatusResponse)
    def api_studio_status(
        *,
        svc: PolicyServiceDep,
    ) -> StudioStatusResponse:
        return svc.studio_status()

    @app.post("/api/v1/studio/check", response_model=ParameterConsistencyReport)
    def api_check_studio_parameters(
        *,
        req: StudioCheckRequest,
        svc: PolicyServiceDep,
    ) -> ParameterConsistencyReport:
        return svc.check_parameters(req.candidate_params)

    @app.post(
        "/api/v1/studio/chapters",
        response_model=PolicyChapterRecord,
        responses={403: {"description": EDITS_TURNED_OFF_MESSAGE}},
    )
    def api_publish_chapter_revision(
        *,
        req: StudioPublishRequest | ChapterRevisionDraft,
        svc: PolicyServiceDep,
    ) -> PolicyChapterRecord:
        if not svc.edits_allowed:
            raise HTTPException(status_code=403, detail=EDITS_TURNED_OFF_MESSAGE)
        try:
            if isinstance(req, StudioPublishRequest):
                return svc.publish_revision(req.draft, req.candidate_params)
            return svc.publish_revision(req)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/qc/convert-pay", response_model=PayConversionTrace)
    def api_convert_pay(
        *,
        raw_pay_cents: Annotated[int, Query(ge=0)],
        frequency: Annotated[PayFrequency, Query()] = "biweekly",
    ) -> PayConversionTrace:
        return convert_pay_to_monthly_cents(raw_pay_cents=raw_pay_cents, frequency=frequency)

    @app.post("/api/v1/qc/pre-issuance", response_model=PreIssuanceQCReport)
    def api_qc_pre_issuance(
        *,
        req: QCPreIssuanceRequest,
        svc: PolicyServiceDep,
    ) -> PreIssuanceQCReport:
        return svc.audit_pre_issuance(req)

    @app.post("/api/v1/verify/phl-relief", response_model=PropertyReliefComparison)
    def api_compare_phl_relief(
        *,
        req: PhlReliefCompareRequest,
        svc: PolicyServiceDep,
    ) -> PropertyReliefComparison:
        return svc.compare_phl_property_relief(req)

    @mcp.resource("policy://manual/{jurisdiction}/{slug}")
    def mcp_read_chapter(jurisdiction: str, slug: str) -> str:
        svc = service_provider()
        ch = svc._repo.get_chapter_by_slug(
            slug=slug,
            as_of=date.today(),
            jurisdiction=jurisdiction,
        )
        if ch is None:
            return f"NO_VERIFIED_AUTHORITY: No active chapter '{slug}' in '{jurisdiction}'."
        return (
            f"# {ch.title}\n"
            f"- Program: {ch.program}\n"
            f"- Jurisdiction: {ch.jurisdiction_code}\n"
            f"- Citation: {ch.citation}\n"
            f"- Effective From: {ch.effective_from.isoformat()}\n\n"
            f"## Plain-Language Summary\n{ch.public_summary}\n\n"
            f"## Practitioner Guidance\n{ch.practitioner_guide}\n\n"
            f'## Verbatim Governing Authority\n> "{ch.verbatim_authority}"'
        )

    @mcp.tool()
    def search_living_policy_manual(
        query: str,
        jurisdiction: str = "pa",
        as_of_date: str = "2026-11-29",
        audience: AudienceLens = "caseworker",
        program: str | None = None,
    ) -> dict[str, Any]:
        """Searches verified bi-temporal policy manual chapters; fails closed when unverified."""
        svc = service_provider()
        res = svc.search_living_manual(
            query=query,
            jurisdiction=jurisdiction,
            as_of=date.fromisoformat(as_of_date),
            audience=audience,
            program=program,
        )
        return cast(dict[str, Any], jsonable_encoder(res))

    @mcp.tool()
    def evaluate_household_programs(payload: EvaluationRequest) -> dict[str, Any]:
        """Runs deterministic multi-program unit partitioning, proofs, and evaluation."""
        svc = service_provider()
        res = svc.evaluate_household(payload)
        return cast(dict[str, Any], jsonable_encoder(res))

    @mcp.tool()
    def audit_pre_issuance_qc(payload: QCPreIssuanceRequest) -> dict[str, Any]:
        """Runs fiscal-year FNS QC tolerance and P.L. 119-21 § 10104 shelter checks."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.audit_pre_issuance(payload)))

    @mcp.tool()
    def ask_grounded_policy_navigator(payload: ChatRequest) -> dict[str, Any]:
        """Answers a policy question with primary-source quote and citation checks."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.run_grounded_chat(payload)))

    return app, mcp
