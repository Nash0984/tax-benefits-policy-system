"""Today's date in each jurisdiction, for every page, API call and tool that names no date.

A rule takes effect on a calendar date where the agency that runs it sits, so "today" is read on
the clock of the jurisdiction's seat of government. The federal baseline, and any jurisdiction
without an entry, uses Eastern time, where the federal agencies sit. A server's own clock is
never used: it often runs on UTC, which turns over to the next day five or more hours before any
jurisdiction does.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

FEDERAL_TIME_ZONE = "America/New_York"

# Each jurisdiction's IANA time zone, read at its seat of government. A state that spans two
# zones uses the zone of its capital, where its agencies set the date a rule takes effect.
TIME_ZONE_BY_JURISDICTION: dict[str, str] = {
    "us": FEDERAL_TIME_ZONE,
    # States and the District of Columbia
    "ak": "America/Juneau",
    "al": "America/Chicago",
    "ar": "America/Chicago",
    "az": "America/Phoenix",
    "ca": "America/Los_Angeles",
    "co": "America/Denver",
    "ct": "America/New_York",
    "dc": "America/New_York",
    "de": "America/New_York",
    "fl": "America/New_York",
    "ga": "America/New_York",
    "hi": "Pacific/Honolulu",
    "ia": "America/Chicago",
    "id": "America/Boise",
    "il": "America/Chicago",
    "in": "America/Indiana/Indianapolis",
    "ks": "America/Chicago",
    "ky": "America/New_York",
    "la": "America/Chicago",
    "ma": "America/New_York",
    "md": "America/New_York",
    "me": "America/New_York",
    "mi": "America/Detroit",
    "mn": "America/Chicago",
    "mo": "America/Chicago",
    "ms": "America/Chicago",
    "mt": "America/Denver",
    "nc": "America/New_York",
    "nd": "America/Chicago",
    "ne": "America/Chicago",
    "nh": "America/New_York",
    "nj": "America/New_York",
    "nm": "America/Denver",
    "nv": "America/Los_Angeles",
    "ny": "America/New_York",
    "oh": "America/New_York",
    "ok": "America/Chicago",
    "or": "America/Los_Angeles",
    "pa": "America/New_York",
    "ri": "America/New_York",
    "sc": "America/New_York",
    "sd": "America/Chicago",
    "tn": "America/Chicago",
    "tx": "America/Chicago",
    "ut": "America/Denver",
    "va": "America/New_York",
    "vt": "America/New_York",
    "wa": "America/Los_Angeles",
    "wi": "America/Chicago",
    "wv": "America/New_York",
    "wy": "America/Denver",
    # Territories
    "as": "Pacific/Pago_Pago",
    "gu": "Pacific/Guam",
    "mp": "Pacific/Saipan",
    "pr": "America/Puerto_Rico",
    "vi": "America/St_Thomas",
    # Cities and counties
    "chi": "America/Chicago",
    "cook": "America/Chicago",
    "nyc": "America/New_York",
    "phl": "America/New_York",
}


def _now() -> datetime:
    """The current moment. Tests replace this to fix the date."""
    return datetime.now(UTC)


def time_zone_of(jurisdiction: str | None) -> ZoneInfo:
    """The time zone of the jurisdiction's seat of government, or Eastern time if unknown."""
    code = (jurisdiction or "").strip().lower()
    return ZoneInfo(TIME_ZONE_BY_JURISDICTION.get(code, FEDERAL_TIME_ZONE))


def today_in(jurisdiction: str | None = None) -> date:
    """Today's date in the jurisdiction; with no jurisdiction, today's federal date."""
    return _now().astimezone(time_zone_of(jurisdiction)).date()


def a_year_before(day: date) -> date:
    """The same day a year earlier; February 29 becomes February 28."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def today_in_requested_jurisdiction(fields: Mapping[str, Any]) -> date:
    """A request model's default date: today in the jurisdiction the request names.

    Pass this as a field's default_factory, after the jurisdiction field, so the fields already
    read include it.
    """
    named = fields.get("jurisdiction") or fields.get("jurisdiction_code")
    return today_in(named if isinstance(named, str) else None)
