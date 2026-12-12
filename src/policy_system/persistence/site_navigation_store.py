"""Reads the site's navigation and brand settings for the PostgreSQL and SQL-seed repositories.

Migration 014 holds the goal sections, staff task pages, tool cards and the "All tools" menu.
PostgreSQL reads the tables. The SQL-seed repository reads the same migration file the way it
reads 002_seed_programs.sql, so both repositories show the same pages.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    import psycopg

    from policy_system.interfaces.brand_settings import PostgresBrandStore

SITE_NAVIGATION_MIGRATION = "014_brand_settings_and_site_navigation.sql"


class SiteNavigationData(BaseModel):
    """Goal sections, staff task pages, tool cards and menu links stored in the database."""

    model_config = ConfigDict(frozen=True)
    goal_sections: list[dict[str, Any]]
    staff_pages: list[dict[str, str]]
    capability_cards: list[dict[str, Any]]
    workspace_nav: list[dict[str, str]]


class PostgresSiteNavigationMixin:
    """For PolicyRepository: navigation tables and the brand settings row."""

    _conn: Any

    @contextmanager
    def _checkout(self, *, use_fti: bool = False) -> Iterator[psycopg.Connection[Any]]:
        raise NotImplementedError

    def brand_store(self) -> PostgresBrandStore | None:
        from policy_system.interfaces.brand_settings import PostgresBrandStore

        return PostgresBrandStore(self._conn)

    def read_site_navigation(self) -> SiteNavigationData:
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
        return SiteNavigationData(
            goal_sections=goals, staff_pages=staff, capability_cards=cards, workspace_nav=nav,
        )


_SEED_LOCK = threading.Lock()


def parse_site_navigation_sql(sql_text: str) -> SiteNavigationData:
    """Reads the INSERT rows of migration 014 with the seed repository's SQL reader."""
    from policy_system.persistence.seed_repository import (
        _split_sql_statements,
        _split_sql_tuples,
        _unquote_sql_str,
    )

    goals: list[tuple[int, dict[str, Any]]] = []
    staff: list[dict[str, str]] = []
    cards: list[tuple[int, dict[str, Any]]] = []
    nav: list[tuple[int, dict[str, str]]] = []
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
            cards.extend((int(row[8]), {
                "href": _unquote_sql_str(row[0]), "title": _unquote_sql_str(row[1]),
                "group": _unquote_sql_str(row[2]), "audience": _unquote_sql_str(row[3]),
                "access": _unquote_sql_str(row[4]), "access_type": _unquote_sql_str(row[5]),
                "description": _unquote_sql_str(row[6]),
                "shared_into": json.loads(_unquote_sql_str(row[7])),
            }) for row in rows)
        elif table == "ui_workspace_nav":
            nav.extend((int(row[2]), {
                "path": _unquote_sql_str(row[0]), "label": _unquote_sql_str(row[1]),
            }) for row in rows)
    return SiteNavigationData(
        goal_sections=[row for _, row in sorted(goals, key=lambda item: item[0])],
        staff_pages=sorted(staff, key=lambda row: row["path"]),
        capability_cards=[row for _, row in sorted(cards, key=lambda item: item[0])],
        workspace_nav=[row for _, row in sorted(nav, key=lambda item: item[0])],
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

            path = REPO_ROOT_DIR / "migrations" / SITE_NAVIGATION_MIGRATION
            with _SEED_LOCK:
                if self._site_navigation is None:
                    self._site_navigation = parse_site_navigation_sql(
                        path.read_text(encoding="utf-8")
                    )
        return self._site_navigation
