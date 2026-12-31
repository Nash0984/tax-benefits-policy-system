from __future__ import annotations

from datetime import date, datetime

from policy_system.stored_records.repository_models import (
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
)


class ChapterLookupMixin:
    """Chapter lookup for the in-memory seed repository, built on ``list_chapters``.

    The PostgreSQL repository reads the one row in SQL instead of every chapter in the jurisdiction.
    """

    def get_chapter_by_slug(
        self: PolicyRepositoryProtocol,
        slug: str,
        as_of: date,
        jurisdiction: str,
        as_of_recorded: datetime | None = None,
    ) -> PolicyChapterRecord | None:
        for chapter in self.list_chapters(
            as_of=as_of,
            jurisdiction=jurisdiction,
            as_of_recorded=as_of_recorded,
        ):
            if chapter.slug == slug:
                return chapter
        return None
