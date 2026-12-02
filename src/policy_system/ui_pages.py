from __future__ import annotations

from html import escape
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import HTMLResponse

from policy_system.branding import AREAS, BrandConfiguration, area_for_path
from policy_system.tool_directory import TOOL_CARDS

UI_DIR = Path(__file__).resolve().parent / "ui"

_UI_NAV_ITEMS = (
    ("/", "Home"),
    ("/tasks", "Task directory"),
    ("/screener", "Household screener"),
    ("/chat", "Policy questions"),
    ("/navigator", "Policy manual"),
)

_UI_WORKSPACE_NAV_ITEMS = (
    ("/capabilities", "Capabilities"),
    ("/glossary", "Glossary"),
    ("/rule-map", "Compare versions"),
    ("/analysis", "Analysis tools"),
    ("/document-scan", "Document evidence check"),
    ("/pay-conversion", "Pay conversion"),
    ("/cliffs", "Income change comparison"),
    ("/notices", "Draft notices"),
    ("/proration", "Initial SNAP proration"),
    ("/denial-proof", "Denial proof check"),
    ("/pre-issuance", "Pre-issuance quality check"),
    ("/property-relief", "Property relief programs"),
    ("/studio", "Policy editor"),
    ("/staff", "Staff workspace"),
    ("/partners", "Partner workspace"),
    ("/developer", "Developer API"),
    ("/admin/brand-options", "Brand options"),
)


def _render_task_directory_fallback(branding: BrandConfiguration | None = None) -> str:
    groups: dict[str, list[dict[str, str]]] = {}
    for card in TOOL_CARDS:
        groups.setdefault(card["group"], []).append(card)
    rendered: list[str] = []
    for group, cards in groups.items():
        rendered.append(
            '<section class="task-group"><h3>' + escape(group) + "</h3>"
            '<ul class="task-list capability-list">'
        )
        for card in cards:
            area = area_for_path(card["href"].split("#")[0])
            identity = (
                '<p class="brand-directory-identity">' +
                escape(branding.for_area(area).service_name) + " · " + escape(AREAS[area]) + "</p>"
                if branding else ""
            )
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
                '<p class="who">' + escape(card["audience"]) + "</p>"
                '<p class="task-meta"><span class="access-label access-' +
                escape(access_type, quote=True) + '">' + escape(access_label) +
                "</span></p>" + access_detail + identity + "</article></li>"
            )
        rendered.append("</ul></section>")
    return "".join(rendered)


def render_ui_page(
    filename: str, active_path: str | None = None,
    *, branding: BrandConfiguration | None = None,
) -> HTMLResponse:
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

    branding = branding or BrandConfiguration()
    area = area_for_path(active_path)
    identity = branding.for_area(area)
    content = content.replace(
        '<html lang="en">',
        '<html lang="en" data-brand-palette="' + identity.palette +
        '" data-product-area="' + area +
        '" data-brand-typography="' + identity.typography +
        '" data-brand-treatment="' + identity.treatment + '">',
    )
    old_name = (
        'Living Policy Manual<span class="site-tagline">'
        'Tax and benefit rules, with the source for every figure</span>'
    )
    agency = (
        '<span class="brand-agency">' + escape(identity.agency_name) + "</span>"
        if getattr(branding.composition, area).direction == "agency" and identity.agency_name
        else ""
    )
    content = content.replace(
        old_name, agency + escape(identity.service_name) +
        '<span class="site-tagline">' + escape(identity.tagline) + "</span>",
    )
    # Titles remain task-first. The identity supplements, rather than replaces, task headings.
    title_start = content.index("<title>") + len("<title>")
    title_end = content.index("</title>", title_start)
    title = content[title_start:title_end].split(" | ")[0]
    content = content[:title_start] + title + " | " + escape(identity.service_name) + \
        content[title_end:]
    content = content.replace(
        "</head>", '<link rel="stylesheet" href="/static/brand-tokens.css" />'
        '<link rel="stylesheet" href="/static/branding.css" /></head>',
    )
    context = (
        '<div class="brand-context container" aria-label="Product area">'
        '<span>' + escape(identity.service_name) + "</span> / " + escape(AREAS[area]) + "</div>"
    )
    content = content.replace(placeholder, placeholder + context)

    def render_link(href: str, label: str) -> str:
        return (
            '<li><a href="' + escape(href, quote=True) + '"' +
            (' aria-current="page"' if href == active_path else "") +
            ' data-brand-direction="' + escape(getattr(
                branding.composition, area_for_path(href),
            ).direction, quote=True) + '">' + escape(label) + "</a></li>"
        )

    links = "".join(render_link(href, label) for href, label in _UI_NAV_ITEMS)
    workspace_links = "".join(
        render_link(href, label) for href, label in _UI_WORKSPACE_NAV_ITEMS
    )
    workspace_open = " open" if active_path in {
        href for href, _ in _UI_WORKSPACE_NAV_ITEMS
    } else ""
    navigation = (
        '<nav class="site-nav" id="site-nav" aria-label="Primary navigation">'
        '<div class="container"><ul class="primary-links">' + links +
        '<li class="workspace-nav"><details' + workspace_open + '>'
        '<summary>More tools and workspaces</summary>'
        '<ul class="workspace-links">' + workspace_links + "</ul>"
        "</details></li></ul></div></nav>"
    )
    content = content.replace(placeholder, navigation)
    if filename == "tasks.html":
        task_placeholder = "<!-- STATIC_TASK_DIRECTORY -->"
        if content.count(task_placeholder) != 1:
            raise HTTPException(
                status_code=500,
                detail="The task directory must contain one static fallback placeholder.",
            )
        content = content.replace(task_placeholder, _render_task_directory_fallback(branding))
        for card in TOOL_CARDS:
            area_name = area_for_path(card["href"].split("#")[0])
            label = branding.for_area(area_name).service_name + " · " + AREAS[area_name]
            content = content.replace(
                "<!-- TASK_BRAND_METADATA -->",
                '<span hidden data-task-href="' + escape(card["href"], quote=True) +
                '">' + escape(label) + "</span><!-- TASK_BRAND_METADATA -->",
            )
    if filename == "capabilities.html":
        content = content.replace(
            "<!-- STATIC_CAPABILITY_DIRECTORY -->", _render_task_directory_fallback(branding),
        )
    return HTMLResponse(content)
