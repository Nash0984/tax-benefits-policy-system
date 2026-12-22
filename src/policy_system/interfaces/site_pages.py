"""The one page shell every page shares: brand identity, navigation, product area and footer.

Every page is a Jinja template that extends ``templates/layout.html``. This module builds the
``site`` values that layout reads (brand name and colors for the page's product area, the goal
sections and "All tools" menu from migration 014, and which link is the current page), and
renders a page with them.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any

import jinja2
from fastapi.responses import HTMLResponse
from markupsafe import Markup

from policy_system import __version__
from policy_system.interfaces.brand_settings import (
    AREAS,
    BrandConfiguration,
    area_for_path,
    read_brand_configuration,
)
from policy_system.interfaces.tool_directory import ToolDirectory, load_tool_directory
from policy_system.settings import PACKAGE_DIR

STATIC_DIR = PACKAGE_DIR / "static"
TEMPLATES_DIR = PACKAGE_DIR / "templates"

# The navigation path of each server-rendered page, keyed by the page name it renders with.
PAGE_PATHS: dict[str, str] = {
    "overview": "/",
    "chat": "/chat",
    "navigator": "/navigator",
    "rule_map": "/rule-map",
    "screener": "/screener",
    "cliffs": "/cliffs",
    "documents": "/documents",
    "tax_consent": "/tax-consent",
    "review_queue": "/review-queue",
    "notices": "/notices",
    "studio": "/studio",
    "staff": "/staff",
    "partners": "/partners",
    "sign_in": "/sign-in",
    "glossary": "/glossary",
}


@dataclass(frozen=True)
class NavigationLink:
    href: str
    label: str
    current: bool
    direction: str
    section_active: bool = False


@dataclass(frozen=True)
class BreadcrumbItem:
    label: str
    href: str | None = None


@dataclass(frozen=True)
class NavigationGroup:
    heading: str
    links: tuple[NavigationLink, ...]


_PUBLIC_GOAL_PATHS: frozenset[str] = frozenset({
    "/benefits",
    "/documents-and-income",
    "/understand-policy",
})

_STAFF_GOAL_PATHS: frozenset[str] = frozenset({
    "/case-review",
    "/partner-certifications",
    "/maintain-policy",
})

_PARENT_GOAL_FOR_PATH: dict[str, str] = {
    "/benefits": "/benefits",
    "/screener": "/benefits",
    "/cliffs": "/benefits",
    "/property-relief": "/benefits",
    "/documents-and-income": "/documents-and-income",
    "/document-scan": "/documents-and-income",
    "/documents": "/documents-and-income",
    "/pay-conversion": "/documents-and-income",
    "/tax-consent": "/documents-and-income",
    "/understand-policy": "/understand-policy",
    "/chat": "/understand-policy",
    "/navigator": "/understand-policy",
    "/glossary": "/understand-policy",
    "/rule-map": "/understand-policy",
    "/case-review": "/case-review",
    "/staff": "/case-review",
    "/staff/documents": "/case-review",
    "/staff/case-reviews": "/case-review",
    "/staff/qc-exports": "/case-review",
    "/review-queue": "/case-review",
    "/notices": "/case-review",
    "/proration": "/case-review",
    "/denial-proof": "/case-review",
    "/pre-issuance": "/case-review",
    "/partner-certifications": "/partner-certifications",
    "/partners": "/partner-certifications",
    "/maintain-policy": "/maintain-policy",
    "/studio": "/maintain-policy",
    "/studio/imported-sources": "/maintain-policy",
}

_STAFF_MODE_EXTRA_PATHS: frozenset[str] = frozenset({
    "/developer",
    "/admin/brand-options",
})

_ALL_TOOLS_HIGHLIGHT_PATHS: frozenset[str] = frozenset({
    "/tasks",
    "/capabilities",
    "/analysis",
    "/developer",
    "/admin/brand-options",
})

_WORKSPACE_NAV_GROUPS: tuple[tuple[str, frozenset[str]], ...] = (
    ("Directory", frozenset({"/", "/tasks", "/capabilities", "/analysis"})),
    (
        "Public tools",
        frozenset({
            "/screener",
            "/cliffs",
            "/property-relief",
            "/document-scan",
            "/documents",
            "/pay-conversion",
            "/tax-consent",
            "/chat",
            "/navigator",
            "/glossary",
            "/rule-map",
        }),
    ),
    (
        "Staff & quality review",
        frozenset({
            "/staff",
            "/staff/documents",
            "/staff/case-reviews",
            "/staff/qc-exports",
            "/review-queue",
            "/notices",
            "/proration",
            "/denial-proof",
            "/pre-issuance",
        }),
    ),
    (
        "Partners, policy & admin",
        frozenset({
            "/partners",
            "/studio",
            "/studio/imported-sources",
            "/developer",
            "/admin/brand-options",
        }),
    ),
)

_STAFF_SIDEBAR_SPEC: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Case review & quality",
        (
            ("/case-review", "Case review overview"),
            ("/staff", "Staff workspace"),
            ("/staff/documents", "Staff document review"),
            ("/review-queue", "Document review queue"),
            ("/staff/case-reviews", "Sampled cases & corrections"),
            ("/staff/qc-exports", "USDA QC exports"),
            ("/notices", "Draft notices"),
            ("/proration", "Initial SNAP proration"),
            ("/denial-proof", "Denial proof check"),
            ("/pre-issuance", "Pre-issuance quality check"),
        ),
    ),
    (
        "Partner certifications",
        (
            ("/partner-certifications", "Partner overview"),
            ("/partners", "Partner workspace"),
        ),
    ),
    (
        "Maintain policy",
        (
            ("/maintain-policy", "Policy overview"),
            ("/studio", "Policy editor & monitor"),
            ("/studio/imported-sources", "Imported source comparison"),
        ),
    ),
    (
        "Platform & API",
        (
            ("/admin/brand-options", "Brand administration"),
            ("/developer", "API & MCP access"),
        ),
    ),
)


def _identity_markup(branding: BrandConfiguration, area: str) -> Markup:
    """The brand lockup in the header's logo slot; every value is escaped."""
    identity = branding.for_area(area)
    agency = (
        '<span class="brand-agency">' + escape(identity.agency_name) + "</span>"
        if getattr(branding.composition, area).direction == "agency" and identity.agency_name
        else ""
    )
    if identity.acronym and identity.expanded_name:
        prefix, acronym, suffix = identity.service_name.partition(identity.acronym)
        home_before = (
            '<a class="site-name" href="/">' + escape(prefix) + "</a>" if prefix else ""
        )
        if prefix and suffix:
            name_after = '<span class="brand-name-suffix">' + escape(suffix) + "</span>"
        elif suffix:
            name_after = '<a class="site-name" href="/">' + escape(suffix) + "</a>"
        elif not prefix:
            name_after = '<a class="site-name brand-home-link" href="/">Home</a>'
        else:
            name_after = ""
        area_id = escape(area, quote=True)
        return Markup(
            '<div class="brand-lockup">' + agency + home_before
            + '<details class="brand-explainer" data-brand-explainer>'
            + '<summary aria-controls="brand-explanation-' + area_id
            + '" aria-describedby="brand-explanation-' + area_id + '">'
            + escape(acronym) + "</summary>"
            + '<div class="brand-explanation" id="brand-explanation-' + area_id + '"><strong>'
            + escape(identity.expanded_name) + "</strong>"
            + ("<p>" + escape(identity.description) + "</p>" if identity.description else "")
            + "</div></details>" + name_after
            + '<span class="site-tagline">' + escape(identity.tagline) + "</span></div>"
        )
    return Markup(
        agency + '<a class="site-name" href="/">' + escape(identity.service_name)
        + '<span class="site-tagline">' + escape(identity.tagline) + "</span></a>"
    )


def build_site_shell(
    repo: object,
    active_path: str,
    *,
    branding: BrandConfiguration | None = None,
    directory: ToolDirectory | None = None,
    signed_in_label: str | None = None,
) -> dict[str, Any]:
    """The ``site`` values layout.html reads for one page."""
    branding = branding if branding is not None else read_brand_configuration(repo)
    directory = directory if directory is not None else load_tool_directory(repo)
    area = area_for_path(active_path)
    identity = branding.for_area(area)

    def link(href: str, label: str, *, section_active: bool = False) -> NavigationLink:
        return NavigationLink(
            href=href,
            label=label,
            current=href == active_path,
            direction=getattr(branding.composition, area_for_path(href)).direction,
            section_active=section_active,
        )

    parent_goal = _PARENT_GOAL_FOR_PATH.get(active_path)
    is_staff_mode = (
        parent_goal in _STAFF_GOAL_PATHS
        or active_path in _STAFF_MODE_EXTRA_PATHS
        or active_path.startswith(("/staff/", "/studio/", "/admin/"))
    )
    workspace_mode = "staff" if is_staff_mode else "public"
    active_mode_goals = _STAFF_GOAL_PATHS if is_staff_mode else _PUBLIC_GOAL_PATHS

    all_goal_links = [
        link(href, label, section_active=(href == parent_goal))
        for href, label in directory.nav_items
    ]
    goal_links = [item for item in all_goal_links if item.href in active_mode_goals]
    workspace_links = [link(href, label) for href, label in directory.workspace_nav]
    workspace_groups: list[NavigationGroup] = []
    assigned_paths: set[str] = set()
    for heading, paths in _WORKSPACE_NAV_GROUPS:
        group_items = tuple(item for item in workspace_links if item.href in paths)
        if group_items:
            workspace_groups.append(NavigationGroup(heading=heading, links=group_items))
            assigned_paths.update(item.href for item in group_items)
    remaining = tuple(item for item in workspace_links if item.href not in assigned_paths)
    if remaining:
        workspace_groups.append(NavigationGroup(heading="More tools", links=remaining))

    mode_links = (
        NavigationLink(
            href="/",
            label="Public tools",
            current=not is_staff_mode,
            direction=getattr(branding.composition, area_for_path("/")).direction,
        ),
        NavigationLink(
            href="/case-review",
            label="Staff & Admin",
            current=is_staff_mode,
            direction=getattr(branding.composition, area_for_path("/case-review")).direction,
        ),
    )

    staff_sidebar_groups: tuple[NavigationGroup, ...] = (
        tuple(
            NavigationGroup(
                heading=heading,
                links=tuple(link(href, label) for href, label in items),
            )
            for heading, items in _STAFF_SIDEBAR_SPEC
        )
        if is_staff_mode
        else ()
    )

    goal_labels = dict(directory.nav_items)
    workspace_labels = dict(directory.workspace_nav)
    breadcrumbs: list[BreadcrumbItem] = [BreadcrumbItem(label="Home", href="/")]
    if active_path == "/":
        breadcrumbs = [BreadcrumbItem(label=identity.service_name, href=None)]
    else:
        if is_staff_mode:
            breadcrumbs.append(
                BreadcrumbItem(
                    label="Staff & Admin",
                    href="/case-review" if active_path != "/case-review" else None,
                )
            )
        if parent_goal and parent_goal in goal_labels:
            if active_path == parent_goal:
                if not (is_staff_mode and parent_goal == "/case-review"):
                    breadcrumbs.append(BreadcrumbItem(label=goal_labels[parent_goal], href=None))
            else:
                breadcrumbs.append(BreadcrumbItem(label=goal_labels[parent_goal], href=parent_goal))
                current_label = workspace_labels.get(active_path, AREAS[area])
                breadcrumbs.append(BreadcrumbItem(label=current_label, href=None))
        else:
            current_label = (
                "Sign in"
                if active_path == "/sign-in"
                else workspace_labels.get(active_path, AREAS[area])
            )
            breadcrumbs.append(BreadcrumbItem(label=current_label, href=None))

    html_attributes = Markup(
        'data-brand-palette="' + escape(identity.palette, quote=True)
        + '" data-product-area="' + escape(area, quote=True)
        + '" data-brand-typography="' + escape(identity.typography, quote=True)
        + '" data-brand-treatment="' + escape(identity.treatment, quote=True) + '"'
    )
    area_label = "Brand administration" if active_path == "/admin/brand-options" else AREAS[area]
    return {
        "active_path": active_path,
        "area": area,
        "area_label": area_label,
        "workspace_mode": workspace_mode,
        "mode_links": mode_links,
        "service_name": identity.service_name,
        "html_attributes": html_attributes,
        "identity_markup": _identity_markup(branding, area),
        "goal_links": goal_links,
        "all_goal_links": all_goal_links,
        "workspace_links": workspace_links,
        "workspace_groups": tuple(workspace_groups),
        "workspace_current": active_path in _ALL_TOOLS_HIGHLIGHT_PATHS,
        "staff_sidebar_groups": staff_sidebar_groups,
        "breadcrumbs": tuple(breadcrumbs),
        "sign_in_current": active_path == "/sign-in",
        "signed_in_label": signed_in_label,
        "version": __version__,
        "directory": directory,
        "branding": branding,
    }


def render_site_page(
    env: jinja2.Environment,
    template_name: str,
    context: dict[str, Any],
    *,
    repo: object,
    active_path: str,
    branding: BrandConfiguration | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Renders one page template inside the shared shell."""
    values = dict(context)
    values.setdefault("site", build_site_shell(repo, active_path, branding=branding))
    return HTMLResponse(env.get_template(template_name).render(**values), status_code=status_code)


_ACCESS_LABELS = {
    "public": "No sign-in",
    "protected": "Sign-in and assigned access",
    "mixed": "Access varies by action",
}
_ACCESS_TAGS = {
    "public": "bg-success-darker",
    "protected": "bg-base-dark",
    "mixed": "bg-info-darker",
}


def render_task_directory(
    directory: ToolDirectory,
    branding: BrandConfiguration | None = None,
    cards: list[dict[str, Any]] | None = None,
) -> Markup:
    """Tool cards grouped by goal, as USWDS cards. Pages show it before any script runs."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for card in directory.cards if cards is None else cards:
        groups.setdefault(card["group"] if cards is None else "Choose a task", []).append(card)
    rendered: list[str] = []
    for group, group_cards in groups.items():
        # Goal section pages have no outer directory heading.
        heading_level = 2 if len(groups) == 1 and group == "Choose a task" else 3
        card_level = heading_level + 1
        rendered.append(
            f'<section class="task-group"><h{heading_level}>' + escape(group)
            + f"</h{heading_level}>"
            '<ul class="task-list capability-list usa-card-group">'
        )
        for card in group_cards:
            area = area_for_path(card["href"].split("#")[0])
            identity = (
                '<p class="brand-directory-identity">'
                + escape(branding.for_area(area).service_name) + " &middot; "
                + escape(AREAS[area]) + "</p>"
                if branding else ""
            )
            access_type = card["access_type"]
            access_label = _ACCESS_LABELS.get(access_type, "Access details unavailable")
            access_tag = _ACCESS_TAGS.get(access_type, "bg-base-dark")
            access_detail = (
                '<p class="usa-hint">Access: ' + escape(card["access"]) + "</p>"
                if card["access"] != access_label else ""
            )
            rendered.append(
                '<li class="usa-card tablet:grid-col-6 desktop:grid-col-4">'
                '<article class="task-card usa-card__container">'
                '<div class="usa-card__header">'
                f'<h{card_level} class="usa-card__heading"><a class="usa-link" href="'
                + escape(card["href"], quote=True) + '">'
                + escape(card["title"]) + f"</a></h{card_level}></div>"
                '<div class="usa-card__body">'
                "<p>" + escape(card["description"]) + "</p>"
                '<p class="who usa-hint">' + escape(card["audience"]) + "</p>"
                '<p class="task-meta"><span class="usa-tag access-label access-'
                + escape(access_type, quote=True) + " " + access_tag + '">'
                + escape(access_label) + "</span></p>" + access_detail + identity
                + "</div></article></li>"
            )
        rendered.append("</ul></section>")
    return Markup("".join(rendered))


def build_page_environment() -> jinja2.Environment:
    """The one Jinja environment for every page; the 4.4.0 workspace filters included."""
    from policy_system.interfaces.web_ui_helpers import _build_jinja_env

    return _build_jinja_env()
