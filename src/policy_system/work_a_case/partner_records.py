"""Partner certification storage for the PostgreSQL and seed repositories.

Partner records live only in PostgreSQL (migration 005). The seed repository, used by
tests and explicit dev runs, has no partner store, so the partner API answers 503 there.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    import psycopg

    from policy_system.work_a_case.partners.certification_records import PostgresPartnerStore


class PartnerRecordsRepositoryMixin:
    """Adds ``partner_store()`` to ``PolicyRepository``, sharing its connection pool."""

    def partner_store(self) -> PostgresPartnerStore:
        from policy_system.work_a_case.partners.certification_records import PostgresPartnerStore

        repository = cast(Any, self)

        def checkout() -> AbstractContextManager[psycopg.Connection[Any]]:
            return cast(
                "AbstractContextManager[psycopg.Connection[Any]]",
                repository._checkout(use_fti=False),
            )

        return PostgresPartnerStore(checkout)


class PartnerRecordsSeedMixin:
    """The seed repository keeps no partner records."""

    def partner_store(self) -> None:
        return None
