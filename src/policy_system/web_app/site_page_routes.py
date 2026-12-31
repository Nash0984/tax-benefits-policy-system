"""Server-rendered product pages, journey entry points, and static files.

Every page renders inside the shared shell (templates/layout.html). The 4.4.0 pages that answer
the same paths (/, /navigator, /chat, /screener, /cliffs, /notices, /studio, /staff, /partners,
/documents, /review-queue, /glossary) keep their own handlers in web_ui.py.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.routing import APIRoute
from starlette.routing import Match
from starlette.types import Scope

from policy_system.connect_software.tool_directory import load_tool_directory
from policy_system.web_app.brand_settings import AREAS, area_for_path, read_brand_configuration
from policy_system.web_app.site_pages import (
    STATIC_DIR,
    build_page_environment,
    build_site_shell,
    render_site_page,
    render_task_directory,
)

_STATIC_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".md": "text/markdown; charset=utf-8",
}
_TEXT_SUFFIXES = {".css", ".js", ".md"}
_ANALYSIS_PATHS = (
    "/document-scan", "/pay-conversion", "/proration", "/denial-proof", "/pre-issuance",
    "/property-relief",
)
NO_STORE = "no-store, private"


class _StoredSectionRoute(APIRoute):
    """Matches a one-segment legacy path while it has a stored journey redirect."""

    section_paths: Callable[[], frozenset[str]] = staticmethod(lambda: frozenset())

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        path = scope.get("path", "")
        if scope["type"] != "http" or path.count("/") != 1 or len(path) < 2:
            return Match.NONE, {}
        if path not in self.section_paths():
            return Match.NONE, {}
        return super().matches(scope)


def create_site_page_router(service_provider: Callable[[], Any]) -> APIRouter:
    router = APIRouter()
    env = build_page_environment()

    def repo() -> Any:
        return service_provider()._repo

    def page(
        template: str, active_path: str, context: dict[str, Any] | None = None,
        *, no_store: bool = False,
    ) -> HTMLResponse:
        repository = repo()
        branding = read_brand_configuration(repository)
        values = dict(context or {})
        values["site"] = build_site_shell(repository, active_path, branding=branding)
        response = render_site_page(
            env, template, values, repo=repository, active_path=active_path, branding=branding,
        )
        if no_store:
            response.headers["Cache-Control"] = NO_STORE
            response.headers["Pragma"] = "no-cache"
        return response

    @router.get("/capabilities", response_class=HTMLResponse)
    def ui_capabilities() -> HTMLResponse:
        return page("capabilities.html", "/capabilities")

    @router.get("/tasks", response_class=HTMLResponse)
    def ui_tasks() -> HTMLResponse:
        repository = repo()
        directory = load_tool_directory(repository)
        branding = read_brand_configuration(repository)
        metadata = []
        for card in directory.cards:
            area = area_for_path(card["href"].split("#")[0])
            metadata.append({
                "href": card["href"],
                "label": branding.for_area(area).service_name + " \u00b7 " + AREAS[area],
            })
        return page("tasks.html", "/tasks", {
            "task_directory": render_task_directory(directory, branding),
            "task_brand_metadata": metadata,
        })

    @router.get(
        "/journeys/{journey_slug}",
        response_class=HTMLResponse,
        response_model=None,
    )
    def ui_product_journey(journey_slug: str, request: Request) -> HTMLResponse | RedirectResponse:
        directory = load_tool_directory(repo())
        redirect_to = directory.redirect_for_path(request.url.path)
        if redirect_to:
            query = request.url.query
            destination = redirect_to + (f"?{query}" if query else "")
            return RedirectResponse(destination, status_code=307)
        journey_path = f"/journeys/{journey_slug}"
        journey = next(
            (item for item in directory.product_journeys if item["path"] == journey_path),
            None,
        )
        if journey is None:
            raise HTTPException(status_code=404, detail="This product journey does not exist.")
        return page("product_journey.html", journey_path, {"journey": journey})

    def ui_goal_section(request: Request) -> RedirectResponse:
        directory = load_tool_directory(repo())
        redirect_to = directory.redirect_for_path(request.url.path)
        if not redirect_to:
            raise HTTPException(status_code=404, detail="This product entry point does not exist.")
        query = request.url.query
        destination = redirect_to + (f"?{query}" if query else "")
        return RedirectResponse(destination, status_code=307)

    def stored_section_paths() -> frozenset[str]:
        directory = load_tool_directory(repo())
        return frozenset(
            item["path"] for item in directory.goal_sections
            if directory.redirect_for_path(item["path"])
        )

    section_route = _StoredSectionRoute(
        "/{section_slug}", ui_goal_section, methods=["GET"],
        response_class=HTMLResponse, response_model=None,
    )
    section_route.section_paths = stored_section_paths
    router.routes.append(section_route)

    @router.get("/analysis", response_class=HTMLResponse, response_model=None)
    def ui_analysis(request: Request) -> HTMLResponse | RedirectResponse:
        redirect_to = load_tool_directory(repo()).redirect_for_path(request.url.path)
        if redirect_to:
            query = request.url.query
            destination = redirect_to + (f"?{query}" if query else "")
            return RedirectResponse(destination, status_code=307)
        return page("analysis.html", "/analysis", no_store=True)

    def ui_analysis_tool(request: Request) -> HTMLResponse:
        # Each focused tool opens the analysis page on its own task and nav entry.
        return page("analysis.html", request.url.path, no_store=True)

    for tool_path in _ANALYSIS_PATHS:
        router.add_api_route(
            tool_path, ui_analysis_tool, methods=["GET"], response_class=HTMLResponse,
        )

    @router.get("/developer", response_class=HTMLResponse)
    def ui_developer() -> HTMLResponse:
        return page("developer.html", "/developer")

    def ui_staff_task(request: Request) -> HTMLResponse:
        directory = load_tool_directory(repo())
        title, view = directory.staff_pages[request.url.path]
        return page("staff_task_workspace.html", request.url.path, {
            "staff_title": title, "staff_view": view,
        }, no_store=True)

    for staff_path in ("/staff/documents", "/staff/case-reviews", "/staff/qc-exports"):
        router.add_api_route(
            staff_path, ui_staff_task, methods=["GET"], response_class=HTMLResponse,
        )

    @router.get("/studio/imported-sources", response_class=HTMLResponse)
    def ui_imported_source_comparison() -> HTMLResponse:
        return page("imported_source_comparison.html", "/studio/imported-sources", no_store=True)

    etag_cache: dict[tuple[str, int, int], str] = {}

    @router.get("/static/{asset_name:path}")
    def ui_static_asset(asset_name: str, request: Request) -> Response:
        # The path may reach into subfolders (the vendored USWDS package), never out of the root.
        static_root = STATIC_DIR.resolve()
        asset_path = (static_root / asset_name).resolve()
        if not asset_path.is_relative_to(static_root) or not asset_path.is_file():
            raise HTTPException(status_code=404, detail=f"Asset not found: {asset_name}")
        suffix = asset_path.suffix.lower()
        media_type = _STATIC_MIME_TYPES.get(suffix, "text/plain; charset=utf-8")
        stat = asset_path.stat()
        cache_key = (str(asset_path), stat.st_mtime_ns, stat.st_size)
        etag = etag_cache.get(cache_key)
        content: bytes | None = None
        if etag is None:
            content = (
                asset_path.read_text(encoding="utf-8").encode("utf-8")
                if suffix in _TEXT_SUFFIXES or suffix not in _STATIC_MIME_TYPES
                else asset_path.read_bytes()
            )
            etag = f'"{hashlib.sha256(content).hexdigest()[:16]}"'
            if len(etag_cache) >= 256:
                etag_cache.clear()
            etag_cache[cache_key] = etag
        cache_control = (
            "public, max-age=86400"
            if "/" in asset_name
            else "public, max-age=3600, must-revalidate"
        )
        headers = {"Cache-Control": cache_control, "ETag": etag}
        if_none_match = request.headers.get("if-none-match", "")
        if if_none_match:
            candidates = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
            if "*" in candidates or etag in candidates:
                return Response(status_code=304, headers=headers)
        if content is None:
            content = (
                asset_path.read_text(encoding="utf-8").encode("utf-8")
                if suffix in _TEXT_SUFFIXES or suffix not in _STATIC_MIME_TYPES
                else asset_path.read_bytes()
            )
        return Response(content=content, media_type=media_type, headers=headers)

    return router
