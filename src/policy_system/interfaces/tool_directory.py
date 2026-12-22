"""Product journeys and task links read from the database-backed navigation data."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from policy_system.persistence.site_navigation_store import SiteNavigationData


@dataclass(frozen=True)
class ToolDirectory:
    """Product journeys and the complete task catalog for one request."""

    goal_sections: tuple[dict[str, Any], ...]
    staff_pages: dict[str, tuple[str, str]]
    cards: tuple[dict[str, Any], ...]
    workspace_nav: tuple[tuple[str, str], ...]
    product_journeys: tuple[dict[str, Any], ...]
    journey_routes: tuple[dict[str, Any], ...]

    def journey_for_path(self, path: str) -> dict[str, Any] | None:
        """Return the most specific journey assignment for a rendered route."""
        for route in sorted(
            self.journey_routes,
            key=lambda item: len(item["route_path"]),
            reverse=True,
        ):
            route_path = route["route_path"]
            matches = path == route_path or (
                route["include_descendants"] and path.startswith(route_path + "/")
            )
            if matches:
                return next(
                    (
                        journey for journey in self.product_journeys
                        if journey["journey_key"] == route["journey_key"]
                    ),
                    None,
                )
        return None

    def redirect_for_path(self, path: str) -> str | None:
        """Return a stored journey destination for an obsolete section entry point."""
        route = next(
            (item for item in self.journey_routes if item["route_path"] == path),
            None,
        )
        return route["redirect_to"] if route else None


def load_tool_directory(repo: object) -> ToolDirectory:
    reader = getattr(repo, "read_site_navigation", None)
    if not callable(reader):
        raise TypeError("This repository cannot read the site navigation tables.")
    data: SiteNavigationData = reader()
    steps_by_journey: dict[str, list[dict[str, Any]]] = {}
    for step in data.product_journey_steps:
        steps_by_journey.setdefault(step["journey_key"], []).append(step)
    journeys = tuple(
        {
            **journey,
            "steps": tuple(steps_by_journey.get(journey["journey_key"], [])),
        }
        for journey in data.product_journeys
    )
    journey_routes = tuple(data.product_journey_routes)
    journeys_by_path = {journey["path"]: journey for journey in journeys}
    routes_by_path = {route["route_path"]: route for route in journey_routes}
    sorted_routes = sorted(
        journey_routes,
        key=lambda item: len(item["route_path"]),
        reverse=True,
    )

    def journey_for_path(path: str) -> dict[str, Any] | None:
        for route in sorted_routes:
            route_path = route["route_path"]
            matches = path == route_path or (
                route["include_descendants"] and path.startswith(route_path + "/")
            )
            if matches:
                return next(
                    (
                        journey for journey in journeys
                        if journey["journey_key"] == route["journey_key"]
                    ),
                    None,
                )
        return None

    cards: list[dict[str, Any]] = []
    for row in data.capability_cards:
        card = {key: value for key, value in row.items() if key != "shared_into"}
        legacy_group = card["group"]
        href_path = card["href"].split("#", 1)[0].split("?", 1)[0]
        journey = journey_for_path(href_path)
        if journey is None:
            legacy_section = next(
                (
                    section for section in data.goal_sections
                    if section["title"] == legacy_group
                ),
                None,
            )
            section_route = (
                routes_by_path.get(legacy_section["path"])
                if legacy_section
                else None
            )
            if section_route and section_route["redirect_to"]:
                journey = journeys_by_path.get(section_route["redirect_to"])
        if journey:
            card["group"] = journey["nav_label"]
        cards.append(card)
    return ToolDirectory(
        goal_sections=tuple(data.goal_sections),
        staff_pages={row["path"]: (row["title"], row["view"]) for row in data.staff_pages},
        cards=tuple(cards),
        workspace_nav=tuple((row["path"], row["label"]) for row in data.workspace_nav),
        product_journeys=journeys,
        journey_routes=journey_routes,
    )
