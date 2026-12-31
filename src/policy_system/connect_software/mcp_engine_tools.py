"""MCP tools that GitHub main offered and 4.4.0 lacked, registered under main's names.

Clients written for main's MCP server keep working: `audit_parameter_windows` and
`prove_snap_denial` do what 4.4.0's `audit_parameter_windows_mcp` and
`prove_program_denial_unsat` do; `prorate_initial_snap` and `check_regulatory_sources` are new.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING, Any, cast

from fastapi.encoders import jsonable_encoder

from policy_system.connect_software.api_models import DenialProofRequest, ProrateInitialRequest
from policy_system.connect_software.mcp_protocol import CataloguedMCPServer
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.decide_eligibility.verification.prover_denial import (
    Z3DenialProof,
    prove_snap_denial_unsat_core,
)

if TYPE_CHECKING:
    from policy_system.web_app.policy_service import PolicyService


def register_engine_mcp_tools(
    mcp: CataloguedMCPServer,
    service_provider: Callable[[], PolicyService],
) -> None:
    @mcp.tool()
    def prorate_initial_snap(payload: ProrateInitialRequest) -> dict[str, Any]:
        """Prorates the first SNAP month by the agency's method (standard 30-day or exact month)."""
        svc = service_provider()
        return cast(dict[str, Any], jsonable_encoder(svc.prorate_initial_snap(payload)))

    @mcp.tool()
    def prove_snap_denial(payload: DenialProofRequest) -> dict[str, Any]:
        """Runs the formal SNAP denial proof; any other program returns NO_VERIFIED_AUTHORITY."""
        svc = service_provider()
        if payload.program != "SNAP":
            result = Z3DenialProof(
                solver_status="NO_VERIFIED_AUTHORITY",
                proof_explanation="The formal denial proof here covers SNAP only.",
            )
        else:
            result = prove_snap_denial_unsat_core(svc._repo, payload.members, payload.case)
        return cast(dict[str, Any], jsonable_encoder(result))

    @mcp.tool()
    def audit_parameter_windows(as_of_date: str | None = None, warn_days: int = 60) -> dict[str, Any]:
        """Reads every stored parameter window: active, expiring, expired, future, unverified."""
        svc = service_provider()
        as_of = date.fromisoformat(as_of_date) if as_of_date else today_in()
        return cast(
            dict[str, Any],
            jsonable_encoder(svc.audit_windows(as_of_date=as_of, warn_within_days=warn_days)),
        )

    @mcp.tool()
    def check_regulatory_sources(
        as_of_date: str | None = None, warn_days: int = 60, live: bool = False
    ) -> dict[str, Any]:
        """Reads source-currency signals; live=True asks eCFR and the Federal Register."""
        svc = service_provider()
        as_of = date.fromisoformat(as_of_date) if as_of_date else today_in()
        return cast(
            dict[str, Any],
            jsonable_encoder(
                svc.check_sources(
                    as_of_date=as_of,
                    warn_within_days=warn_days,
                    allow_offline_fallback=True,
                    live=live,
                )
            ),
        )
