"""The shared page shell and journey-based navigation for the application.

Every page is a Jinja template that extends ``templates/layout.html``. This module builds the
``site`` values that layout reads (brand name and colors, product journeys, route-aware
breadcrumbs, and which journey contains the current page), and renders a page with them.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any

import jinja2
from fastapi.responses import HTMLResponse
from markupsafe import Markup

from policy_system import __version__
from policy_system.connect_software.tool_directory import ToolDirectory, load_tool_directory
from policy_system.settings import PACKAGE_DIR
from policy_system.web_app.brand_settings import (
    AREAS,
    BrandConfiguration,
    area_for_path,
    read_brand_configuration,
)

STATIC_DIR = PACKAGE_DIR / "static"
TEMPLATES_DIR = PACKAGE_DIR / "templates"


# Template keys used to apply shared date and audience context to existing server-rendered pages.
PAGE_PATHS: dict[str, str] = {
    "screening_steps": "/screener/steps",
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


def _jawn_wordmark_markup(branding: BrandConfiguration, area: str) -> Markup:
    """Render the small, product-derived JAWN wordmark with a safe text fallback."""
    service_name = branding.for_area(area).service_name
    product_word = next(
        (word for word in reversed(service_name.split()) if word.casefold() != "jawn"),
        "",
    )
    name_attribute = (
        ' name="' + escape(product_word, quote=True) + '"' if product_word else ""
    )
    href_attribute = ' href="/"' if product_word else ""
    fallback = (
        '<a href="/">' + escape(product_word) + "</a> " if product_word else ""
    )
    return Markup(
        '<jawn-wordmark class="site-jawn-wordmark"'
        + name_attribute + href_attribute + ">"
        + fallback + "JAWN</jawn-wordmark>"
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
    show_jawn_wordmark = getattr(branding.composition, area).show_jawn_wordmark
    active_journey = directory.journey_for_path(active_path)

    def link(
        href: str,
        label: str,
        *,
        section_active: bool = False,
        area_path: str | None = None,
    ) -> NavigationLink:
        return NavigationLink(
            href=href,
            label=label,
            current=href == active_path,
            direction=getattr(
                branding.composition,
                area_for_path(area_path or href),
            ).direction,
            section_active=section_active,
        )

    workspace_labels = dict(directory.workspace_nav)
    journey_links = [
        link(
            item["path"],
            item["nav_label"],
            section_active=bool(
                active_journey and active_journey["journey_key"] == item["journey_key"]
            ),
            area_path=item["path"],
        )
        for item in directory.product_journeys
    ]
    task_directory_link = link("/tasks", workspace_labels["/tasks"])
    breadcrumbs: list[BreadcrumbItem] = [BreadcrumbItem(label="Home", href="/")]
    if active_path == "/":
        breadcrumbs = [BreadcrumbItem(label=identity.service_name, href=None)]
    else:
        if active_journey:
            if active_path == active_journey["path"]:
                breadcrumbs.append(BreadcrumbItem(label=active_journey["title"], href=None))
            else:
                breadcrumbs.append(
                    BreadcrumbItem(
                        label=active_journey["title"],
                        href=active_journey["path"],
                    )
                )
                route = next(
                    (
                        item for item in directory.journey_routes
                        if item["route_path"] == active_path
                        or (
                            item["include_descendants"]
                            and active_path.startswith(item["route_path"] + "/")
                        )
                    ),
                    None,
                )
                current_label = (
                    route["display_label"]
                    if route
                    else workspace_labels.get(active_path, AREAS[area])
                )
                breadcrumbs.append(BreadcrumbItem(label=current_label, href=None))
        else:
            current_label = workspace_labels.get(
                active_path,
                "Sign in" if active_path == "/sign-in" else AREAS[area],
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
        "service_name": identity.service_name,
        "html_attributes": html_attributes,
        "identity_markup": _identity_markup(branding, area),
        "show_jawn_wordmark": show_jawn_wordmark,
        "jawn_wordmark_markup": _jawn_wordmark_markup(branding, area),
        "journey_links": journey_links,
        "task_directory_link": task_directory_link,
        "active_journey": active_journey,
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
    """Tool cards grouped by their product journey, with a direct-link fallback."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for card in directory.cards if cards is None else cards:
        groups.setdefault(card["group"] if cards is None else "Choose a task", []).append(card)
    rendered: list[str] = []
    for group, group_cards in groups.items():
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
    from policy_system.web_app.web_ui_helpers import _build_jinja_env

    return _build_jinja_env()
