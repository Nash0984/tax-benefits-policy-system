"""Navigation and task cards come from stored rows, not from application code."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings
from policy_system.tool_directory import load_tool_directory

ROOT = Path(__file__).resolve().parents[1]


def _client(repo: SeedSqlMemoryRepository) -> TestClient:
    app, _ = create_app_and_mcp(lambda: PolicyService(repo, settings=PolicySystemSettings()))
    return TestClient(app)


def test_a_stored_section_and_card_appear_without_a_code_change() -> None:
    repo = SeedSqlMemoryRepository()
    repo.ref_goal_sections.append((99, dict(
        path="/new-area", title="A stored section", nav="Stored section",
        description="Added through a stored row.", related=["/benefits"],
    )))
    repo.ref_capability_cards.append((99, dict(
        href="/screener", title="Stored duplicate", group="A stored section",
        audience="Anyone", access="No sign-in", access_type="public",
        description="Stored card.", shared_into=[],
    )))
    with _client(repo) as http:
        page = http.get("/new-area")
        assert page.status_code == 200
        assert "<h1>A stored section</h1>" in page.text
        assert "Stored section" in http.get("/").text
        assert "Stored duplicate" in page.text


def test_a_removed_section_is_no_longer_served() -> None:
    repo = SeedSqlMemoryRepository()
    repo.ref_goal_sections[:] = [
        row for row in repo.ref_goal_sections if row[1]["path"] != "/benefits"
    ]
    with _client(repo) as http:
        assert http.get("/benefits").status_code == 404
        assert http.get("/understand-policy").status_code == 200


def test_unknown_single_segment_paths_and_the_api_are_not_shadowed() -> None:
    with _client(SeedSqlMemoryRepository()) as http:
        assert http.get("/not-a-section").status_code == 404
        assert http.get("/api/v1/capabilities").status_code == 200


def test_directory_keeps_shared_cards_from_stored_links() -> None:
    directory = load_tool_directory(SeedSqlMemoryRepository())
    hrefs = {card["href"] for card in directory.cards_for_goal("Find benefits and tax help")}
    assert "/pay-conversion" in hrefs
    assert all("shared_into" not in card for card in directory.cards)
