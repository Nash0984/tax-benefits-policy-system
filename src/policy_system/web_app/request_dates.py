"""The date a page or API call asks about: the as_of in its address, or today in its jurisdiction."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import Query, Request

from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in


def as_of_or_today(
    request: Request,
    as_of: Annotated[
        date | None,
        Query(description="The date to read rules for. Leave it out for today in the jurisdiction."),
    ] = None,
) -> date:
    """The as_of date from the address, or today's date in the jurisdiction it names."""
    if as_of is not None:
        return as_of
    jurisdiction = request.path_params.get("jurisdiction") or request.query_params.get("jurisdiction")
    return today_in(jurisdiction)

