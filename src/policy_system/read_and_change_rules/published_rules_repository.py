"""Storage for the imported rules corpus, published rule revisions and approved source hosts.

The PostgreSQL mixin reads tables from migrations 007 to 009. The seed mixin keeps the same
data in memory for tests and explicit development runs.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleRecord,
)
from policy_system.stored_records.repository_models import PolicyRepositoryProtocol

if TYPE_CHECKING:
    import psycopg

    from policy_system.read_and_change_rules.rules_corpus.rule_publication import (
        PublishedRuleStoreProtocol,
    )

APPROVED_SOURCE_HOSTS_MIGRATION = "013_reference_data_files.sql"
_HOST_ROW = re.compile(r"^\('([a-z0-9.-]+)'\)[,;]?$")


@runtime_checkable
class PublishedRulesRepositoryProtocol(PolicyRepositoryProtocol, Protocol):
    """A policy repository that can also store and read published corpus rules."""

    def published_rule_store(self) -> PublishedRuleStoreProtocol: ...

    def list_published_rules(
        self, jurisdiction: str, as_of: date, as_of_recorded: datetime,
    ) -> list[PublishedRuleRecord]: ...

    def list_approved_source_hosts(self) -> frozenset[str]: ...


def read_approved_source_hosts_from_migration() -> frozenset[str]:
    """Read the host rows from the migration file, the same rows PostgreSQL stores."""
    from policy_system.settings import REPO_ROOT_DIR

    path = REPO_ROOT_DIR / "migrations" / APPROVED_SOURCE_HOSTS_MIGRATION
    hosts: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _HOST_ROW.match(line.strip())
        if match is not None:
            hosts.add(match.group(1))
    return frozenset(hosts)


class PostgresPublishedRulesMixin:
    """Adds published-rule reads to the PostgreSQL repository."""

    @contextmanager
    def _checkout(  # supplied by PolicyRepository
        self, *, use_fti: bool = False,
    ) -> Iterator[psycopg.Connection[Any]]:
        raise NotImplementedError

    def jurisdiction_chain(self, code: str) -> list[str]:  # supplied by PolicyRepository
        raise NotImplementedError

    def published_rule_store(self) -> PublishedRuleStoreProtocol:
        from policy_system.read_and_change_rules.rules_corpus.published_rule_store import (
            PostgresPublishedRuleStore,
        )

        return PostgresPublishedRuleStore(self._checkout)

    def list_published_rules(
        self, jurisdiction: str, as_of: date, as_of_recorded: datetime,
    ) -> list[PublishedRuleRecord]:
        from psycopg.rows import dict_row

        from policy_system.stored_records.repository import _PARAMETER_SNAPSHOT_CACHE

        chain = self.jurisdiction_chain(jurisdiction)
        if not chain:
            return []
        cache = _PARAMETER_SNAPSHOT_CACHE.get()
        cache_key = (tuple(chain), as_of, as_of_recorded)
        if cache is not None and cache_key in cache.published_rules:
            return list(cache.published_rules[cache_key])
        with self._checkout() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT rule_record
                FROM published_rules
                WHERE jurisdiction_code = ANY(%s)
                  AND effective_period @> %s::date
                  AND recorded_period @> %s::timestamptz
                ORDER BY program_code, rule_id, version
            """, (chain, as_of, as_of_recorded))
            records = [
                PublishedRuleRecord.model_validate(row["rule_record"]) for row in cur.fetchall()
            ]
        if cache is not None:
            cache.published_rules[cache_key] = records
        return list(records)

    def list_approved_source_hosts(self) -> frozenset[str]:
        with self._checkout() as conn, conn.cursor() as cur:
            cur.execute("SELECT host FROM approved_source_hosts")
            return frozenset(str(row[0]) for row in cur.fetchall())


class SeedPublishedRulesMixin:
    """Keeps published rules in memory, with the same conflict rules as PostgreSQL."""

    _published_rules: list[PublishedRuleRecord]
    _published_rule_store: PublishedRuleStoreProtocol
    _approved_source_hosts: frozenset[str]

    def jurisdiction_chain(self, code: str) -> list[str]:  # supplied by the seed repository
        raise NotImplementedError

    @property
    def published_rules(self) -> list[PublishedRuleRecord]:
        """The in-memory list of published revisions, shared with the rule store."""
        if "_published_rules" not in self.__dict__:
            self._published_rules = []
        return self._published_rules

    def published_rule_store(self) -> PublishedRuleStoreProtocol:
        if "_published_rule_store" not in self.__dict__:
            from policy_system.read_and_change_rules.rules_corpus.published_rule_store import (
                MemoryPublishedRuleStore,
            )

            self._published_rule_store = MemoryPublishedRuleStore(self.published_rules)
        return self._published_rule_store

    def list_published_rules(
        self, jurisdiction: str, as_of: date, as_of_recorded: datetime,
    ) -> list[PublishedRuleRecord]:
        chain = self.jurisdiction_chain(jurisdiction)
        return [
            rule for rule in self.published_rules
            if rule.jurisdiction_code in chain
            and rule.effective_from <= as_of
            and (rule.effective_to is None or as_of < rule.effective_to)
            and rule.recorded_from <= as_of_recorded
            and (rule.recorded_to is None or as_of_recorded < rule.recorded_to)
        ]

    def list_approved_source_hosts(self) -> frozenset[str]:
        if "_approved_source_hosts" not in self.__dict__:
            self._approved_source_hosts = read_approved_source_hosts_from_migration()
        return self._approved_source_hosts
