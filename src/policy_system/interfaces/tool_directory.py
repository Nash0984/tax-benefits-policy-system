"""User-facing entry points, read from the navigation tables of migration 014."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from policy_system.persistence.site_navigation_store import SiteNavigationData


@dataclass(frozen=True)
class ToolDirectory:
    """Goal sections, staff pages, task cards and workspace links for one request."""

    goal_sections: tuple[dict[str, Any], ...]
    staff_pages: dict[str, tuple[str, str]]
    cards: tuple[dict[str, Any], ...]
    workspace_nav: tuple[tuple[str, str], ...]
    shared_cards: dict[str, frozenset[str]]

    @property
    def nav_items(self) -> tuple[tuple[str, str], ...]:
        return tuple((section["path"], section["nav"]) for section in self.goal_sections)

    def cards_for_goal(self, title: str) -> list[dict[str, Any]]:
        """Include shared tasks where useful without duplicating their implementation."""
        goal_cards = [card for card in self.cards if card["group"] == title]
        goal_hrefs = {card["href"] for card in goal_cards}
        shared = self.shared_cards.get(title, frozenset())
        return goal_cards + [
            card for card in self.cards
            if card["href"] in shared and card["href"] not in goal_hrefs
        ]


def load_tool_directory(repo: object) -> ToolDirectory:
    reader = getattr(repo, "read_site_navigation", None)
    if not callable(reader):
        raise TypeError("This repository cannot read the site navigation tables.")
    data: SiteNavigationData = reader()
    shared: dict[str, set[str]] = {}
    cards: list[dict[str, Any]] = []
    for row in data.capability_cards:
        card = {key: value for key, value in row.items() if key != "shared_into"}
        cards.append(card)
        for goal_title in row.get("shared_into", []):
            shared.setdefault(goal_title, set()).add(card["href"])
    return ToolDirectory(
        goal_sections=tuple(data.goal_sections),
        staff_pages={row["path"]: (row["title"], row["view"]) for row in data.staff_pages},
        cards=tuple(cards),
        workspace_nav=tuple((row["path"], row["label"]) for row in data.workspace_nav),
        shared_cards={title: frozenset(hrefs) for title, hrefs in shared.items()},
    )
