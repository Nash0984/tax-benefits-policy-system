"""Policy Studio routes that check drafts against their sources before anyone publishes.

Same paths and methods as GitHub main: GET /api/v1/studio/status, POST /api/v1/studio/draft,
POST /api/v1/studio/check, and the Owner's live source check at POST /api/v1/staleness/sources.
Publishing stays at Navigator 4.4.0's POST /api/v1/studio/chapters.

FastAPI reads the PolicyService annotation at runtime, so this module imports it directly;
rules_corpus_routes imports this module only after the service module has loaded. The
service dependency is a default value because its provider is local to the router factory.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from policy_system.decide_eligibility.verification.prover_denial import ParameterConsistencyReport
from policy_system.read_and_change_rules.policy_sources.policy_authoring import (
    StudioCheckRequest,
    StudioDraftRequest,
    StudioDraftResponse,
    StudioStatusResponse,
)
from policy_system.web_app.policy_service import PolicyService
from policy_system.work_a_case.staff_principal import StaffPrincipal, require_staff_principal


def require_owner_role(
    principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
) -> StaffPrincipal:
    if principal.role != "owner":
        raise HTTPException(status_code=403, detail="Only the Owner may do this.")
    return principal


def create_policy_studio_router(service_provider: Callable[[], PolicyService]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/studio/status", response_model=StudioStatusResponse)
    def api_studio_status(
        svc: PolicyService = Depends(service_provider),
    ) -> StudioStatusResponse:
        return svc.policy_authoring.status()

    @router.post("/api/v1/studio/draft", response_model=StudioDraftResponse)
    def api_draft_studio_revision(
        req: StudioDraftRequest,
        principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
        svc: PolicyService = Depends(service_provider),
    ) -> StudioDraftResponse:
        # This step sends the rule text the Owner typed to an outside AI model.
        # The request must carry external_provider_consent=true, or nothing is sent.
        if principal.role != "owner":
            raise HTTPException(
                status_code=403, detail="Only the owner may draft policy revisions.",
            )
        try:
            return svc.policy_authoring.draft_revision(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.post("/api/v1/studio/check", response_model=ParameterConsistencyReport)
    def api_check_studio_parameters(
        req: StudioCheckRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> ParameterConsistencyReport:
        return svc.policy_authoring.check_revision(
            req.draft, req.parameter_candidates, req.candidate_params,
        )

    return router
