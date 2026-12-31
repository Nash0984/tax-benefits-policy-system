"""The /screener page speaks to residents in plain words; staff views keep their terms."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


@pytest.fixture(scope="module")
def pages() -> dict[str, str]:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    client = TestClient(app)
    out = {}
    for audience in ("public", "caseworker"):
        html = client.get(f"/screener?audience={audience}").text
        # Only the rendered markup; the page script carries both wordings.
        out[audience] = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    return out


@pytest.mark.parametrize(
    "text",
    [
        "See what help your household may get",
        "Example family. Change the answers to see your estimate.",
        "Estimated help, including meals, not only cash.",
        "People in your home",
        "Name or label",
        "Married to",
        "Buys and cooks food with you",
        "Age 60+ or disabled",
        "Self-employment costs",
        "Housing costs",
        "Check what you may get",
        "You may not qualify",
        "We need more information",
        "Download your application summary",
        "Why this answer",
    ],
)
def test_resident_page_uses_plain_words(pages: dict[str, str], text: str) -> None:
    assert text in pages["public"]


@pytest.mark.parametrize("element_id", ["sc-proofs-and-qc", "qc-fields"])
def test_resident_page_hides_staff_checks(pages: dict[str, str], element_id: str) -> None:
    assert re.search(rf'id="{element_id}"[^>]*\shidden', pages["public"])
    assert not re.search(rf'id="{element_id}"[^>]*\shidden', pages["caseworker"])


def test_resident_page_drops_internal_notes_and_raw_statuses(pages: dict[str, str]) -> None:
    assert "Specifies whether" not in pages["public"]
    assert ">MISSING FACTS<" not in pages["public"]
    assert ">INELIGIBLE<" not in pages["public"]


def test_caseworker_page_keeps_its_terms(pages: dict[str, str]) -> None:
    staff = pages["caseworker"]
    for text in ("Dynamic Household Roster", "SNAP P&amp;P", "Sched C Exp", "MISSING FACTS"):
        assert text in staff
    assert "Example family." not in staff


def test_resident_page_shows_one_labelled_card_per_person(pages: dict[str, str]) -> None:
    public = pages["public"]
    assert 'class="roster-cards"' in public
    assert 'id="roster-row-template"' in public
    # Each field carries its own visible label, and the spoken name starts with it.
    assert re.search(r'<span class="roster-label">Pay per month \(\$\)</span>\s*<input', public)
    assert 'aria-label="Pay per month ($), p1"' in public
    assert 'class="usa-checkbox__label" for="buys-food-0">Buys and cooks food with you<' in public


def test_caseworker_page_keeps_the_household_table(pages: dict[str, str]) -> None:
    staff = pages["caseworker"]
    assert "roster-cards" not in staff
    assert 'aria-label="Monthly wages in dollars for p1"' in staff
