"""Public directory APIs: tool cards, official next steps, the integration catalog, navigator
service guidance and the build revision. None of them reads or stores household facts."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.routing import APIRoute

from policy_system.interfaces.navigator_services import NAVIGATOR_SERVICES, NavigatorGuidance
from policy_system.interfaces.official_next_steps import (
    VERIFIED_REFERRALS,
    ReferralItem,
    ReferralResponse,
    uncovered_jurisdiction_message,
)
from policy_system.interfaces.tool_directory import load_tool_directory
from policy_system.security.mcp_sign_in import MCP_REQUIRED_SCOPE, MCPHTTPConfig

_OPERATIONS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_OWNER_CHECKS = {"require_source_owner", "require_owner_role", "require_brand_admin"}
_PUBLIC = "Public"
# Routes whose Owner check runs inside the handler, so their dependencies do not show it.
_OWNER_CHECKED_IN_HANDLER = {("/api/v1/studio/draft", "POST")}


def _dependency_names(dependant: Any) -> set[str]:
    names: set[str] = set()
    for dep in getattr(dependant, "dependencies", []):
        call = getattr(dep, "call", None)
        if call is not None:
            names.add(f"{getattr(call, '__module__', '')}.{getattr(call, '__name__', '')}")
        names |= _dependency_names(dep)
    return names


def _endpoint_checks_agency_sign_in(endpoint: Any) -> bool:
    try:
        source = inspect.getsource(endpoint)
    except (OSError, TypeError):
        return False
    return "authorize_optional_request" in source or "authorize_request(" in source


def _api_routes(routes: list[Any]) -> list[APIRoute]:
    """Every APIRoute, including those inside routers that FastAPI keeps as included routers."""
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
            continue
        original = getattr(route, "original_router", None)
        if original is not None:
            found.extend(_api_routes(list(original.routes)))
    return found


def _access_for_route(route: APIRoute, method: str) -> str:
    """Describe who may call a route, read from the checks the route itself runs."""
    path = route.path
    if path == "/api/v1/staff/config":
        return "Public setup information"
    if path == "/api/v1/studio/chapters" and method == "POST":
        return "Auth0 Owner in the platform-owner organization, or agency administrator sign-in (AAL3)"
    if path == "/api/v1/staleness/sources" and method == "POST":
        return "Agency administrator sign-in (AAL2) or Auth0 Owner in the platform-owner organization"
    names = _dependency_names(route.dependant)
    short = {name.rsplit(".", 1)[-1] for name in names}
    if short & _OWNER_CHECKS or (path, method) in _OWNER_CHECKED_IN_HANDLER:
        return "Owner sign-in in the platform-owner organization"
    if "policy_system.security.staff_principal.require_staff_principal" in names:
        return "Staff sign-in (Auth0, or agency sign-in at the role's level) with an approved staff role"
    if any(name.startswith("policy_system.security.staff_access.") for name in names):
        return "Auth0 sign-in and an assigned staff role"
    if _endpoint_checks_agency_sign_in(route.endpoint):
        return "Agency sign-in (OIDC); signed-out requests get public results or are refused"
    return _PUBLIC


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
    service_provider: Callable[[], Any],
    mcp: Any,
    mcp_http_config: MCPHTTPConfig | None = None,
) -> APIRouter:
    router = APIRouter()

    def cards() -> list[dict[str, Any]]:
        return list(load_tool_directory(service_provider()._repo).cards)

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
        by_path: dict[str, dict[str, str]] = {}
        for route in _api_routes(list(request.app.routes)):
            if not route.include_in_schema or not route.path.startswith("/api/v1/"):
                continue
            for method in sorted(m for m in (route.methods or set()) if m in _OPERATIONS):
                # The first route registered for a method is the one FastAPI serves.
                by_path.setdefault(route.path, {}).setdefault(
                    method, _access_for_route(route, method),
                )
        rest = []
        for path, access in by_path.items():
            methods = sorted(access)
            rest.append({
                "path": path,
                "methods": methods,
                "operations": [{"method": m, "access": access[m]} for m in methods],
                "access": "; ".join(sorted(set(access.values()))),
            })
        rest.sort(key=lambda item: (item["path"], item["methods"]))
        return {
            "rest": rest,
            "rest_docs": "/docs",
            "mcp_transport": "stdio and streamable HTTP" if mcp_http_config else "stdio",
            "mcp_command": "policy-system mcp",
            "mcp_http_endpoint": mcp_http_config.resource_url if mcp_http_config else None,
            "mcp_http_status": "OAuth sign-in required" if mcp_http_config else "Not configured",
            "mcp_http_required_scope": MCP_REQUIRED_SCOPE if mcp_http_config else None,
            "mcp_tools": _mcp_tool_names(mcp),
            "mcp_resources": _mcp_resource_templates(mcp),
        }

    @router.get("/api/v1/navigator/services", response_model=list[NavigatorGuidance])
    def api_navigator_services() -> list[NavigatorGuidance]:
        return [item.model_copy(deep=True) for item in NAVIGATOR_SERVICES.values()]

    return router
