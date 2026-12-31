"""The default audience of the pages, and the plain address of a chapter page."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote, urlencode

from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in

if TYPE_CHECKING:
    from policy_system.connect_software.api_models import AudienceLens

# Shared defaults for public entry points. Pages open on today's date in their jurisdiction when
# the address names no date; staff-only pages keep their role-specific audience.
DEFAULT_JURISDICTION = "pa"
DEFAULT_AUDIENCE: AudienceLens = "public"


def chapter_path(jurisdiction: str, slug: str, as_of: str, audience: str) -> str:
    """The address of one chapter page, with a query string only for a date other than today or a
    non-default audience.

    robots.txt closes addresses with a query string to crawlers, so the default view of each
    chapter needs a plain path that search engines can reach.
    """
    path = f"/navigator/{quote(jurisdiction, safe='')}/{quote(slug, safe='')}"
    query = {
        key: value
        for key, value, default in (
            ("as_of", as_of, today_in(jurisdiction).isoformat()),
            ("audience", audience, DEFAULT_AUDIENCE),
        )
        if value != default
    }
    return f"{path}?{urlencode(query)}" if query else path
