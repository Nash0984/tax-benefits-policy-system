"""robots.txt closes the API, staff pages and query-string crawl traps to crawlers."""

from __future__ import annotations

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def test_robots_txt_closes_the_api_staff_pages_and_query_strings() -> None:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    with TestClient(app) as client:
        response = client.get("/robots.txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    lines = response.text.splitlines()
    assert "User-agent: *" in lines
    for rule in ("Disallow: /api/", "Disallow: /staff", "Disallow: /*?", "Crawl-delay: 10"):
        assert rule in lines, rule
    assert "Disallow: /" not in lines, "chapter pages must stay crawlable"
    assert "Sitemap: http://testserver/sitemap.xml" in lines
