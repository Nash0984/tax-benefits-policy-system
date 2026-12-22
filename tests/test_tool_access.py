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

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.interfaces.site_pages import TEMPLATES_DIR
from policy_system.interfaces.tool_directory import load_tool_directory
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings

DIRECTORY = load_tool_directory(SeedSqlMemoryRepository())
GOAL_SECTIONS = DIRECTORY.goal_sections
STAFF_PAGES = DIRECTORY.staff_pages
TOOL_CARDS = list(DIRECTORY.cards)
cards_for_goal = DIRECTORY.cards_for_goal

# Each page template and one route that renders it. Unavailable workspaces answer 503.
UI_PAGE_ROUTES = {
    "overview.html": "/",
    "tasks.html": "/tasks",
    "capabilities.html": "/capabilities",
    "screener.html": "/screener",
    "chat.html": "/chat",
    "navigator.html": "/navigator",
    "glossary.html": "/glossary",
    "rule_map.html": "/rule-map",
    "analysis.html": "/analysis",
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
    "goal_section.html": "/benefits",
    "workspace_unavailable.html": "/staff",
}
# Pages a signed-in walkthrough account opens; not reachable in this unsigned client.
SIGNED_IN_TEMPLATES = {"staff.html", "partners.html"}
# The partner-records page waits for the partners part's routes; see the
# integration notes. It renders here so it stays ready.
UNROUTED_TEMPLATES = {"partner_certification_records.html"}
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


def test_goal_sections_reach_all_workflows_and_shared_tasks_without_removing_tools():
    grouped = set()
    with client() as http:
        home = http.get("/").text
        goal_list = home.index('class="usa-card-group home-goal-list"')
        assert goal_list < home.index('id="settings-heading"')
        for section in GOAL_SECTIONS:
            assert f'href="{section["path"]}"' in home
            page = http.get(section["path"])
            assert page.status_code == 200
            assert f'<h1>{section["title"]}</h1>' in page.text
            assert 'aria-label="Breadcrumb"' in page.text
            assert '<a href="/">Home</a>' in page.text
            assert page.text.count('aria-current="page"') == 1
            for card in cards_for_goal(section["title"]):
                assert f'href="{card["href"]}"' in page.text
                assert card["access_type"] in {"public", "protected", "mixed"}
                grouped.add(card["href"])
        expected = {
            card["href"] for card in TOOL_CARDS
            if card["group"] not in {"Developer access", "Platform administration"}
        }
        assert grouped == expected
        assert "/pay-conversion" in {
            card["href"] for card in cards_for_goal("Find benefits and tax help")
        }
        assert cards_for_goal("Find benefits and tax help")[0]["href"] == "/screener"
        assert cards_for_goal("Check documents and income")[0]["href"] == "/document-scan"
        assert http.get("/not-a-goal-section").status_code == 404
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
            "/analysis", "/document-scan", "/pay-conversion", "/proration", "/denial-proof",
            "/pre-issuance", "/property-relief",
        ):
            response = http.get(path)
            assert response.status_code == 200
            assert 'id="analysis-overview"' in response.text
            assert response.headers["Cache-Control"] == "no-store, private"
            assert response.text.count('aria-current="page"') == 1
        # Income changes and notices keep their own 4.4.0 pages; the analysis page links there.
        analysis = http.get("/analysis").text
        assert 'href="/cliffs"' in analysis and 'href="/notices"' in analysis
        assert 'id="cliff-tool"' not in analysis and 'id="notice-tool"' not in analysis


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
