"""Every page route, directory entry and shared header, exercised through the real app.

Ported from GitHub main's page checks. The document-scan and pay-conversion API checks in
main's version belong to the documents part and are not repeated here. The 4.4.0 staff and
partner workspaces answer 503 with a plain notice when their sign-in is not set up, so a
directory card for a protected page accepts that answer.
"""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.connect_software.tool_directory import load_tool_directory
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.site_pages import TEMPLATES_DIR

DIRECTORY = load_tool_directory(SeedSqlMemoryRepository())
GOAL_SECTIONS = DIRECTORY.goal_sections
STAFF_PAGES = DIRECTORY.staff_pages
TOOL_CARDS = list(DIRECTORY.cards)

# Each page template and one route that renders it. Unavailable workspaces answer 503.
UI_PAGE_ROUTES = {
    "overview.html": "/",
    "tasks.html": "/tasks",
    "capabilities.html": "/capabilities",
    "screener.html": "/screener",
    "screening_step.html": "/screener/steps",
    "chat.html": "/chat",
    "navigator.html": "/navigator",
    "glossary.html": "/glossary",
    "rule_map.html": "/rule-map",
    "analysis.html": "/document-scan",
    "cliffs.html": "/cliffs",
    "notices.html": "/notices",
    "documents.html": "/documents",
    "tax_consent.html": "/tax-consent",
    "review_queue.html": "/review-queue",
    "sign_in.html": "/sign-in",
    "staff_task_workspace.html": "/staff/documents",
    "studio.html": "/studio",
    "imported_source_comparison.html": "/studio/imported-sources",
    "developer.html": "/developer",
    "brand_options.html": "/admin/brand-options",
    "product_journey.html": "/journeys/benefits-help",
    "workspace_unavailable.html": "/staff",
}
# Pages a signed-in walkthrough account opens; not reachable in this unsigned client.
SIGNED_IN_TEMPLATES = {"staff.html", "partners.html"}
# The partner-records page waits for the partners part's routes; see the
# integration notes. It renders here so it stays ready.
# screening_result.html answers a form post; test_screening_step_pages.py renders it.
UNROUTED_TEMPLATES = {"partner_certification_records.html", "screening_result.html"}
SHELL_TEMPLATES = {"layout.html", "base.html"}


class PageElements(HTMLParser):
    def __init__(self, html: str):
        super().__init__()
        self.ids: list[str] = []
        self.scripts: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("id"):
            self.ids.append(attributes["id"])
        if tag == "script" and (attributes.get("src") or "").startswith("/static/"):
            self.scripts.append(attributes["src"])


def client() -> TestClient:
    service = PolicyService(SeedSqlMemoryRepository(), settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    from policy_system.work_a_case.staff_access import (
        StaffPrincipal,
        require_document_review_staff,
    )

    app.dependency_overrides[require_document_review_staff] = lambda: StaffPrincipal(
        subject="test-caseworker",
        role="caseworker",
        organization_id="test-agency",
    )
    return TestClient(app)


def test_every_page_template_has_a_live_route_with_one_main_and_one_current_link():
    templates = {path.name for path in TEMPLATES_DIR.glob("*.html")}
    assert templates == (
        set(UI_PAGE_ROUTES) | SIGNED_IN_TEMPLATES | UNROUTED_TEMPLATES | SHELL_TEMPLATES
    )
    with client() as http:
        for filename, route in UI_PAGE_ROUTES.items():
            response = http.get(route)
            expected = 503 if filename == "workspace_unavailable.html" else 200
            assert response.status_code == expected, (filename, route, response.text[:200])
            assert response.text.count('<main id="main-content"') == 1, (filename, route)
            assert response.text.count('aria-current="page"') == 1, (filename, route)


def test_product_journeys_connect_tasks_and_legacy_sections_redirect():
    with client() as http:
        home = http.get("/").text
        assert 'id="wayfinding-heading"' in home
        assert home.count('class="usa-card tablet:grid-col-6 desktop:grid-col-6"') == 4
        assert "case details, files, and entered facts do not carry forward unless the task says they do" in home
        journey_labels = {item["nav_label"] for item in DIRECTORY.product_journeys}
        assert {card["group"] for card in TOOL_CARDS} <= journey_labels
        for journey in DIRECTORY.product_journeys:
            page = http.get(journey["path"])
            assert page.status_code == 200
            assert f"<h1>{journey['title']}</h1>" in page.text
            assert 'aria-label="Breadcrumb"' in page.text
            assert page.text.count('aria-current="page"') == 1
            assert "entered facts do not carry forward" in page.text
            assert "Tasks in this workspace" in page.text
            for step in journey["steps"]:
                assert f'href="{step["href"]}"' in page.text
        benefits = next(
            journey for journey in DIRECTORY.product_journeys
            if journey["path"] == "/journeys/benefits-help"
        )
        benefits_page = http.get(benefits["path"]).text
        assert "File uploads require staff sign-in or a resident invitation." in benefits_page
        assert "The original file is not retained" in benefits_page
        assert "Sign in before scanning." in benefits_page
        assert "Pay conversion remains public." in benefits_page
        software = next(
            journey for journey in DIRECTORY.product_journeys
            if journey["journey_key"] == "software-integration"
        )
        assert software["audience"] == "Software developers and integration teams"
        assert DIRECTORY.journey_for_path("/developer")["journey_key"] == "software-integration"
        legacy_rules = http.get(
            "/journeys/rules-and-integrations?jurisdiction=pa",
            follow_redirects=False,
        )
        assert legacy_rules.status_code == 307
        assert legacy_rules.headers["location"] == "/journeys/policy-rules?jurisdiction=pa"
        for section in GOAL_SECTIONS:
            response = http.get(
                section["path"] + "?jurisdiction=pa",
                follow_redirects=False,
            )
            destination = DIRECTORY.redirect_for_path(section["path"])
            assert response.status_code == 307
            assert response.headers["location"] == f"{destination}?jurisdiction=pa"
        assert http.get("/not-a-goal-section").status_code == 404


def test_document_task_access_labels_match_each_action():
    cards = {card["href"]: card for card in TOOL_CARDS}
    scan = cards["/document-scan"]
    assert scan["access_type"] == "mixed"
    assert scan["access"] == "Sign-in required to scan; pay conversion is public"
    documents = cards["/documents"]
    assert documents["access_type"] == "mixed"
    assert documents["access"] == "Sign-in required only to upload"

    with client() as http:
        tasks = http.get("/tasks").text
        assert "Sign-in required to scan; pay conversion is public" in tasks
        assert "Sign-in required only to upload" in tasks
        for route, (title, view) in STAFF_PAGES.items():
            page = http.get(route)
            assert page.status_code == 200
            assert f"<h1>{title}</h1>" in page.text
            assert f'data-staff-view="{view}"' in page.text
            assert 'id="workspace"' in page.text
            assert 'id="sign-in-panel"' in page.text
            assert 'href="/static/staff-task-views.css"' in page.text
            assert page.headers["Cache-Control"] == "no-store, private"


def _check_card_targets(http: TestClient, catalog: list[dict]) -> None:
    assert len({card["href"] for card in catalog}) == len(catalog)
    for card in catalog:
        target = urlsplit(card["href"])
        page = http.get(target.path)
        if page.status_code == 503:
            # A protected 4.4.0 workspace whose sign-in is not set up stays closed.
            assert card["access_type"] == "protected", card["href"]
            assert "Sign-in is not set up here" in page.text, card["href"]
        else:
            assert page.status_code == 200, card["href"]
        assert page.text.count('aria-current="page"') == 1, card["href"]
        elements = PageElements(page.text)
        assert len(elements.ids) == len(set(elements.ids)), card["href"]
        if target.fragment:
            assert target.fragment in elements.ids, card["href"]
        for script in elements.scripts:
            assert http.get(script).status_code == 200, script
        assert card["access"] and card["audience"] and card["group"]
        assert card["access_type"] in {"public", "protected", "mixed"}


def test_every_capability_and_directory_entry_reaches_a_real_page_section():
    with client() as http:
        for path in ("/api/v1/capabilities", "/api/v1/tasks", "/api/v1/workspaces"):
            catalog = http.get(path)
            assert catalog.status_code == 200
            assert catalog.json() == TOOL_CARDS
        _check_card_targets(http, TOOL_CARDS)


def test_focused_analysis_urls_render_real_no_store_tool_views():
    with client() as http:
        for path in (
            "/document-scan", "/pay-conversion", "/proration", "/denial-proof",
            "/pre-issuance", "/property-relief",
        ):
            response = http.get(path)
            assert response.status_code == 200
            assert 'id="analysis-overview"' in response.text
            assert response.headers["Cache-Control"] == "no-store, private"
            assert response.text.count('aria-current="page"') == 1
        # The obsolete analysis directory now resolves to the benefits journey.
        redirect = http.get("/analysis?jurisdiction=pa", follow_redirects=False)
        assert redirect.status_code == 307
        assert redirect.headers["location"] == "/journeys/benefits-help?jurisdiction=pa"


def test_every_page_takes_the_one_shared_site_header() -> None:
    with client() as http:
        for filename, path in UI_PAGE_ROUTES.items():
            html = http.get(path).text
            assert html.count('class="usa-skipnav skip-link"') == 1, filename
            header_tag = '<header class="usa-header usa-header--extended site-header">'
            assert html.count(header_tag) == 1, filename
            assert html.count('id="menu-button"') == 1, filename
            assert html.count('<footer class="usa-footer site-footer">') == 1, filename
            assert "/static/uswds/js/uswds.min.js" in html, filename


def test_public_directory_apis_answer_without_household_data():
    with client() as http:
        steps = http.get("/api/v1/next-steps", params={"jurisdiction": "pa", "program": "SNAP"})
        assert steps.status_code == 200
        assert steps.json()["referrals"][0]["url"] == "https://www.compass.dhs.pa.gov/"
        general = http.get("/api/v1/next-steps", params={"jurisdiction": "phl"}).json()
        assert {item["scope"] for item in general["referrals"]} == {"general"}
        missing = http.get("/api/v1/next-steps", params={"jurisdiction": "zz"})
        assert missing.status_code == 404
        assert "not a covered jurisdiction" in missing.json()["detail"]
        catalog = http.get("/api/v1/integration-catalog").json()
        assert catalog["rest_docs"] == "/docs"
        assert {"/api/v1/tasks", "/api/v1/next-steps"} <= {item["path"] for item in catalog["rest"]}
        assert catalog["mcp_tools"] and catalog["mcp_transport"] == "stdio"
        services = http.get("/api/v1/navigator/services").json()
        assert [item["service_area"] for item in services] == [
            "snap_outreach", "aca_navigation", "benefits_access", "vita",
        ]
