from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Literal, cast

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.applications import Starlette

from policy_system import __version__
from policy_system.intake.documents import (
    DocumentSubmissionEvaluationResponse,
    MappedCaseEvaluationResponse,
    PreClassifiedDocument,
    RequiredDocumentChecklist,
    SufficiencyTelemetryReport,
)
from policy_system.intake.ingestion_worker import (
    DocumentIngestionJob,
    UploadIntentResponse,
)
from policy_system.interfaces.api_models import (
    _TAX_CREDIT_PROGRAMS,
    AbductiveRecourseRequest,
    AgencySubmissionRequest,
    AudienceLens,
    AuthorityDrawer,
    CreateUploadIntentRequest,
    CrossProgramDAGEvalRequest,
    DemandFieldsRequest,
    DenialProofRequest,
    DocumentChecklistRequest,
    DocumentMapToCaseRequest,
    DocumentReviewDecisionRequest,
    EvaluationRequest,
    ExParteRenewalRequest,
    HouseholdUnitExplainer,
    HumanCenteredEvaluationResponse,
    IRC7216ConsentVerifyRequest,
    JointCliffRequest,
    LifecycleChangeReportingRequest,
    ManualSearchResponse,
    NoticeGenerationRequest,
    OIDCTokenExchangeVerifyRequest,
    OpenWorldPruneRequest,
    PhlReliefCompareRequest,
    PortalPacketExportRequest,
    ProgramViewCard,
    ProrateInitialRequest,
    ProvenanceSummaryResponse,
    QCFNS380ExportRequest,
    QCFNS380ReviewCreateRequest,
    QCPreIssuanceRequest,
    RuleIREquivalenceRequest,
    RuleIRRecourseRequest,
    SNAPQCSValidateRequest,
    StatutoryDiffRequestModel,
    StudioPublishRequest,
    Z3AmbiguityRequest,
    Z3OptimizeRequest,
    Z3SessionCreateRequest,
    Z3SessionTurnRequest,
    format_cents_usd,
)
from policy_system.interfaces.build_info_routes import router as build_info_router
from policy_system.interfaces.http_routes_extended import register_extended_api_and_mcp_routes
from policy_system.interfaces.mcp_engine_tools import register_engine_mcp_tools
from policy_system.interfaces.mcp_protocol import CataloguedMCPServer, create_mcp_server
from policy_system.interfaces.pay_conversion_routes import create_pay_conversion_router
from policy_system.interfaces.policy_chat import (
    ChatProviderStatus,
    ChatRequest,
    ChatTurnResponse,
    RuleMapRequest,
    RuleMapResponse,
    RuleSuggestionItem,
    TermHelpItem,
    enforce_no_ssn,
)
from policy_system.interfaces.policy_service import PolicyService
from policy_system.notices.generator import (
    StatutoryNotice,
)
from policy_system.persistence.repository import (
    AuditChainVerificationReport,
    ChapterRevisionDraft,
    JurisdictionRecord,
    ParameterRecord,
    PolicyChapterRecord,
)
from policy_system.quality_control.pre_issuance import (
    InitialProrationTrace,
    PayConversionMode,
    PayConversionTrace,
    PayFrequency,
    PreIssuanceQCReport,
)
from policy_system.rules.evaluator import (
    DemandDrivenFieldPlan,
)
from policy_system.rules_corpus.rules_corpus_routes import include_rules_corpus_routes
from policy_system.security.authentication import (
    AALLevel,
    OIDCPrincipal,
    PKCEChallengePair,
    generate_pkce_pair,
    verify_pkce_s256,
)
from policy_system.security.authorization import (
    RLSRowFilter,
)
from policy_system.security.mcp_sign_in import (
    MCPHTTPConfig,
    load_mcp_http_config,
)
from policy_system.security.staff_access import (
    StaffPrincipal,
    can_publish_policy,
    optional_auth0_staff_principal,
)
from policy_system.staff_workspace.routes import install_staff_workspace
from policy_system.verification.prover import (
    AbductiveRecoursePlan,
    JointCliffSchedule,
    PropertyReliefComparison,
    Z3DenialProof,
    compute_minimal_abox_recourse,
)

OWNER_PUBLISH_MESSAGE = "Only the signed-in Owner may publish policy revisions."


def create_app_and_mcp(
    service_provider: Callable[[], PolicyService],
    on_shutdown: Callable[[], None] | None = None,
    *,
    mcp_http_config: MCPHTTPConfig | None = None,
) -> tuple[FastAPI, CataloguedMCPServer]:
    """
    Creates the server-rendered multi-page FastAPI application and MCP server.
    Remote MCP over streamable HTTP is served at /mcp only when `mcp_http_config` is given or
    POLICY_SYSTEM_MCP_RESOURCE_URL is set; it then requires an OAuth access token.
    """
    from policy_system.interfaces.brand_routes import create_brand_router
    from policy_system.interfaces.http_document_check_routes import (
        create_document_check_router,
    )
    from policy_system.interfaces.public_directory_api import create_public_directory_router
    from policy_system.interfaces.site_page_routes import create_site_page_router
    from policy_system.interfaces.web_ui import create_web_router

    mcp_http_config = mcp_http_config or load_mcp_http_config()
    mcp_http_app: Starlette | None = None

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            if mcp_http_app is not None:
                # Starlette does not run a mounted app's lifespan, so the MCP session manager
                # starts here.
                async with mcp_http_app.router.lifespan_context(mcp_http_app):
                    yield
            else:
                yield
        finally:
            if on_shutdown is not None:
                on_shutdown()

    app = FastAPI(
        title="Tax and Benefits Policy Navigator",
        version=__version__,
        lifespan=_lifespan,
    )

    @app.middleware("http")
    async def _security_headers_csrf_and_observability(
        request: Request,
        call_next: Callable[[Request], Any],
    ) -> Any:
        import json as _json
        import os as _os
        import time as _time
        import urllib.parse as _urlparse
        import uuid as _uuid

        started = _time.perf_counter()
        req_id = request.headers.get("x-request-id", "").strip() or f"req-{_uuid.uuid4().hex[:16]}"
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
            origin = request.headers.get("origin", "").strip()
            expected_host = (
                request.headers.get("x-forwarded-host", "").split(",")[0].strip().lower()
                or request.headers.get("host", "").strip().lower()
            )
            csrf_blocked_reason: str | None = None
            if sec_fetch_site == "cross-site":
                csrf_blocked_reason = "Cross-site state-changing request blocked by Fetch Metadata CSRF policy."
            elif origin and origin.lower() != "null" and expected_host:
                origin_host = _urlparse.urlsplit(origin).netloc.strip().lower()
                if origin_host and origin_host != expected_host:
                    csrf_blocked_reason = (
                        f"Cross-origin state-changing request blocked: Origin {origin_host!r} != Host {expected_host!r}."
                    )
            if csrf_blocked_reason is not None:
                resp: Any = JSONResponse(status_code=403, content={"detail": csrf_blocked_reason})
            else:
                resp = await call_next(request)
        else:
            resp = await call_next(request)

        resp.headers["X-Request-ID"] = req_id
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
        )
        if request.url.path.startswith("/api/") or request.url.path in {
            "/screener",
            "/documents",
            "/tax-consent",
            "/staff",
            "/review-queue",
            "/partners",
        }:
            resp.headers.setdefault("Cache-Control", "no-store")
        if _os.environ.get("POLICY_SYSTEM_JSON_LOGS", "").strip() == "1":
            elapsed_ms = round((_time.perf_counter() - started) * 1000.0, 2)
            print(
                _json.dumps(
                    {
                        "event": "http_request",
                        "request_id": req_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": resp.status_code,
                        "duration_ms": elapsed_ms,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
        return resp

    class _MaxBodySizeMiddleware:
        """Pure ASGI middleware enforcing POLICY_MAX_HTTP_BODY_BYTES on both Content-Length and chunked bodies."""

        def __init__(self, asgi_app: Any) -> None:
            self.asgi_app = asgi_app

        async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
            if scope.get("type") != "http":
                await self.asgi_app(scope, receive, send)
                return
            import os as _os

            max_body = int(_os.environ.get("POLICY_MAX_HTTP_BODY_BYTES", "16777216"))
            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope.get("headers", [])
            }
            cl_raw = headers.get("content-length", "").strip()
            if cl_raw.isdigit() and int(cl_raw) > max_body:
                resp = JSONResponse(
                    status_code=413,
                    content={"detail": f"Request payload exceeds {max_body} byte limit."},
                )
                await resp(scope, receive, send)
                return
            if scope.get("method") in {"POST", "PUT", "PATCH", "DELETE"} and not cl_raw.isdigit():
                chunks: list[bytes] = []
                total = 0
                while True:
                    message = await receive()
                    if message.get("type") != "http.request":
                        break
                    chunk = message.get("body", b"")
                    total += len(chunk)
                    if total > max_body:
                        resp = JSONResponse(
                            status_code=413,
                            content={"detail": f"Request payload exceeds {max_body} byte limit."},
                        )
                        await resp(scope, receive, send)
                        return
                    if chunk:
                        chunks.append(chunk)
                    if not message.get("more_body", False):
                        break
                buffered = b"".join(chunks)
                sent = False

                async def _replay_receive() -> dict[str, Any]:
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": buffered, "more_body": False}
                    return {"type": "http.disconnect"}

                await self.asgi_app(scope, _replay_receive, send)
                return

            await self.asgi_app(scope, receive, send)

    app.add_middleware(_MaxBodySizeMiddleware)

    @app.get("/health")
    @app.get("/healthz")
    def api_health_liveness() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", response_model=None)
    def api_readiness_probe(
        svc: PolicyService = Depends(service_provider),
    ) -> dict[str, Any] | JSONResponse:
        repo_healthy = bool(getattr(svc._repo, "is_healthy", lambda: True)())
        jur_count = len(svc._repo.list_jurisdictions()) if repo_healthy else 0
        ready = repo_healthy and jur_count > 0
        body: dict[str, Any] = {
            "status": "ready" if ready else "unhealthy",
            "version": __version__,
            "repository_healthy": repo_healthy,
            "jurisdictions_loaded": jur_count,
        }
        if not ready:
            return JSONResponse(status_code=503, content=body)
        return body

    app.include_router(create_web_router(service_provider))
    app.include_router(build_info_router)
    install_staff_workspace(app, service_provider)
    from policy_system.partners.partner_api_routes import router as partner_api_router

    app.state.service_provider = service_provider
    app.include_router(partner_api_router)
    app.include_router(create_brand_router(service_provider))
    app.include_router(create_site_page_router(service_provider))
    mcp = create_mcp_server(
        name="Tax and Benefits Policy Navigator MCP",
        instructions=(
            "Authoritative bi-temporal policy manual and deterministic 40-program "
            "evaluator. Never guess unverified rules; return NO_VERIFIED_AUTHORITY."
        ),
        auth=mcp_http_config.auth_settings() if mcp_http_config else None,
        token_verifier=mcp_http_config.verifier() if mcp_http_config else None,
    )

    @app.get("/api/v1/jurisdictions", response_model=list[JurisdictionRecord])
    def api_list_jurisdictions(
        svc: PolicyService = Depends(service_provider),
    ) -> list[JurisdictionRecord]:
        return svc._repo.list_jurisdictions()

    @app.get("/api/v1/manual/provenance", response_model=ProvenanceSummaryResponse)
    def api_provenance_summary(
        as_of: date = Query(default_factory=date.today),
        svc: PolicyService = Depends(service_provider),
    ) -> ProvenanceSummaryResponse:
        return svc.provenance_summary(as_of=as_of)

    @app.get("/api/v1/manual/chapters", response_model=list[PolicyChapterRecord])
    def api_list_chapters(
        jurisdiction: str = Query("phl"),
        as_of: date = Query(default_factory=date.today),
        program: str | None = Query(None),
        svc: PolicyService = Depends(service_provider),
    ) -> list[PolicyChapterRecord]:
        return svc._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction, program=program)

    @app.get(
        "/api/v1/manual/chapters/{chapter_id}/parameters",
        response_model=list[ParameterRecord],
    )
    def api_list_chapter_parameters(
        chapter_id: str,
        as_of: date = Query(default_factory=date.today),
        svc: PolicyService = Depends(service_provider),
    ) -> list[ParameterRecord]:
        return svc._repo.list_chapter_parameters(chapter_id=chapter_id, as_of=as_of)

    @app.get("/api/v1/manual/search", response_model=ManualSearchResponse)
    def api_search_manual(
        q: str = Query(..., min_length=1),
        jurisdiction: str = Query("pa"),
        as_of: date = Query(default_factory=date.today),
        audience: AudienceLens = Query("caseworker"),
        program: str | None = Query(None),
        svc: PolicyService = Depends(service_provider),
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
        q: str = Query(""),
        jurisdiction: str = Query("pa"),
        as_of: date = Query(default_factory=date.today),
        svc: PolicyService = Depends(service_provider),
    ) -> list[RuleSuggestionItem]:
        return svc.suggest_rules(query=q, jurisdiction=jurisdiction, as_of=as_of)

    @app.get("/api/v1/manual/terms", response_model=list[TermHelpItem])
    def api_list_terms(
        jurisdiction: str = Query("pa"),
        as_of: date = Query(default_factory=date.today),
        svc: PolicyService = Depends(service_provider),
    ) -> list[TermHelpItem]:
        return svc.list_terms(jurisdiction=jurisdiction, as_of=as_of)

    @app.post("/api/v1/manual/rule-map", response_model=RuleMapResponse)
    def api_build_rule_map(
        req: RuleMapRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> RuleMapResponse:
        return svc.build_rule_map(req)

    @app.get("/api/v1/chat/status", response_model=ChatProviderStatus)
    def api_chat_status(
        svc: PolicyService = Depends(service_provider),
    ) -> ChatProviderStatus:
        return svc.chat_status()

    @app.post("/api/v1/chat", response_model=ChatTurnResponse)
    def api_grounded_chat(
        req: ChatRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> ChatTurnResponse:
        try:
            return svc.run_grounded_chat(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/v1/chat/stream")
    def api_grounded_chat_stream(
        req: ChatRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> StreamingResponse:
        try:
            enforce_no_ssn(req.message)
            for h in req.history:
                enforce_no_ssn(h.content)
            svc.check_chat_provider(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return StreamingResponse(svc.stream_grounded_chat(req), media_type="text/event-stream")

    @app.post("/api/v1/evaluate", response_model=HumanCenteredEvaluationResponse)
    def api_evaluate_household(
        req: EvaluationRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> HumanCenteredEvaluationResponse:
        return svc.evaluate_household(req)

    @app.post("/api/v1/studio/chapters", response_model=PolicyChapterRecord)
    def api_publish_chapter_revision(
        req: StudioPublishRequest | ChapterRevisionDraft,
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> PolicyChapterRecord:
        if auth0_principal is not None:
            # Auth0 staff sign-in: only the Owner in the owner organization may publish.
            if not can_publish_policy(auth0_principal):
                raise HTTPException(status_code=403, detail=OWNER_PUBLISH_MESSAGE)
        else:
            principal = svc.authorize_optional_request(
                request,
                required_aal="AAL3",
                allowed_roles={"program_admin", "platform_admin"},
            )
            if principal is None:
                raise HTTPException(status_code=401, detail=OWNER_PUBLISH_MESSAGE)
        try:
            if isinstance(req, StudioPublishRequest):
                return svc.publish_revision(req.draft, req.candidate_params)
            return svc.publish_revision(req)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/qc/convert-pay", response_model=PayConversionTrace)
    def api_convert_pay(
        raw_pay_cents: int = Query(..., ge=0),
        frequency: PayFrequency = Query("biweekly"),
        jurisdiction: str = Query("us"),
        as_of: date = Query(default_factory=date.today),
        conversion_mode: PayConversionMode = Query("strict_jurisdiction"),
        svc: PolicyService = Depends(service_provider),
    ) -> PayConversionTrace:
        try:
            return svc.convert_pay(
                raw_pay_cents=raw_pay_cents,
                frequency=frequency,
                jurisdiction=jurisdiction,
                as_of_date=as_of,
                conversion_mode=conversion_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/qc/prorate-initial", response_model=InitialProrationTrace)
    def api_prorate_initial_snap(
        req: ProrateInitialRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> InitialProrationTrace:
        try:
            return svc.prorate_initial_snap(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/qc/pre-issuance", response_model=PreIssuanceQCReport)
    def api_qc_pre_issuance(
        req: QCPreIssuanceRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> PreIssuanceQCReport:
        return svc.audit_pre_issuance(req)

    @app.post("/api/v1/cliffs", response_model=JointCliffSchedule)
    def api_analyze_joint_cliffs(
        req: JointCliffRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> JointCliffSchedule:
        return svc.analyze_joint_cliffs(req)

    @app.post("/api/v1/notices", response_model=StatutoryNotice)
    def api_generate_statutory_notice(
        req: NoticeGenerationRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> StatutoryNotice:
        try:
            return svc.generate_notice(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/proofs/denial", response_model=Z3DenialProof)
    def api_prove_program_denial(
        req: DenialProofRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> Z3DenialProof:
        return svc.prove_denial(req)

    @app.get("/api/v1/audit/verify", response_model=AuditChainVerificationReport)
    def api_verify_audit_chain(
        svc: PolicyService = Depends(service_provider),
    ) -> AuditChainVerificationReport:
        return svc.verify_audit_chain()

    @app.post("/api/v1/verify/phl-relief", response_model=PropertyReliefComparison)
    def api_compare_phl_relief(
        req: PhlReliefCompareRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> PropertyReliefComparison:
        return svc.compare_phl_property_relief(req)

    @app.post(
        "/api/v1/documents/sufficiency",
        response_model=DocumentSubmissionEvaluationResponse,
    )
    def api_evaluate_document_sufficiency(
        req: PreClassifiedDocument,
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentSubmissionEvaluationResponse:
        try:
            return svc.evaluate_document(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/documents/upload",
        response_model=DocumentSubmissionEvaluationResponse,
    )
    async def api_upload_document_zero_ocr(
        file: UploadFile = File(...),
        jurisdiction: str = Form("phl"),
        as_of_date: date = Form(default_factory=date.today),
        document_type: str = Form("paystub"),
        application_stage: Literal["initial", "renewal", "change", "expedited"] = Form("initial"),
        extraction_mode: Literal["multimodal_zero_ocr", "pre_classified"] = Form("pre_classified"),
        confidence_bps: int = Form(9600),
        human_confirmed: bool = Form(False),
        document_effective_date: date | None = Form(None),
        expiration_date: date | None = Form(None),
        gross_pay_cents: int | None = Form(None),
        pay_frequency: PayFrequency = Form("biweekly"),
        irc_7216_consent_signed: bool = Form(False),
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentSubmissionEvaluationResponse:
        raw_bytes = await file.read()
        mime = (file.content_type or "application/pdf").strip()
        doc = PreClassifiedDocument(
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            document_type=document_type,
            application_stage=application_stage,
            extraction_mode=extraction_mode,
            confidence_bps=confidence_bps,
            human_confirmed=human_confirmed,
            document_effective_date=document_effective_date,
            expiration_date=expiration_date,
            gross_pay_cents=gross_pay_cents,
            pay_frequency=pay_frequency,
            irc_7216_consent_signed=irc_7216_consent_signed,
        )
        try:
            return svc.evaluate_document(doc=doc, raw_bytes=raw_bytes, mime_type=mime)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/documents/checklist",
        response_model=RequiredDocumentChecklist,
    )
    def api_build_document_checklist(
        req: DocumentChecklistRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> RequiredDocumentChecklist:
        try:
            return svc.build_document_checklist(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/documents/map-to-case",
        response_model=MappedCaseEvaluationResponse,
    )
    def api_map_documents_to_case(
        req: DocumentMapToCaseRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> MappedCaseEvaluationResponse:
        try:
            return svc.map_documents_to_case(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/documents/review-decision")
    def api_review_document_submission(
        req: DocumentReviewDecisionRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> dict[str, Any]:
        try:
            return svc.review_document_submission(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/documents/telemetry", response_model=SufficiencyTelemetryReport)
    def api_document_telemetry(
        svc: PolicyService = Depends(service_provider),
    ) -> SufficiencyTelemetryReport:
        return svc.document_telemetry()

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
        as_of_date: str | None = None,
        audience: AudienceLens = "caseworker",
        program: str | None = None,
    ) -> dict[str, Any]:
        """Searches verified bi-temporal policy manual chapters; fails closed when unverified."""
        svc = service_provider()
        as_of_date = as_of_date or date.today().isoformat()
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
        """Runs deterministic 15-program unit partitioning, proofs, and evaluation."""
        svc = service_provider()
        res = svc.evaluate_household(payload)
        return cast(dict[str, Any], jsonable_encoder(res))

    @mcp.tool()
    def audit_pre_issuance_qc(payload: QCPreIssuanceRequest) -> dict[str, Any]:
        """Runs fiscal-year FNS QC tolerance and P.L. 119-21 sec. 10104 shelter checks."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.audit_pre_issuance(payload)))

    @mcp.tool()
    def ask_grounded_policy_navigator(payload: ChatRequest) -> dict[str, Any]:
        """Answers a policy question with primary-source quote and citation checks."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.run_grounded_chat(payload)))

    @mcp.tool()
    def analyze_joint_benefit_cliffs(payload: JointCliffRequest) -> dict[str, Any]:
        """Computes exact 1-cent multi-program benefit cliffs and net resource schedule."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.analyze_joint_cliffs(payload)))

    @mcp.tool()
    def generate_plain_language_notice(payload: NoticeGenerationRequest) -> dict[str, Any]:
        """Generates a plain-language glossary lint-gated statutory approval, denial, or proof notice."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.generate_notice(payload)))

    @mcp.tool()
    def prove_program_denial_unsat(payload: DenialProofRequest) -> dict[str, Any]:
        """Proves minimal UNSAT rule core for ineligible determinations across 7 rule families."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.prove_denial(payload)))

    @mcp.tool()
    def verify_audit_hash_chain() -> dict[str, Any]:
        """Verifies SHA-256 hash chain and IRS Pub. 1075 FTI payload segregation on audit events."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.verify_audit_chain()))

    @mcp.tool()
    def evaluate_document_sufficiency(payload: PreClassifiedDocument) -> dict[str, Any]:
        """Evaluates document sufficiency (SAT/UNSAT/NEEDS_REVIEW) in the unified CP-SAT rules engine."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.evaluate_document(payload)))

    @mcp.tool()
    def build_required_documents_checklist(payload: DocumentChecklistRequest) -> dict[str, Any]:
        """Builds a plain-language 7 CFR 273.2(c)(5) verification checklist gated at Grade <= 6.0."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.build_document_checklist(payload)))

    @mcp.tool()
    def map_confirmed_documents_to_case(payload: DocumentMapToCaseRequest) -> dict[str, Any]:
        """Maps confirmed documents onto household/case facts with IRC 7216 gating and evaluates all 15 programs."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.map_documents_to_case(payload)))

    @app.post("/api/v1/documents/demand-fields", response_model=DemandDrivenFieldPlan)
    def api_compute_demand_fields(
        req: DemandFieldsRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> DemandDrivenFieldPlan:
        return svc._evaluator.compute_demand_driven_target_fields(
            members=req.members,
            case=req.case,
            requested_programs=req.requested_programs,
            hint_document_type=req.hint_document_type,
        )

    @app.post("/api/v1/documents/abductive-recourse", response_model=AbductiveRecoursePlan)
    def api_compute_abductive_recourse(
        req: AbductiveRecourseRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> AbductiveRecoursePlan:
        return compute_minimal_abox_recourse(
            svc._repo,
            jurisdiction=req.jurisdiction,
            as_of_date=req.as_of_date,
            unsat_rule_ids=req.unsat_rule_ids,
            document_age_days=req.document_age_days,
            verified_monthly_hours=req.verified_monthly_hours,
            reported_monthly_income_cents=req.reported_monthly_income_cents,
            electronic_wage_match_cents=req.electronic_wage_match_cents,
            days_until_expiration=req.days_until_expiration,
        )

    @app.post("/api/v1/documents/upload-intent", response_model=UploadIntentResponse)
    def api_create_upload_intent(
        req: CreateUploadIntentRequest,
        request: Request,
        svc: PolicyService = Depends(service_provider),
    ) -> UploadIntentResponse:
        principal = svc.authorize_optional_request(request, required_aal="AAL1")
        eff_agency = principal.agency_id if principal else req.agency_id
        eff_owner = principal.sub if principal else req.owner_sub
        try:
            return svc.ingestion_queue.create_upload_intent(
                agency_id=eff_agency,
                owner_sub=eff_owner,
                doc_metadata=req.document,
                expected_mime_type=req.expected_mime_type,
                expected_sha256=req.expected_sha256,
                members=req.members,
                case=req.case,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/documents/upload-complete/{job_id}", response_model=DocumentIngestionJob)
    def api_commit_upload_complete(
        job_id: str,
        request: Request,
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> DocumentIngestionJob:
        oidc_principal = (
            None
            if auth0_principal is not None
            else svc.authorize_optional_request(request, required_aal="AAL1")
        )
        if auth0_principal is None and oidc_principal is None:
            raise HTTPException(
                status_code=401,
                detail="Authentication is required to commit a document upload.",
            )
        try:
            job = svc.ingestion_queue.get_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if auth0_principal is not None:
            if (
                auth0_principal.role != "owner"
                and auth0_principal.organization_id
                and job.agency_id != auth0_principal.organization_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot commit a document upload belonging to another agency.",
                )
        elif (
            oidc_principal is not None
            and oidc_principal.role_code != "platform_admin"
            and job.agency_id != oidc_principal.agency_id
        ):
            raise HTTPException(
                status_code=403,
                detail="Cannot commit a document upload belonging to another agency.",
            )
        try:
            return svc.ingestion_queue.commit_upload_and_enqueue(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/documents/worker/drain", response_model=list[DocumentIngestionJob])
    def api_drain_ingestion_queue(
        request: Request,
        worker_id: str = Query("api-worker-1"),
        auth0_principal: StaffPrincipal | None = Depends(optional_auth0_staff_principal),
        svc: PolicyService = Depends(service_provider),
    ) -> list[DocumentIngestionJob]:
        if auth0_principal is not None:
            raise HTTPException(
                status_code=403,
                detail=(
                    "A verified AAL3 platform administrator sign-in is required "
                    "to drain the ingestion queue."
                ),
            )
        oidc_principal = svc.authorize_optional_request(
            request,
            required_aal="AAL3",
            forbid_applicant=True,
            allowed_roles={"platform_admin"},
        )
        if oidc_principal is None:
            raise HTTPException(
                status_code=401,
                detail=(
                    "A verified AAL3 platform administrator sign-in is required "
                    "to drain the ingestion queue."
                ),
            )
        return svc.ingestion_queue.drain_ready(worker_id=worker_id)

    @app.get("/api/v1/auth/pkce-challenge", response_model=PKCEChallengePair)
    def api_generate_pkce_challenge() -> PKCEChallengePair:
        return generate_pkce_pair()

    @app.post("/api/v1/auth/token-verify", response_model=OIDCPrincipal)
    def api_verify_oidc_token_and_pkce(
        req: OIDCTokenExchangeVerifyRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> OIDCPrincipal:
        try:
            verify_pkce_s256(
                req.code_verifier,
                req.expected_code_challenge,
                req.code_challenge_method,
            )
            return svc.oidc_verifier.verify_token(req.id_token, enforce_nonce_single_use=True)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.get("/api/v1/fti/extractions")
    def api_list_fti_extractions(
        request: Request,
        raw_export: bool = Query(False),
        svc: PolicyService = Depends(service_provider),
    ) -> list[dict[str, Any]]:
        req_aal: AALLevel = "AAL3" if raw_export else "AAL2"
        principal = svc.authorize_optional_request(request, required_aal=req_aal, forbid_applicant=True)
        if principal is None:
            raise HTTPException(status_code=401, detail="OIDC authentication required for FTI table access.")
        rows = RLSRowFilter.filter_fti_rows(svc.documents.fti_extractions, principal)
        return cast(list[dict[str, Any]], jsonable_encoder(rows))

    @mcp.tool()
    def compute_perceplog_target_fields(payload: DemandFieldsRequest) -> dict[str, Any]:
        """Backward-chains from active statutory branches to compute minimal leaf document fields."""
        svc = service_provider()
        plan = svc._evaluator.compute_demand_driven_target_fields(
            members=payload.members,
            case=payload.case,
            requested_programs=payload.requested_programs,
            hint_document_type=payload.hint_document_type,
        )
        return cast(dict[str, Any], jsonable_encoder(plan))

    @mcp.tool()
    def solve_abductive_recourse(payload: AbductiveRecourseRequest) -> dict[str, Any]:
        """Solves minimal L1 counterfactual ABox fact deltas in CP-SAT to flip UNSAT to SAT."""
        svc = service_provider()
        plan = compute_minimal_abox_recourse(
            svc._repo,
            jurisdiction=payload.jurisdiction,
            as_of_date=payload.as_of_date,
            unsat_rule_ids=payload.unsat_rule_ids,
            document_age_days=payload.document_age_days,
            verified_monthly_hours=payload.verified_monthly_hours,
            reported_monthly_income_cents=payload.reported_monthly_income_cents,
            electronic_wage_match_cents=payload.electronic_wage_match_cents,
            days_until_expiration=payload.days_until_expiration,
        )
        return cast(dict[str, Any], jsonable_encoder(plan))

    @mcp.tool()
    def create_presigned_upload_intent(payload: CreateUploadIntentRequest) -> dict[str, Any]:
        """Issues a segregated operational/FTI SSE-KMS WORM presigned upload ticket and outbox job."""
        svc = service_provider()
        res = svc.ingestion_queue.create_upload_intent(
            agency_id=payload.agency_id,
            owner_sub=payload.owner_sub,
            doc_metadata=payload.document,
            expected_mime_type=payload.expected_mime_type,
            expected_sha256=payload.expected_sha256,
            members=payload.members,
            case=payload.case,
        )
        return cast(dict[str, Any], jsonable_encoder(res))


    app.include_router(create_public_directory_router(service_provider, mcp, mcp_http_config))
    register_extended_api_and_mcp_routes(app, mcp, service_provider)
    register_engine_mcp_tools(mcp, service_provider)
    app.include_router(create_pay_conversion_router(service_provider))

    app.include_router(create_document_check_router(service_provider, mcp))
    include_rules_corpus_routes(app, service_provider)

    # The MCP app is mounted at "/" last: a mount placed earlier would answer every path
    # registered after it.
    if mcp_http_config is not None:
        mcp_http_app = mcp.streamable_http_app(
            streamable_http_path="/mcp",
            stateless_http=True,
            transport_security=mcp_http_config.transport_security(),
        )
        app.mount("/", mcp_http_app)
    return app, mcp


__all__ = [
    "AbductiveRecourseRequest",
    "AgencySubmissionRequest",
    "AudienceLens",
    "AuthorityDrawer",
    "CreateUploadIntentRequest",
    "CrossProgramDAGEvalRequest",
    "DemandFieldsRequest",
    "DenialProofRequest",
    "DocumentChecklistRequest",
    "DocumentMapToCaseRequest",
    "DocumentReviewDecisionRequest",
    "EvaluationRequest",
    "ExParteRenewalRequest",
    "HouseholdUnitExplainer",
    "HumanCenteredEvaluationResponse",
    "IRC7216ConsentVerifyRequest",
    "JointCliffRequest",
    "LifecycleChangeReportingRequest",
    "ManualSearchResponse",
    "NoticeGenerationRequest",
    "OIDCTokenExchangeVerifyRequest",
    "OpenWorldPruneRequest",
    "PhlReliefCompareRequest",
    "PolicyService",
    "PortalPacketExportRequest",
    "ProgramViewCard",
    "ProrateInitialRequest",
    "ProvenanceSummaryResponse",
    "QCFNS380ExportRequest",
    "QCFNS380ReviewCreateRequest",
    "QCPreIssuanceRequest",
    "RuleIREquivalenceRequest",
    "RuleIRRecourseRequest",
    "SNAPQCSValidateRequest",
    "StatutoryDiffRequestModel",
    "StudioPublishRequest",
    "Z3AmbiguityRequest",
    "Z3OptimizeRequest",
    "Z3SessionCreateRequest",
    "Z3SessionTurnRequest",
    "_TAX_CREDIT_PROGRAMS",
    "create_app_and_mcp",
    "format_cents_usd",
]
