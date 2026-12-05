"""HTML pages, their existing entry-point redirects, and public static assets."""

from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.routing import APIRoute
from starlette.routing import Match
from starlette.types import Scope

from policy_system.ui_pages import UI_DIR

_STATIC_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


class _StoredSectionRoute(APIRoute):
    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        path = scope.get("path", "")
        if scope["type"] != "http" or path.count("/") != 1 or len(path) < 2:
            return Match.NONE, {}
        if path not in scope["app"].state.goal_section_paths():
            return Match.NONE, {}
        return super().matches(scope)


def create_web_router(
    render_page: Callable[[str, str | None], HTMLResponse],
) -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    def ui_overview() -> HTMLResponse:
        return render_page("index.html", None)

    @router.get("/capabilities", response_class=HTMLResponse)
    def ui_capabilities() -> HTMLResponse:
        return render_page("capabilities.html", None)

    @router.get("/tasks", response_class=HTMLResponse)
    def ui_tasks() -> HTMLResponse:
        return render_page("tasks.html", None)

    def ui_goal_section(request: Request) -> HTMLResponse:
        return render_page("goal.html", request.url.path)

    # Goal sections live in the database, so their paths cannot be decorators. The route
    # matches a single-segment path only when it is currently a stored section.
    router.routes.append(
        _StoredSectionRoute(
            "/{section_slug}", ui_goal_section, methods=["GET"], response_class=HTMLResponse,
        )
    )

    @router.get("/glossary", response_class=HTMLResponse)
    def ui_glossary() -> HTMLResponse:
        return render_page("glossary.html", None)

    @router.get("/analysis", response_class=HTMLResponse)
    def ui_analysis() -> HTMLResponse:
        return render_page("analysis.html", "/analysis")

    @router.get("/document-scan", response_class=HTMLResponse)
    @router.get("/pay-conversion", response_class=HTMLResponse)
    @router.get("/cliffs", response_class=HTMLResponse)
    @router.get("/notices", response_class=HTMLResponse)
    @router.get("/proration", response_class=HTMLResponse)
    @router.get("/denial-proof", response_class=HTMLResponse)
    @router.get("/pre-issuance", response_class=HTMLResponse)
    @router.get("/property-relief", response_class=HTMLResponse)
    def ui_analysis_tool() -> HTMLResponse:
        return render_page("analysis.html", "/analysis")

    @router.get("/developer", response_class=HTMLResponse)
    def ui_developer() -> HTMLResponse:
        return render_page("developer.html", None)

    @router.get("/staff", response_class=HTMLResponse)
    def ui_staff_workspace() -> HTMLResponse:
        return render_page("staff.html", None)

    @router.get("/staff/documents", response_class=HTMLResponse)
    @router.get("/staff/case-reviews", response_class=HTMLResponse)
    @router.get("/staff/qc-exports", response_class=HTMLResponse)
    def ui_staff_task(request: Request) -> HTMLResponse:
        return render_page("staff.html", request.url.path)

    @router.get("/documents")
    def ui_documents() -> RedirectResponse:
        return RedirectResponse("/staff#document-work")

    @router.get("/review-queue")
    def ui_review_queue() -> RedirectResponse:
        return RedirectResponse("/staff#review-work")

    @router.get("/chat", response_class=HTMLResponse)
    def ui_chat() -> HTMLResponse:
        return render_page("chat.html", None)

    @router.get("/navigator", response_class=HTMLResponse)
    def ui_navigator() -> HTMLResponse:
        return render_page("navigator.html", None)

    @router.get("/rule-map", response_class=HTMLResponse)
    def ui_rule_map() -> HTMLResponse:
        return render_page("rule_map.html", None)

    @router.get("/screener", response_class=HTMLResponse)
    def ui_screener() -> HTMLResponse:
        return render_page("screener.html", None)

    @router.get("/studio", response_class=HTMLResponse)
    def ui_studio() -> HTMLResponse:
        return render_page("studio.html", None)

    @router.get("/static/{asset_name}")
    def ui_static_asset(asset_name: str) -> Response:
        static_root = (UI_DIR / "static").resolve()
        asset_path = (static_root / asset_name).resolve()
        if not asset_path.is_relative_to(static_root) or not asset_path.is_file():
            raise HTTPException(status_code=404, detail=f"Asset not found: {asset_name}")
        media_type = _STATIC_MIME_TYPES.get(asset_path.suffix.lower(), "text/plain; charset=utf-8")
        return Response(content=asset_path.read_text(encoding="utf-8"), media_type=media_type)

    return router
