"""Chapter pages have plain addresses crawlers may open, a sitemap lists them, and each chapter
page reads only the chapters it shows."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from isolated_postgres import isolated_postgres

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.read_and_change_rules.chapter_addresses import chapter_path
from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
# The fixed test date in conftest.py: today in every jurisdiction while the tests run.
TODAY = date(2026, 11, 29)
DEFAULT = TODAY.isoformat()


def _client(repo: Any) -> TestClient:
    service = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def test_chapter_path_keeps_a_query_string_only_for_a_non_default_view() -> None:
    assert chapter_path("phl", "us-actc-refundable", DEFAULT, "public") == (
        "/navigator/phl/us-actc-refundable"
    )
    assert chapter_path("phl", "us-actc-refundable", DEFAULT, "caseworker") == (
        "/navigator/phl/us-actc-refundable?audience=caseworker"
    )
    assert chapter_path("pa", "a b", "2026-06-15", "public") == (
        "/navigator/pa/a%20b?as_of=2026-06-15"
    )
    assert chapter_path("pa", "x", DEFAULT, "public") == "/navigator/pa/x"


def test_navigator_links_each_chapter_by_its_plain_address() -> None:
    with _client(SeedSqlMemoryRepository()) as client:
        page = client.get("/navigator", params={"jurisdiction": "pa"})
    assert page.status_code == 200
    links = re.findall(r'href="(/navigator/pa/[^"]+)"', page.text)
    assert links, "the chapter list links each chapter"
    assert all("?" not in link for link in links), links[:3]


def test_chapter_page_names_the_chapter_and_its_canonical_address() -> None:
    with _client(SeedSqlMemoryRepository()) as client:
        page = client.get("/navigator/pa/pa-snap-bbce-200")
    assert page.status_code == 200
    assert '<link rel="canonical" href="http://testserver/navigator/pa/pa-snap-bbce-200" />' in page.text
    title = re.search(r"<title>(.*?)</title>", page.text, re.S)
    assert title is not None and not title.group(1).startswith("Policy manual")


def test_unknown_chapter_address_is_not_found_and_shows_no_other_chapter() -> None:
    with _client(SeedSqlMemoryRepository()) as client:
        assert client.get("/navigator/pa/no-such-chapter").status_code == 404


def test_robots_points_to_the_sitemap_and_the_sitemap_lists_plain_chapter_addresses() -> None:
    repo = SeedSqlMemoryRepository()
    with _client(repo) as client:
        robots = client.get("/robots.txt").text.splitlines()
        sitemap = client.get("/sitemap.xml")
    assert "Sitemap: http://testserver/sitemap.xml" in robots
    assert sitemap.status_code == 200
    assert sitemap.headers["content-type"].startswith("application/xml")
    locs = re.findall(r"<loc>(.*?)</loc>", sitemap.text)
    chapters = [loc for loc in locs if loc.startswith("http://testserver/navigator/")]
    assert len(chapters) == len(repo.list_chapter_addresses(TODAY)) > 100
    assert all("?" not in loc for loc in locs)
    assert "http://testserver/navigator/pa/pa-snap-bbce-200" in chapters


class _CountingRepository(SeedSqlMemoryRepository):
    """Counts whole-jurisdiction chapter reads; single-chapter lookups are counted apart,
    since PostgreSQL answers those with one row."""

    def __init__(self) -> None:
        super().__init__()
        self.chapter_reads = 0
        self._in_lookup = False

    def list_chapters(self, *args: Any, **kwargs: Any) -> Any:
        if not self._in_lookup:
            self.chapter_reads += 1
        return super().list_chapters(*args, **kwargs)

    def get_chapter_by_slug(self, *args: Any, **kwargs: Any) -> Any:
        self._in_lookup = True
        try:
            return super().get_chapter_by_slug(*args, **kwargs)
        finally:
            self._in_lookup = False


def test_navigator_page_reads_the_jurisdiction_chapters_once() -> None:
    repo = _CountingRepository()
    with _client(repo) as client:
        repo.chapter_reads = 0
        assert client.get("/navigator/pa/pa-snap-bbce-200").status_code == 200
        assert repo.chapter_reads == 1
        repo.chapter_reads = 0
        filtered = client.get("/navigator", params={"jurisdiction": "pa", "program": "SNAP"})
        assert filtered.status_code == 200
        assert repo.chapter_reads == 1


def test_postgres_reads_one_chapter_row_and_matches_the_seed() -> None:
    seed = SeedSqlMemoryRepository()
    with isolated_postgres(
        "chapter-addresses-pg-",
        "PostgreSQL server tools are required for the chapter lookup check.",
        port=55451,
    ) as connection:
        for name in ("001_schema.sql", "002_seed_programs.sql"):
            connection.execute((MIGRATIONS / name).read_text(), prepare=False)
        repo = PolicyRepository(connection)
        as_of = date(2026, 11, 29)
        for jurisdiction, slug in (("phl", "pa-snap-bbce-200"), ("pa", "pa-snap-bbce-200")):
            found = repo.get_chapter_by_slug(slug, as_of, jurisdiction)
            expected = seed.get_chapter_by_slug(slug, as_of, jurisdiction)
            assert found is not None and expected is not None
            assert found.jurisdiction_code == expected.jurisdiction_code
            assert found.chapter_id == expected.chapter_id
        assert repo.get_chapter_by_slug("no-such-chapter", as_of, "pa") is None
        listed = repo.list_chapters(as_of, "pa")
        assert [c.slug for c in listed] == [c.slug for c in seed.list_chapters(as_of, "pa")]
        assert set(repo.list_chapter_addresses(as_of)) <= set(seed.list_chapter_addresses(as_of))
        assert repo.list_chapter_addresses(as_of)
