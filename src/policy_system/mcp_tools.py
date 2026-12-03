from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, cast

from fastapi.encoders import jsonable_encoder

from policy_system.api_and_mcp import (
    DenialProofRequest,
    EvaluationRequest,
    InitialProrationRequest,
    QCPreIssuanceRequest,
)
from policy_system.chat import ChatRequest
from policy_system.document_verification import (
    DocumentEvidenceRequest,
    DocumentVerificationRuleQuery,
    assess_document_evidence,
    is_integrity_checked_document_rule,
)
from policy_system.mcp_auth import MCPHTTPConfig
from policy_system.mcp_server import CataloguedMCPServer, create_mcp_server
from policy_system.navigator_services import AudienceLens
from policy_system.public_capabilities import JointCliffRequest, NoticeDraftRequest
from policy_system.verification import Z3DenialProof, prove_snap_denial_unsat_core


def create_policy_mcp_server(
    service_provider: Callable[[], Any],
    http_config: MCPHTTPConfig | None = None,
) -> CataloguedMCPServer:
    """Register MCP-only transports over the shared policy service."""
    instructions = (
        "Use the application's deterministic, citation-backed policy service. "
        "Never infer unverified rules. Household evaluation uses transient processing and "
        "does not write household inputs or results to the audit store. MCP may read "
        "source-backed document rules or assess a non-identifying fact candidate; it never "
        "accepts raw document files, OCR text, or names. Document uploads and staff review "
        "remain in the separately authenticated staff workspace."
    )
    server = create_mcp_server(
        name="Public Service Policy MCP",
        instructions=instructions,
        auth=http_config.auth_settings() if http_config else None,
        token_verifier=http_config.verifier() if http_config else None,
    )
    mcp = CataloguedMCPServer(
        server
    )

    @mcp.resource("policy://manual/{jurisdiction}/{slug}")
    def read_policy_chapter(jurisdiction: str, slug: str) -> str:
        """Reads a currently effective policy chapter and its source quote."""
        svc = service_provider()
        chapter = svc._repo.get_chapter_by_slug(
            slug=slug,
            as_of=date.today(),
            jurisdiction=jurisdiction,
        )
        if chapter is None:
            return f"NO_VERIFIED_AUTHORITY: No active chapter '{slug}' in '{jurisdiction}'."
        return (
            f"# {chapter.title}\n"
            f"- Program: {chapter.program}\n"
            f"- Jurisdiction: {chapter.jurisdiction_code}\n"
            f"- Citation: {chapter.citation}\n"
            f"- Effective From: {chapter.effective_from.isoformat()}\n\n"
            f"## Plain-Language Summary\n{chapter.public_summary}\n\n"
            f"## Practitioner Guidance\n{chapter.practitioner_guide}\n\n"
            f'## Verbatim Governing Authority\n> "{chapter.verbatim_authority}"'
        )

    @mcp.tool()
    def search_living_policy_manual(
        query: str,
        jurisdiction: str = "pa",
        as_of_date: str | None = None,
        audience: AudienceLens = "public",
        program: str | None = None,
    ) -> dict[str, Any]:
        """Searches verified bi-temporal policy manual chapters; fails closed when unverified."""
        svc = service_provider()
        result = svc.search_living_manual(
            query=query,
            jurisdiction=jurisdiction,
            as_of=date.fromisoformat(as_of_date) if as_of_date else date.today(),
            audience=audience,
            program=program,
        )
        return cast(dict[str, Any], jsonable_encoder(result))

    @mcp.tool()
    def evaluate_household_programs(payload: EvaluationRequest) -> dict[str, Any]:
        """Applies program rules and app-level result checks; no output is a benefits decision."""
        svc = service_provider()
        return cast(
            dict[str, Any],
            jsonable_encoder(svc.evaluate_household_ephemeral(payload)),
        )

    @mcp.tool()
    def assess_document_evidence_candidate(
        payload: DocumentEvidenceRequest,
    ) -> dict[str, Any]:
        """Checks a non-identifying candidate against stored source-linked requirements.

        Raw files, OCR text, names, and household records are not accepted through MCP.
        """
        svc = service_provider()
        rules = [
            rule
            for rule in svc._repo.list_document_verification_rules(
                program=payload.program,
                jurisdiction=payload.jurisdiction,
                as_of=payload.as_of_date,
                verification_purpose=payload.verification_purpose,
                case_stage=payload.case_stage,
            )
            if is_integrity_checked_document_rule(rule)
        ]
        result = assess_document_evidence(
            program=payload.program,
            jurisdiction=payload.jurisdiction,
            as_of_date=payload.as_of_date,
            verification_purpose=payload.verification_purpose,
            case_stage=payload.case_stage,
            document_type=payload.document_type,
            document_types=[payload.document_type],
            candidate_fields={
                "gross_pay_cents": payload.gross_pay_cents,
            },
            rules=rules,
        )
        return cast(dict[str, Any], jsonable_encoder(result))

    @mcp.tool()
    def get_document_verification_rules(
        payload: DocumentVerificationRuleQuery,
    ) -> dict[str, Any]:
        """Reads effective-dated document requirements and their source text without case data."""
        svc = service_provider()
        chapters = svc._repo.list_chapters(
            as_of=payload.as_of_date,
            jurisdiction=payload.jurisdiction,
            program=payload.program,
        )
        rules = (
            [
                rule
                for rule in svc._repo.list_document_verification_rules(
                    program=payload.program,
                    jurisdiction=payload.jurisdiction,
                    as_of=payload.as_of_date,
                    verification_purpose=payload.verification_purpose,
                    case_stage=payload.case_stage,
                )
                if is_integrity_checked_document_rule(rule)
            ]
            if chapters
            else []
        )
        return {
            "program": payload.program,
            "jurisdiction": payload.jurisdiction,
            "as_of_date": payload.as_of_date.isoformat(),
            "verification_purpose": payload.verification_purpose,
            "case_stage": payload.case_stage,
            "rules": cast(list[dict[str, Any]], jsonable_encoder(rules)),
            "status": "SOURCE_RULES_FOUND" if rules else "NO_VERIFIED_AUTHORITY",
        }

    @mcp.tool()
    def audit_pre_issuance_qc(payload: QCPreIssuanceRequest) -> dict[str, Any]:
        """Reports SNAP check flags or missing checks; it never authorizes benefit issuance."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.audit_pre_issuance(payload)))

    @mcp.tool()
    def ask_grounded_policy_navigator(payload: ChatRequest) -> dict[str, Any]:
        """Answers a policy question with primary-source quote and citation checks."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.run_grounded_chat(payload)))

    @mcp.tool()
    def analyze_joint_benefit_cliffs(payload: JointCliffRequest) -> dict[str, Any]:
        """Sweeps one confirmed wage input through the existing deterministic program rules."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.analyze_joint_cliffs(payload)))

    @mcp.tool()
    def generate_notice_draft(payload: NoticeDraftRequest) -> dict[str, Any]:
        """Builds a non-official, citation-linked draft from verified evaluator results."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.draft_notice(payload)))

    @mcp.tool()
    def prorate_initial_snap(payload: InitialProrationRequest) -> dict[str, Any]:
        """Calculates SNAP initial-month proration using an explicitly selected method."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.prorate_initial_snap(payload)))

    @mcp.tool()
    def prove_snap_denial(payload: DenialProofRequest) -> dict[str, Any]:
        """Runs the existing formal SNAP denial proof; other programs fail closed."""
        svc = service_provider()
        if payload.program != "SNAP":
            result = Z3DenialProof(
                solver_status="NO_VERIFIED_AUTHORITY",
                proof_explanation="The formal denial proof currently covers SNAP only.",
            )
        else:
            result = prove_snap_denial_unsat_core(
                svc._repo,
                payload.members,
                payload.case,
            )
        return cast(dict[str, Any], jsonable_encoder(result))

    @mcp.tool()
    def audit_parameter_windows(
        as_of_date: str | None = None, warn_days: int = 60
    ) -> dict[str, Any]:
        """Read all stored parameter windows, including expired and upcoming versions."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.parameter_windows(
            date.fromisoformat(as_of_date) if as_of_date else date.today(), warn_days
        )))

    @mcp.tool()
    def check_regulatory_sources(
        as_of_date: str | None = None, warn_days: int = 60, live: bool = False
    ) -> dict[str, Any]:
        """Read currency signals; live=True explicitly contacts official federal APIs."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.regulatory_sources(
            date.fromisoformat(as_of_date) if as_of_date else date.today(),
            warn_days,
            live=live,
        )))

    @mcp.tool()
    def verify_audit_hash_chain() -> dict[str, Any]:
        """Verifies the append-only audit hash chain; persistent stores require migration 003."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.verify_audit_chain()))

    return mcp
