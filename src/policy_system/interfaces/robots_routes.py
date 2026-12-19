"""robots.txt: keeps crawlers off the API, staff pages and endless query-string variations.

Chapter pages open at paths like /navigator/phl/us-actc-refundable and stay crawlable. The
same pages also take as_of, jurisdiction, q and slug query strings, which make a crawl
without end, so any address with a query string is closed to crawlers.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

router = APIRouter()

ROBOTS_TXT = """User-agent: *
Crawl-delay: 10
Disallow: /api/
Disallow: /admin/
Disallow: /auth/
Disallow: /staff
Disallow: /partners
Disallow: /*?
"""


@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots_txt() -> PlainTextResponse:
    return PlainTextResponse(ROBOTS_TXT, headers={"Cache-Control": "public, max-age=3600"})
