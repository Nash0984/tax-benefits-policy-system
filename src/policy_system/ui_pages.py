from __future__ import annotations

from html import escape
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import HTMLResponse

from policy_system.branding import AREAS, BrandConfiguration, area_for_path
from policy_system.tool_directory import GOAL_SECTIONS, STAFF_PAGES, TOOL_CARDS, cards_for_goal

UI_DIR = Path(__file__).resolve().parent / "ui"

_UI_NAV_ITEMS = tuple((section["path"], section["nav"]) for section in GOAL_SECTIONS)

_UI_WORKSPACE_NAV_ITEMS = (
    ("/", "Home"),
    ("/tasks", "All tools and workspaces"),
    ("/capabilities", "Service coverage and access"),
    ("/screener", "Household screener"),
    ("/chat", "Policy questions"),
    ("/navigator", "Policy manual"),
    ("/glossary", "Glossary"),
    ("/rule-map", "Compare versions"),
    ("/analysis", "Analysis tools"),
    ("/document-scan", "Scan and review documents"),
    ("/pay-conversion", "Pay conversion"),
    ("/cliffs", "Income change comparison"),
    ("/notices", "Draft notices"),
    ("/proration", "Initial SNAP proration"),
    ("/denial-proof", "Denial proof check"),
    ("/pre-issuance", "Pre-issuance quality check"),
    ("/property-relief", "Property relief programs"),
    ("/studio", "Policy editor"),
    ("/studio/imported-sources", "Imported policy source comparison"),
    ("/staff", "Staff workspace"),
    ("/staff/documents", "Staff document review"),
    ("/staff/case-reviews", "Sampled cases and corrections"),
    ("/staff/qc-exports", "USDA QC exports"),
    ("/partners", "Partner workspace"),
    ("/developer", "API and MCP access"),
    ("/admin/brand-options", "Platform brand administration"),
)


def _render_task_directory_fallback(
    branding: BrandConfiguration | None = None,
    cards: list[dict[str, str]] | None = None,
) -> str:
    groups: dict[str, list[dict[str, str]]] = {}
    for card in TOOL_CARDS if cards is None else cards:
        groups.setdefault(card["group"] if cards is None else "Choose a task", []).append(card)
    rendered: list[str] = []
    for group, cards in groups.items():
        # Section pages have no outer directory heading.
        heading_level = 2 if len(groups) == 1 and group == "Choose a task" else 3
        card_level = heading_level + 1
        rendered.append(
            f'<section class="task-group"><h{heading_level}>' + escape(group)
            + f"</h{heading_level}>"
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
                f'<h{card_level}><a href="' + escape(card["href"], quote=True) + '">'
                + escape(card["title"]) + f"</a></h{card_level}>"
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
    if filename == "goal.html":
        section = next((item for item in GOAL_SECTIONS if item["path"] == active_path), None)
        if section is None:
            raise HTTPException(status_code=404, detail="This task section does not exist.")
        content = content.replace(
            "<!-- GOAL_BREADCRUMB -->",
            '<a href="/">Home</a> / ' + escape(section["title"]),
        )
        content = content.replace("<!-- GOAL_TITLE -->", escape(section["title"]))
        content = content.replace("<!-- GOAL_DESCRIPTION -->", escape(section["description"]))
        content = content.replace(
            "<!-- GOAL_TASKS -->",
            _render_task_directory_fallback(branding, cards_for_goal(section["title"])),
        )
        content = content.replace(
            "<!-- RELATED_GOALS -->",
            "".join(
                '<li><a href="' + escape(item["path"], quote=True) + '">'
                + escape(item["title"]) + "</a></li>"
                for item in GOAL_SECTIONS if item["path"] in section["related"]
            ),
        )
    if filename == "staff.html" and active_path in STAFF_PAGES:
        staff_title, view = STAFF_PAGES[active_path]
        content = content.replace("<body>", '<body data-staff-view="' + view + '">')
        content = content.replace(
            "<h1>Protected staff workspace</h1>", "<h1>" + escape(staff_title) + "</h1>",
        )
        content = content.replace(
            "<title>Protected staff workspace", "<title>" + escape(staff_title),
        )
    area = area_for_path(active_path)
    identity = branding.for_area(area)
    content = content.replace(
        '<html lang="en">',
        '<html lang="en" data-brand-palette="' + identity.palette +
        '" data-product-area="' + area +
        '" data-brand-typography="' + identity.typography +
        '" data-brand-treatment="' + identity.treatment + '">',
    )
    agency = (
        '<span class="brand-agency">' + escape(identity.agency_name) + "</span>"
        if getattr(branding.composition, area).direction == "agency" and identity.agency_name
        else ""
    )
    if identity.acronym and identity.expanded_name:
        prefix, acronym, suffix = identity.service_name.partition(identity.acronym)
        home_before = (
            '<a class="site-name" href="/">' + escape(prefix) + "</a>"
            if prefix else ""
        )
        name_after = (
            '<span class="brand-name-suffix">' + escape(suffix) + "</span>"
            if prefix and suffix else
            '<a class="site-name" href="/">' + escape(suffix) + "</a>"
            if suffix else
            '<a class="site-name brand-home-link" href="/">Home</a>'
            if not prefix else ""
        )
        identity_markup = (
            '<div class="brand-lockup">' + agency + home_before +
            '<details class="brand-explainer" data-brand-explainer>'
            '<summary aria-controls="brand-explanation-' + escape(area, quote=True) +
            '" aria-describedby="brand-explanation-' + escape(area, quote=True) + '">' +
            escape(acronym) + "</summary>"
            '<div class="brand-explanation" id="brand-explanation-' +
            escape(area, quote=True) + '"><strong>' + escape(identity.expanded_name) +
            "</strong>" +
            ('<p>' + escape(identity.description) + "</p>" if identity.description else "") +
            "</div></details>" +
            name_after +
            '<span class="site-tagline">' + escape(identity.tagline) + "</span></div>"
        )
    else:
        identity_markup = (
            agency + '<a class="site-name" href="/">' + escape(identity.service_name) +
            '<span class="site-tagline">' + escape(identity.tagline) + "</span></a>"
        )
    content = content.replace(
        '<a class="site-name" href="/">Living Policy Manual<span class="site-tagline">'
        'Tax and benefit rules, with the source for every figure</span></a>',
        identity_markup,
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
    area_label = "Brand administration" if active_path == "/admin/brand-options" else AREAS[area]
    context = (
        '<div class="brand-context container" aria-label="Product area">'
        '<span>' + escape(identity.service_name) + "</span> / " + escape(area_label) + "</div>"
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
    navigation = (
        '<nav class="site-nav" id="site-nav" aria-label="Primary navigation">'
        '<div class="container"><ul class="primary-links">' + links +
        '<li class="workspace-nav"><details>'
        '<summary>All tools</summary>'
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
