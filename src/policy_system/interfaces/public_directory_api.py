"""Public directory APIs: tool cards, official next steps, the integration catalog, navigator
service guidance and the build revision. None of them reads or stores household facts."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request

from policy_system.interfaces.navigator_services import NAVIGATOR_SERVICES, NavigatorGuidance
from policy_system.interfaces.official_next_steps import (
    VERIFIED_REFERRALS,
    ReferralItem,
    ReferralResponse,
    uncovered_jurisdiction_message,
)
from policy_system.interfaces.tool_directory import load_tool_directory

_OPERATIONS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_OWNER_PATHS = {
    "/api/v1/admin/branding",
    "/api/v1/studio/draft",
    "/api/v1/studio/chapters",
    "/api/v1/studio/imported-sources",
    "/api/v1/studio/axiom-corpus",
    "/api/v1/studio/axiom-corpus/source-file",
}


def _access_for(path: str, method: str) -> str:
    if path == "/api/v1/staff/config":
        return "Public setup information"
    if path.startswith("/api/v1/staff/"):
        return "Auth0 sign-in and an assigned staff role"
    if path.startswith("/api/v1/partners/"):
        return "Auth0 sign-in and partner or agency access"
    if path in _OWNER_PATHS or (path == "/api/v1/staleness/sources" and method == "POST"):
        return "Auth0 sign-in as Owner in the platform-owner organization"
    return "Public"


def _mcp_tool_names(mcp: Any) -> list[str]:
    """Tool names from FastMCP or from the built-in JSON-RPC server."""
    if hasattr(mcp, "list_tools_payload"):
        return [str(tool["name"]) for tool in mcp.list_tools_payload()]
    return [str(tool.name) for tool in mcp._tool_manager.list_tools()]


def _mcp_resource_templates(mcp: Any) -> list[str]:
    if hasattr(mcp, "_resource_templates"):
        return [str(item.uri_template) for item in mcp._resource_templates]
    return [str(item.uri_template) for item in mcp._resource_manager.list_templates()]


def create_public_directory_router(
    service_provider: Callable[[], Any], mcp: Any,
) -> APIRouter:
    router = APIRouter()

    def cards() -> list[dict[str, Any]]:
        return list(load_tool_directory(service_provider()._repo).cards)

    @router.get("/api/build")
    def api_build_info() -> dict[str, str | None]:
        git_commit = (
            os.environ.get("RENDER_GIT_COMMIT")
            or os.environ.get("RAILWAY_GIT_COMMIT_SHA")
            or None
        )
        return {
            "git_commit": git_commit,
            "status": "available" if git_commit is not None else "unavailable",
        }

    @router.get("/api/v1/capabilities")
    def api_capability_cards() -> list[dict[str, Any]]:
        return cards()

    @router.get("/api/v1/tasks")
    def api_task_cards() -> list[dict[str, Any]]:
        return cards()

    @router.get("/api/v1/next-steps", response_model=ReferralResponse)
    def api_next_steps(
        jurisdiction: Annotated[str, Query(min_length=2, max_length=12)],
        program: Annotated[str, Query(min_length=1, max_length=120)] = "*",
    ) -> ReferralResponse:
        known = service_provider()._repo.list_jurisdictions()
        code = jurisdiction.strip().lower()
        if code not in {item.code for item in known}:
            raise HTTPException(
                status_code=404,
                detail=uncovered_jurisdiction_message(
                    code or jurisdiction,
                    [f"{item.name} ({item.code})" for item in known],
                    "verified next steps",
                ),
            )
        normalized = re.sub(r"\s+", " ", program.strip().lower())

        def matching(where: str, which: str) -> list[dict[str, str]]:
            return [
                item for item in VERIFIED_REFERRALS
                if item["jurisdiction"] == where and item["program"] == which
            ]

        exact = matching(code, normalized)
        if not exact and normalized != "*":
            exact = matching("us", normalized)
        general = matching(code, "*") or matching("us", "*")
        return ReferralResponse(
            jurisdiction=code,
            program=program.strip(),
            referrals=[ReferralItem.model_validate(item) for item in exact or general],
            message=(
                "Official next step verified for this program and jurisdiction."
                if exact
                else "No program-specific link is verified here. These official sources can "
                     "help locate the right agency."
            ),
        )

    @router.get("/api/v1/integration-catalog")
    def api_integration_catalog(request: Request) -> dict[str, Any]:
        rest = []
        for path, path_item in request.app.openapi()["paths"].items():
            methods = sorted(m.upper() for m in path_item if m.upper() in _OPERATIONS)
            if not path.startswith("/api/v1/") or not methods:
                continue
            rest.append({
                "path": path,
                "methods": methods,
                "operations": [
                    {"method": method, "access": _access_for(path, method)} for method in methods
                ],
                "access": "; ".join(sorted({_access_for(path, method) for method in methods})),
            })
        rest.sort(key=lambda item: (item["path"], item["methods"]))
        return {
            "rest": rest,
            "rest_docs": "/docs",
            "mcp_transport": "stdio",
            "mcp_command": "policy-system mcp",
            "mcp_http_endpoint": None,
            "mcp_http_status": "Not configured",
            "mcp_http_required_scope": None,
            "mcp_tools": _mcp_tool_names(mcp),
            "mcp_resources": _mcp_resource_templates(mcp),
        }

    @router.get("/api/v1/navigator/services", response_model=list[NavigatorGuidance])
    def api_navigator_services() -> list[NavigatorGuidance]:
        return [item.model_copy(deep=True) for item in NAVIGATOR_SERVICES.values()]

    return router
