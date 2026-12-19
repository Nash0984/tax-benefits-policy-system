"""The default date and audience of the pages, and the plain address of a chapter page."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING
from urllib.parse import quote, urlencode

if TYPE_CHECKING:
    from policy_system.interfaces.api_models import AudienceLens

# The date and audience every page opens with when the address names none.
DEFAULT_AS_OF = date(2026, 11, 29)
DEFAULT_AUDIENCE: AudienceLens = "caseworker"


def chapter_path(jurisdiction: str, slug: str, as_of: str, audience: str) -> str:
    """The address of one chapter page, with a query string only for a non-default date or audience.

    robots.txt closes addresses with a query string to crawlers, so the default view of each
    chapter needs a plain path that search engines can reach.
    """
    path = f"/navigator/{quote(jurisdiction, safe='')}/{quote(slug, safe='')}"
    query = {
        key: value
        for key, value, default in (
            ("as_of", as_of, DEFAULT_AS_OF.isoformat()),
            ("audience", audience, DEFAULT_AUDIENCE),
        )
        if value != default
    }
    return f"{path}?{urlencode(query)}" if query else path
