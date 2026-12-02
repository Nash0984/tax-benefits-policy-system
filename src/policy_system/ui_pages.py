from __future__ import annotations

from html import escape
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import HTMLResponse

from policy_system.tool_directory import TOOL_CARDS

UI_DIR = Path(__file__).resolve().parent / "ui"

_UI_NAV_ITEMS = (
    ("/", "Home"),
    ("/tasks", "Task directory"),
    ("/capabilities", "Capabilities"),
    ("/screener", "Household screener"),
    ("/chat", "Policy questions"),
    ("/navigator", "Policy manual"),
    ("/glossary", "Glossary"),
    ("/rule-map", "Compare versions"),
    ("/analysis", "Analysis tools"),
    ("/studio", "Policy editor"),
    ("/staff", "Staff workspace"),
    ("/partners", "Partner workspace"),
    ("/developer", "Developer API"),
)


def _render_task_directory_fallback() -> str:
    groups: dict[str, list[dict[str, str]]] = {}
    for card in TOOL_CARDS:
        groups.setdefault(card["group"], []).append(card)
    rendered: list[str] = []
    for group, cards in groups.items():
        rendered.append(
            '<section class="task-group"><h3>' + escape(group) + "</h3>"
            '<ul class="task-list">'
        )
        for card in cards:
            access_type = card["access_type"]
            access_label = {
                "public": "No sign-in",
                "protected": "Sign-in and assigned access",
                "mixed": "Access varies by action",
            }.get(access_type, "Access details unavailable")
            access_detail = (
                '<p class="field-hint">Access: ' + escape(card["access"]) + "</p>"
                if card["access"] != access_label else ""
            )
            rendered.append(
                "<li><article class=\"task-card\">"
                '<h4><a href="' + escape(card["href"], quote=True) + '">'
                + escape(card["title"]) + "</a></h4>"
                "<p>" + escape(card["description"]) + "</p>"
                '<p class="task-meta"><span class="access-label access-' +
                escape(access_type, quote=True) + '">' + escape(access_label) +
                "</span></p>" + access_detail + "</article></li>"
            )
        rendered.append("</ul></section>")
    return "".join(rendered)


def render_ui_page(filename: str, active_path: str | None = None) -> HTMLResponse:
    page_path = (UI_DIR / filename).resolve()
    if not page_path.is_relative_to(UI_DIR.resolve()) or not page_path.exists():
        raise HTTPException(
            status_code=500,
            detail=f"UI page '{filename}' is missing; refusing static fallback.",
        )
    content = page_path.read_text(encoding="utf-8")
    placeholder = "<!-- PRIMARY_NAV -->"
    if content.count(placeholder) != 1:
        raise HTTPException(
            status_code=500,
            detail=f"UI page '{filename}' must contain one primary navigation placeholder.",
        )
    if active_path is None:
        active_path = {
            "index.html": "/",
            "tasks.html": "/tasks",
            "capabilities.html": "/capabilities",
            "screener.html": "/screener",
            "chat.html": "/chat",
            "navigator.html": "/navigator",
            "glossary.html": "/glossary",
            "rule_map.html": "/rule-map",
            "analysis.html": "/analysis",
            "staff.html": "/staff",
            "studio.html": "/studio",
            "partners.html": "/partners",
            "developer.html": "/developer",
        }.get(filename)
    if active_path is None:
        raise HTTPException(
            status_code=500,
            detail=f"No navigation route is configured for '{filename}'.",
        )

    links = "".join(
        '<li><a href="' + href + '"' +
        (' aria-current="page"' if href == active_path else "") +
        ">" + label + "</a></li>"
        for href, label in _UI_NAV_ITEMS
    )
    navigation = (
        '<nav class="site-nav" id="site-nav" aria-label="Primary navigation">'
        '<div class="container"><ul>' + links + "</ul></div></nav>"
    )
    content = content.replace(placeholder, navigation)
    if filename == "tasks.html":
        task_placeholder = "<!-- STATIC_TASK_DIRECTORY -->"
        if content.count(task_placeholder) != 1:
            raise HTTPException(
                status_code=500,
                detail="The task directory must contain one static fallback placeholder.",
            )
        content = content.replace(task_placeholder, _render_task_directory_fallback())
    return HTMLResponse(content)
