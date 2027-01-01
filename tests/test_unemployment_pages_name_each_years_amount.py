"""Each jurisdiction's unemployment page names each year's amount from its figures."""

from __future__ import annotations

from policy_system.read_and_change_rules.chapter_text_from_figures import UI_SCHEDULE_CHAPTERS
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
CHAPTERS = {chapter.chapter_id: chapter for chapter, _, end in REPO.chapters if end is None}


def test_utah_names_its_2026_and_2027_maximums() -> None:
    utah = next(cid for cid, name in UI_SCHEDULE_CHAPTERS if name == "Utah")
    summary = CHAPTERS[utah].public_summary
    assert "$806 from January 1, 2026 through December 31, 2026" in summary
    assert "$838 from January 1, 2027" in summary
    assert "$52,700 from January 1, 2027" in summary


def test_every_unemployment_page_takes_its_numbers_from_the_figures() -> None:
    assert len(UI_SCHEDULE_CHAPTERS) == 53
    for chapter_id, name in UI_SCHEDULE_CHAPTERS:
        summary = CHAPTERS[chapter_id].public_summary
        assert summary.startswith(f"The most {name} Unemployment Insurance pays a week is $")
        assert "{" not in summary
