"""Exercise real tool routes, extraction, privacy headers and directory targets."""

from __future__ import annotations

import io
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.public_documents import _scan_slot
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings
from policy_system.tool_directory import load_tool_directory
from policy_system.ui_pages import UI_DIR, render_ui_page

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = load_tool_directory(SeedSqlMemoryRepository())
GOAL_SECTIONS = DIRECTORY.goal_sections
STAFF_PAGES = DIRECTORY.staff_pages
CAPABILITY_CARDS = list(DIRECTORY.cards)
TOOL_CARDS = CAPABILITY_CARDS
cards_for_goal = DIRECTORY.cards_for_goal

UI_PAGE_ROUTES = {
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
    "source_comparison.html": "/studio/imported-sources",
    "partners.html": "/partners",
    "developer.html": "/developer",
    "brand_options.html": "/admin/brand-options",
    "goal.html": "/benefits",
}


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
        if tag == "script" and attributes.get("src", "").startswith("/static/"):
            self.scripts.append(attributes["src"])


def client():
    repository = SeedSqlMemoryRepository(
        ROOT / "src/policy_system/migrations/002_seed_programs.sql",
    )
    service = PolicyService(repository, settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def test_every_ui_template_has_a_live_route_and_primary_navigation_entry():
    templates = {path.name for path in UI_DIR.glob("*.html")}
    assert templates == set(UI_PAGE_ROUTES)

    with client() as http:
        for filename, route in UI_PAGE_ROUTES.items():
            response = http.get(route)
            assert response.status_code == 200, (filename, route, response.text[:200])
            assert response.text.count('<main id="main-content"') == 1, (filename, route)
            assert response.text.count('aria-current="page"') == 1, (filename, route)


def test_goal_sections_reach_all_workflows_and_shared_tasks_without_removing_tools():
    grouped = set()
    with client() as http:
        home = http.get("/").text
        goal_list = home.index('class="usa-card-group home-goal-list"')
        assert goal_list < home.index('id="settings-form"')
        assert "home-rule-settings" in home
        for section in GOAL_SECTIONS:
            assert f'href="{section["path"]}"' in home
            page = http.get(section["path"])
            assert page.status_code == 200
            assert f'<h1>{section["title"]}</h1>' in page.text
            assert f'<p><a href="/">Home</a> / {section["title"]}</p>' in page.text
            assert page.text.count('aria-current="page"') == 1
            assert "<!-- GOAL_" not in page.text
            for card in cards_for_goal(section["title"]):
                assert f'href="{card["href"]}"' in page.text
                assert card["access_type"] in {"public", "protected", "mixed"}
                grouped.add(card["href"])
        expected = {
            card["href"] for card in CAPABILITY_CARDS
            if card["group"] not in {"Developer access", "Platform administration"}
        }
        assert grouped == expected
        assert "/pay-conversion" in {
            card["href"] for card in cards_for_goal("Find benefits and tax help")
        }
        assert cards_for_goal("Find benefits and tax help")[0]["href"] == "/screener"
        assert cards_for_goal("Check documents and income")[0]["href"] == "/document-scan"
        for route, (title, view) in STAFF_PAGES.items():
            page = http.get(route)
            assert page.status_code == 200
            assert f"<h1>{title}</h1>" in page.text
            assert f'data-staff-view="{view}"' in page.text
            assert 'id="workspace"' in page.text
            assert 'id="sign-in-panel"' in page.text
            assert 'href="/static/staff-task-views.css"' in page.text
            assert page.headers["Cache-Control"] == "no-store, private"
        assert http.get("/api/v1/staff/qc-exports/schema").status_code == 503
        assert http.get("/api/v1/staff/documents").status_code == 503


def test_every_capability_reaches_a_real_page_section_and_local_scripts():
    with client() as http:
        catalog = http.get("/api/v1/capabilities")
        assert catalog.status_code == 200
        assert catalog.json() == CAPABILITY_CARDS
        assert len({card["href"] for card in CAPABILITY_CARDS}) == len(CAPABILITY_CARDS)
        for card in catalog.json():
            target = urlsplit(card["href"])
            page = http.get(target.path)
            assert page.status_code == 200, card["href"]
            elements = PageElements(page.text)
            assert len(elements.ids) == len(set(elements.ids)), card["href"]
            if target.fragment:
                assert target.fragment in elements.ids, card["href"]
            for script in elements.scripts:
                assert http.get(script).status_code == 200, script
            assert card["access"] and card["audience"] and card["group"]


def test_every_directory_entry_reaches_a_real_page_section_and_local_scripts():
    with client() as http:
        catalog = http.get("/api/v1/tasks")
        assert catalog.status_code == 200
        assert catalog.json() == TOOL_CARDS
        assert len({card["href"] for card in TOOL_CARDS}) == len(TOOL_CARDS)
        for card in catalog.json():
            target = urlsplit(card["href"])
            page = http.get(target.path)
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


def test_focused_analysis_urls_render_real_no_store_tool_views():
    with client() as http:
        for path in (
            "/document-scan", "/pay-conversion", "/cliffs", "/notices",
            "/proration", "/denial-proof", "/pre-issuance", "/property-relief",
        ):
            response = http.get(path)
            assert response.status_code == 200
            assert 'id="analysis-overview"' in response.text
            assert response.headers["Cache-Control"] == "no-store, private"


def test_protected_workspace_aliases_still_land_at_their_sections():
    with client() as http:
        for alias, destination in {
            "/documents": "/staff#document-work",
            "/review-queue": "/staff#review-work",
        }.items():
            response = http.get(alias, follow_redirects=False)
            assert response.status_code == 307
            assert response.headers["location"] == destination


def test_public_scan_runs_real_local_ocr_without_a_staff_session():
    image = Image.new("RGB", (1600, 500), "white")
    ImageDraw.Draw(image).text(
        (40, 100), "Gross Pay $250.00 Weekly",
        font=ImageFont.load_default(size=80), fill="black",
    )
    data = io.BytesIO()
    image.save(data, format="PNG")
    with client() as http:
        response = http.post(
            "/api/v1/documents/analyze", content=data.getvalue(),
            headers={"Content-Type": "image/png"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["extraction_method"] == "local_ocr"
        assert body["pay_candidate"] == {"gross_pay_cents": 25000, "pay_frequency": "weekly"}
        assert body["confirmation_required"] is True
        assert body["upload_retained"] is False
        assert not any("session" in name.lower() for name in response.cookies)
        assert response.headers["Cache-Control"] == "no-store, private"
        assert http.get("/api/v1/staff/documents").status_code in {401, 503}
        conversion = http.post("/api/v1/qc/convert-pay", json={
            "raw_pay_cents": body["pay_candidate"]["gross_pay_cents"],
            "frequency": body["pay_candidate"]["pay_frequency"],
        })
        assert conversion.status_code == 200
        assert conversion.json()["monthly_converted_cents"] == 107500
        assert "raw_pay_cents" not in str(conversion.request.url)
        assert conversion.headers["Cache-Control"] == "no-store, private"


def test_public_scan_rejects_invalid_oversized_and_busy_requests_without_caching():
    with client() as http:
        cases = [
            (b"not an image", {"Content-Type": "image/png"}, 400),
            (b"not a PDF", {"Content-Type": "application/pdf"}, 400),
            (b"arbitrary text", {"Content-Type": "text/plain"}, 415),
            (b"", {"Content-Type": "image/png"}, 400),
            (b"x", {"Content-Type": "image/png", "Content-Length": str(13 * 1024 * 1024)}, 413),
        ]
        for content, headers, status in cases:
            result = http.post("/api/v1/documents/analyze", content=content, headers=headers)
            assert result.status_code == status
            assert result.headers["Cache-Control"] == "no-store, private"
        assert _scan_slot.acquire(blocking=False)
        try:
            busy = http.post("/api/v1/documents/analyze", content=b"x",
                             headers={"Content-Type": "image/png"})
            assert busy.status_code == 429
            assert busy.headers["Retry-After"] == "5"
        finally:
            _scan_slot.release()
        for invalid in (
            {"raw_pay_cents": -1, "frequency": "weekly"},
            {"raw_pay_cents": 100, "frequency": "daily"},
        ):
            assert http.post("/api/v1/qc/convert-pay", json=invalid).status_code == 422


def test_every_page_takes_the_one_shared_site_header() -> None:
    """The skip link and header live once in ui/partials/site_header.html."""
    header = (UI_DIR / "partials" / "site_header.html").read_text(encoding="utf-8")
    for filename, path in UI_PAGE_ROUTES.items():
        raw = (UI_DIR / filename).read_text(encoding="utf-8")
        assert raw.count("<!-- SITE_HEADER -->") == 1, filename
        assert 'class="site-header"' not in raw, filename
        html = render_ui_page(filename, path, repo=SeedSqlMemoryRepository()).body.decode()
        assert html.count('class="usa-skipnav skip-link"') == 1, filename
        header_tag = '<header class="usa-header usa-header--extended site-header">'
        assert html.count(header_tag) == 1, filename
        assert "<!-- SITE_HEADER -->" not in html, filename
    assert 'id="menu-button"' in header
