"""robots.txt and sitemap.xml: point crawlers at chapter pages and keep them off everything else.

Chapter pages open at plain paths like /navigator/phl/us-actc-refundable and stay crawlable.
The same pages also take as_of, jurisdiction, q and slug query strings, which make a crawl
without end, so any address with a query string is closed to crawlers. The sitemap lists the
plain path of every chapter that is in effect on the default date, so search engines can find
the chapters without following query-string links.
"""

from __future__ import annotations

from collections.abc import Callable
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response

from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.read_and_change_rules.chapter_addresses import DEFAULT_AUDIENCE, chapter_path
from policy_system.web_app.policy_service import PolicyService

_ROBOTS_RULES = """User-agent: *
Crawl-delay: 10
Disallow: /api/
Disallow: /admin/
Disallow: /auth/
Disallow: /staff
Disallow: /partners
Disallow: /*?
"""

_ONE_HOUR = {"Cache-Control": "public, max-age=3600"}


def create_crawler_router(service_provider: Callable[[], PolicyService]) -> APIRouter:
    router = APIRouter()

    @router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
    def robots_txt(request: Request) -> PlainTextResponse:
        sitemap = f"Sitemap: {str(request.base_url).rstrip('/')}/sitemap.xml\n"
        return PlainTextResponse(_ROBOTS_RULES + sitemap, headers=_ONE_HOUR)

    @router.get("/sitemap.xml", include_in_schema=False)
    def sitemap_xml(
        request: Request, svc: PolicyService = Depends(service_provider)
    ) -> Response:
        root = str(request.base_url).rstrip("/")
        # Each chapter in force today on the federal calendar, at its plain address. A chapter
        # page with no date opens on today in its own jurisdiction.
        today = today_in()
        urls = [f"{root}/", f"{root}/navigator"] + [
            root + chapter_path(code, slug, today_in(code).isoformat(), DEFAULT_AUDIENCE)
            for code, slug in svc._repo.list_chapter_addresses(today)
        ]
        body = "".join(f"  <url><loc>{escape(url)}</loc></url>\n" for url in urls)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{body}</urlset>\n"
        )
        return Response(xml, media_type="application/xml", headers=_ONE_HOUR)

    return router
