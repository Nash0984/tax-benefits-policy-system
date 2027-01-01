"""Read the shared product journeys and task catalog from PostgreSQL or SQL seeds.

Migrations 014, 024 and 025 supply the task catalog, connected journeys, redirects and current
access labels. Both repository types read the same seed data.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    import psycopg

    from policy_system.web_app.brand_settings import PostgresBrandStore

SITE_NAVIGATION_MIGRATION = "014_brand_settings_and_site_navigation.sql"
SITE_NAVIGATION_CACHE_SECONDS = 300.0


class SiteNavigationData(BaseModel):
    """Product journeys, routes, staff task pages and capability links from the database."""

    model_config = ConfigDict(frozen=True)
    goal_sections: list[dict[str, Any]]
    staff_pages: list[dict[str, str]]
    capability_cards: list[dict[str, Any]]
    workspace_nav: list[dict[str, str]]
    product_journeys: list[dict[str, Any]]
    product_journey_steps: list[dict[str, Any]]
    product_journey_routes: list[dict[str, Any]]


class PostgresSiteNavigationMixin:
    """For PolicyRepository: navigation tables and the brand settings row."""

    _conn: Any
    _site_navigation_cache: tuple[float, SiteNavigationData]

    @contextmanager
    def _checkout(self, *, use_fti: bool = False) -> Iterator[psycopg.Connection[Any]]:
        raise NotImplementedError

    def brand_store(self) -> PostgresBrandStore | None:
        from policy_system.web_app.brand_settings import PostgresBrandStore

        return PostgresBrandStore(self._conn)

    def read_site_navigation(self) -> SiteNavigationData:
        """The navigation tables, kept for a few minutes: every page shows them, and only a
        migration changes them."""
        cached: tuple[float, SiteNavigationData] | None = getattr(self, "_site_navigation_cache", None)
        now = time.monotonic()
        if cached is not None and now - cached[0] < SITE_NAVIGATION_CACHE_SECONDS:
            return cached[1]
        data = self._read_site_navigation_rows()
        self._site_navigation_cache = (now, data)
        return data

    def _read_site_navigation_rows(self) -> SiteNavigationData:
        from psycopg.rows import dict_row

        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT path, title, nav_label AS nav, description, related_paths AS related"
                " FROM ui_goal_sections ORDER BY sort_order, path"
            )
            goals = [dict(row) for row in cur.fetchall()]
            cur.execute("SELECT path, title, view FROM ui_staff_pages ORDER BY path")
            staff = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT href, title, group_title AS \"group\", audience, access, access_type,"
                " description, shared_into FROM ui_capability_cards ORDER BY sort_order, href"
            )
            cards = [dict(row) for row in cur.fetchall()]
            cur.execute("SELECT path, label FROM ui_workspace_nav ORDER BY sort_order, path")
            nav = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT journey_key, path, nav_label, title, audience, description, outcome"
                " FROM ui_product_journeys ORDER BY sort_order, journey_key"
            )
            journeys = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT journey_key, step_order, title, description, href, step_kind"
                " FROM ui_product_journey_steps ORDER BY journey_key, step_order"
            )
            journey_steps = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT route_path, journey_key, display_label, include_descendants,"
                " redirect_to FROM ui_product_journey_routes ORDER BY sort_order, route_path"
            )
            journey_routes = [dict(row) for row in cur.fetchall()]
        return SiteNavigationData(
            goal_sections=goals,
            staff_pages=staff,
            capability_cards=cards,
            workspace_nav=nav,
            product_journeys=journeys,
            product_journey_steps=journey_steps,
            product_journey_routes=journey_routes,
        )


_SEED_LOCK = threading.Lock()


def parse_site_navigation_sql(sql_text: str) -> SiteNavigationData:
    """Read navigation rows and later seed overrides with the repository's SQL reader."""
    from policy_system.stored_records.seed_repository import (
        _split_sql_statements,
        _split_sql_tuples,
        _unquote_sql_str,
    )

    goals: list[tuple[int, dict[str, Any]]] = []
    staff: list[dict[str, str]] = []
    cards: dict[str, tuple[int, dict[str, Any]]] = {}
    nav: list[tuple[int, dict[str, str]]] = []
    journeys: list[tuple[int, dict[str, Any]]] = []
    journey_steps: list[dict[str, Any]] = []
    journey_routes: list[tuple[int, dict[str, Any]]] = []
    prefix = "INSERT INTO "
    for statement in _split_sql_statements(sql_text):
        if not statement.startswith(prefix):
            continue
        table = statement[len(prefix):].split(" ", 1)[0]
        values = statement.split(" VALUES", 1)[1].split("\nON CONFLICT", 1)[0]
        rows = _split_sql_tuples(values)
        if table == "ui_goal_sections":
            goals.extend((int(row[5]), {
                "path": _unquote_sql_str(row[0]), "title": _unquote_sql_str(row[1]),
                "nav": _unquote_sql_str(row[2]), "description": _unquote_sql_str(row[3]),
                "related": json.loads(_unquote_sql_str(row[4])),
            }) for row in rows)
        elif table == "ui_staff_pages":
            staff.extend({
                "path": _unquote_sql_str(row[0]), "title": _unquote_sql_str(row[1]),
                "view": _unquote_sql_str(row[2]),
            } for row in rows)
        elif table == "ui_capability_cards":
            for row in rows:
                card = {
                    "href": _unquote_sql_str(row[0]), "title": _unquote_sql_str(row[1]),
                    "group": _unquote_sql_str(row[2]), "audience": _unquote_sql_str(row[3]),
                    "access": _unquote_sql_str(row[4]), "access_type": _unquote_sql_str(row[5]),
                    "description": _unquote_sql_str(row[6]),
                    "shared_into": json.loads(_unquote_sql_str(row[7])),
                }
                cards[card["href"]] = (int(row[8]), card)
        elif table == "ui_workspace_nav":
            nav.extend((int(row[2]), {
                "path": _unquote_sql_str(row[0]), "label": _unquote_sql_str(row[1]),
            }) for row in rows)
        elif table == "ui_product_journeys":
            journeys.extend((int(row[7]), {
                "journey_key": _unquote_sql_str(row[0]),
                "path": _unquote_sql_str(row[1]),
                "nav_label": _unquote_sql_str(row[2]),
                "title": _unquote_sql_str(row[3]),
                "audience": _unquote_sql_str(row[4]),
                "description": _unquote_sql_str(row[5]),
                "outcome": _unquote_sql_str(row[6]),
            }) for row in rows)
        elif table == "ui_product_journey_steps":
            journey_steps.extend({
                "journey_key": _unquote_sql_str(row[0]),
                "step_order": int(row[1]),
                "title": _unquote_sql_str(row[2]),
                "description": _unquote_sql_str(row[3]),
                "href": _unquote_sql_str(row[4]),
                "step_kind": _unquote_sql_str(row[5]),
            } for row in rows)
        elif table == "ui_product_journey_routes":
            journey_routes.extend((int(row[5]), {
                "route_path": _unquote_sql_str(row[0]),
                "journey_key": _unquote_sql_str(row[1]),
                "display_label": _unquote_sql_str(row[2]),
                "include_descendants": row[3].strip().lower() == "true",
                "redirect_to": (
                    None if row[4].strip().upper() == "NULL" else _unquote_sql_str(row[4])
                ),
            }) for row in rows)
    nav_by_path = {row["path"]: (order, row) for order, row in nav}
    journeys_by_key = {
        row["journey_key"]: (order, row)
        for order, row in journeys
    }
    steps_by_key = {
        (row["journey_key"], row["step_order"]): row
        for row in journey_steps
    }
    routes_by_path = {
        row["route_path"]: (order, row)
        for order, row in journey_routes
    }
    return SiteNavigationData(
        goal_sections=[row for _, row in sorted(goals, key=lambda item: item[0])],
        staff_pages=sorted(staff, key=lambda row: row["path"]),
        capability_cards=[
            row for _, row in sorted(cards.values(), key=lambda item: item[0])
        ],
        workspace_nav=[
            row for _, row in sorted(nav_by_path.values(), key=lambda item: (item[0], item[1]["path"]))
        ],
        product_journeys=[
            row for _, row in sorted(
                journeys_by_key.values(),
                key=lambda item: (item[0], item[1]["journey_key"]),
            )
        ],
        product_journey_steps=sorted(
            steps_by_key.values(),
            key=lambda row: (row["journey_key"], row["step_order"]),
        ),
        product_journey_routes=[
            row for _, row in sorted(
                routes_by_path.values(),
                key=lambda item: (item[0], item[1]["route_path"]),
            )
        ],
    )


class SeedSiteNavigationMixin:
    """For SeedSqlMemoryRepository: navigation from the migration file; brand settings read-only."""

    _site_navigation: SiteNavigationData | None = None

    def brand_store(self) -> PostgresBrandStore | None:
        # SQL-seed development has no saved settings and never claims to persist them.
        return None

    def read_site_navigation(self) -> SiteNavigationData:
        if self._site_navigation is None:
            from policy_system.settings import REPO_ROOT_DIR

            migrations = (
                REPO_ROOT_DIR / "migrations" / SITE_NAVIGATION_MIGRATION,
                REPO_ROOT_DIR / "migrations" / "024_product_journeys.sql",
                REPO_ROOT_DIR / "migrations" / "025_review_queue_access.sql",
                REPO_ROOT_DIR / "migrations" / "054_audience_based_software_workspace.sql",
                REPO_ROOT_DIR / "migrations" / "055_screening_step_pages.sql",
            )
            with _SEED_LOCK:
                if self._site_navigation is None:
                    self._site_navigation = parse_site_navigation_sql(
                        "\n".join(path.read_text(encoding="utf-8") for path in migrations)
                    )
        return self._site_navigation
