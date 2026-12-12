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
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from policy_system.interfaces.policy_service import PolicyService
from policy_system.policy_sources.policy_authoring import (
    StudioCheckRequest,
    StudioDraftRequest,
    StudioDraftResponse,
    StudioStatusResponse,
)
from policy_system.rules.staleness import RegulatoryStalenessReport
from policy_system.security.staff_principal import StaffPrincipal, require_staff_principal
from policy_system.verification.prover import ParameterConsistencyReport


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

    @router.post("/api/v1/staleness/sources", response_model=RegulatoryStalenessReport)
    def api_owner_live_source_check(
        principal: Annotated[StaffPrincipal, Depends(require_owner_role)],
        as_of_date: Annotated[date | None, Query()] = None,
        warn_days: Annotated[int, Query(ge=0, le=3660)] = 60,
        svc: PolicyService = Depends(service_provider),
    ) -> RegulatoryStalenessReport:
        """Ask eCFR and the Federal Register now; report OFFLINE_SKIPPED if they cannot be reached."""
        return svc.check_sources(
            as_of_date=as_of_date or date.today(),
            warn_within_days=warn_days,
            allow_offline_fallback=True,
        )

    return router
