"""Transactional corpus storage and activation; no case or household data."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from policy_system.axiom_contracts import AxiomRuleRecord
from policy_system.axiom_corpus import axiom_corpus_records, axiom_corpus_summary
from policy_system.axiom_publication import (
    AxiomPublicationConflict,
    _digest,
    validate_activation_conflicts,
    validate_activation_parameters,
)

if TYPE_CHECKING:
    import psycopg

    from policy_system.repository import PolicyRepositoryProtocol


def _source_snapshot() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source = axiom_corpus_summary()["source"]
    records = axiom_corpus_records()
    identities = {(item["collection"], item["item_id"]) for item in records}
    if len(identities) != len(records):
        raise AxiomPublicationConflict("The corpus repeats a source identity within a collection.")
    return source, records


def _publication_identity(record: dict[str, Any]) -> dict[str, Any]:
    return {
        key: record[key] for key in (
            "source_record_id", "source_collection", "source_digest",
            "local_revision_id", "rule_id",
            "program_code", "jurisdiction_code", "version", "effective_from", "effective_to",
        )
    }


def _validate_stored_source(
    proposal: AxiomRuleRecord, records: list[dict[str, Any]],
) -> None:
    matching = [
        row for row in records
        if row["item_id"] == proposal.source_record_id
        and row["collection"] == proposal.source_collection
    ]
    if not matching:
        raise AxiomPublicationConflict("Load the exact source record before activation.")
    for row in matching:
        if (
            row["source_record_digest"] != proposal.source_digest
            or row["z3_logic"] != proposal.source_expression
            or row["source_record_id"] != proposal.rule_id
            or row["program_code"] != proposal.program_code
            or row["jurisdiction_code"] != proposal.jurisdiction_code
        ):
            raise AxiomPublicationConflict(
                "The stored source content does not match the reviewed rule."
            )


def _prepare_publication(
    proposal: AxiomRuleRecord,
    expected_previous_revision_id: str | None,
    current: list[AxiomRuleRecord],
    repo: PolicyRepositoryProtocol,
    recorded_at: datetime,
) -> tuple[AxiomRuleRecord, AxiomRuleRecord | None]:
    previous = None
    if expected_previous_revision_id is not None:
        previous = next((
            rule for rule in current
            if rule.local_revision_id == expected_previous_revision_id
        ), None)
        if previous is None:
            raise AxiomPublicationConflict("The reviewed revision is no longer current.")
        if (
            proposal.rule_id, proposal.program_code, proposal.jurisdiction_code,
            proposal.effective_from, proposal.effective_to,
        ) != (
            previous.rule_id, previous.program_code, previous.jurisdiction_code,
            previous.effective_from, previous.effective_to,
        ):
            raise AxiomPublicationConflict(
                "A replacement must retain the reviewed identity and effective interval; "
                "no historical interval was overwritten."
            )
    published = proposal.model_copy(update={
        "recorded_from": recorded_at,
        "recorded_to": None,
        "version": previous.version + 1 if previous else 1,
    })
    published = AxiomRuleRecord.model_validate(published.model_dump())
    validate_activation_parameters(published, repo, recorded_at)
    others = [rule for rule in current if rule is not previous]
    validate_activation_conflicts(published, others, repo)
    return published, previous


class MemoryAxiomPolicyStore:
    """Explicit development-seed adapter, with the same conflict rules as PostgreSQL."""

    def __init__(self, published: list[AxiomRuleRecord]) -> None:
        from threading import RLock

        self.published = published
        self.imported: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._lock = RLock()

    def import_corpus(self) -> dict[str, Any]:
        source, records = _source_snapshot()
        revision = source["revision"]
        incoming = {
            (revision, row["collection"], row["item_id"]): row for row in records
        }
        with self._lock:
            for key, row in self.imported.items():
                if key[0] == revision and (
                    key not in incoming or _digest(row) != _digest(incoming[key])
                ):
                    raise AxiomPublicationConflict(
                        "Stored source content differs; the import was not changed."
                    )
            inserted = sum(key not in self.imported for key in incoming)
            self.imported.update(incoming)
            return {**self.status(), "inserted_records": inserted}

    def status(self) -> dict[str, Any]:
        source, records = _source_snapshot()
        revision = source["revision"]
        rows = [
            row for key, row in self.imported.items() if key[0] == revision
        ]
        return {
            "source_revision": revision,
            "expected_records": len(records),
            "stored_records": len(rows),
            "collections": dict(sorted(Counter(row["collection"] for row in rows).items())),
            "current_published_rules": sum(
                rule.recorded_to is None for rule in self.published
            ),
            "current_publications": [
                _publication_identity(rule.model_dump(mode="json"))
                for rule in self.published if rule.recorded_to is None
            ],
            "storage_mode": "explicit_development_seed",
        }

    def publish(
        self,
        proposal: AxiomRuleRecord,
        expected_previous_revision_id: str | None,
        repo: PolicyRepositoryProtocol,
    ) -> AxiomRuleRecord:
        with self._lock:
            _validate_stored_source(proposal, [
                row for key, row in self.imported.items()
                if key[0] == proposal.source_revision and key[1] == proposal.source_collection
            ])
            current = [rule for rule in self.published if rule.recorded_to is None]
            published, previous = _prepare_publication(
                proposal, expected_previous_revision_id, current, repo, datetime.now(UTC),
            )
            if previous:
                index = self.published.index(previous)
                self.published[index] = previous.model_copy(
                    update={"recorded_to": published.recorded_from},
                )
            self.published.append(published)
            return published

    def check(
        self,
        proposal: AxiomRuleRecord,
        expected_previous_revision_id: str | None,
        repo: PolicyRepositoryProtocol,
    ) -> None:
        with self._lock:
            _validate_stored_source(proposal, [
                row for key, row in self.imported.items()
                if key[0] == proposal.source_revision and key[1] == proposal.source_collection
            ])
            _prepare_publication(
                proposal, expected_previous_revision_id,
                [rule for rule in self.published if rule.recorded_to is None],
                repo, datetime.now(UTC),
            )


class PostgresAxiomPolicyStore:
    """One existing database, immutable imports and serialized publication."""

    def __init__(self, connection: psycopg.Connection[Any]) -> None:
        self.connection = connection

    def _lock(self, cursor: Any) -> None:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            ("policy-system:axiom-policy-publication",),
        )

    def import_corpus(self) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        source, records = _source_snapshot()
        revision = source["revision"]
        incoming = {
            (row["collection"], row["item_id"]): row for row in records
        }
        with self.connection.transaction(), self.connection.cursor() as cursor:
            self._lock(cursor)
            cursor.execute("""
                SELECT collection, item_id, item_digest
                FROM imported_axiom_records WHERE source_revision = %s
            """, (revision,))
            existing = {(row[0], row[1]): row[2] for row in cursor.fetchall()}
            for key, digest in existing.items():
                if key not in incoming or digest != _digest(incoming[key]):
                    raise AxiomPublicationConflict(
                        "Stored source content differs; the entire import was rolled back."
                    )
            added = [
                row for key, row in incoming.items() if key not in existing
            ]
            cursor.executemany("""
                INSERT INTO imported_axiom_records (
                    source_revision, collection, item_id, item_digest,
                    source_digest, source_repository, archive_digest, source_record
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, [
                (
                    revision, row["collection"], row["item_id"], _digest(row),
                    row["source_record_digest"], source["repository"],
                    source["archive_sha256"], Jsonb(row),
                )
                for row in added
            ])
            result = self.status()
            if result["stored_records"] != len(records):
                raise AxiomPublicationConflict("The stored corpus total did not reconcile.")
            return {**result, "inserted_records": len(added)}

    def status(self) -> dict[str, Any]:
        source, records = _source_snapshot()
        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT collection, count(*) FROM imported_axiom_records
                WHERE source_revision = %s GROUP BY collection ORDER BY collection
            """, (source["revision"],))
            collections = dict(cursor.fetchall())
            cursor.execute("""
                SELECT rule_record FROM published_axiom_rules
                WHERE upper_inf(recorded_period)
            """)
            publications = [row[0] for row in cursor.fetchall()]
        return {
            "source_revision": source["revision"],
            "expected_records": len(records),
            "stored_records": sum(collections.values()),
            "collections": collections,
            "current_published_rules": len(publications),
            "current_publications": [_publication_identity(row) for row in publications],
            "storage_mode": "postgresql",
        }

    def publish(
        self,
        proposal: AxiomRuleRecord,
        expected_previous_revision_id: str | None,
        repo: PolicyRepositoryProtocol,
    ) -> AxiomRuleRecord:
        from psycopg.types.json import Jsonb

        with self.connection.transaction(), self.connection.cursor() as cursor:
            self._lock(cursor)
            cursor.execute("""
                SELECT source_record, item_digest FROM imported_axiom_records
                WHERE source_revision = %s AND collection = %s AND item_id = %s
            """, (
                proposal.source_revision, proposal.source_collection, proposal.source_record_id,
            ))
            rows = cursor.fetchall()
            if any(_digest(row[0]) != row[1] for row in rows):
                raise AxiomPublicationConflict("The stored source integrity check failed.")
            _validate_stored_source(proposal, [row[0] for row in rows])
            cursor.execute("""
                SELECT rule_record FROM published_axiom_rules
                WHERE upper_inf(recorded_period) FOR UPDATE
            """)
            current = [
                AxiomRuleRecord.model_validate(row[0]) for row in cursor.fetchall()
            ]
            cursor.execute("SELECT clock_timestamp()")
            row = cursor.fetchone()
            if row is None:
                raise RuntimeError("The publication timestamp was unavailable.")
            recorded_at = row[0]
            published, previous = _prepare_publication(
                proposal, expected_previous_revision_id, current, repo, recorded_at,
            )
            if previous:
                closed = previous.model_copy(update={"recorded_to": recorded_at})
                cursor.execute("""
                    UPDATE published_axiom_rules
                    SET recorded_period = tstzrange(%s, %s, '[)'), rule_record = %s
                    WHERE local_revision_id = %s
                """, (
                    previous.recorded_from, recorded_at,
                    Jsonb(closed.model_dump(mode="json")), previous.local_revision_id,
                ))
            cursor.execute("""
                INSERT INTO published_axiom_rules (
                    local_revision_id, rule_id, program_code, jurisdiction_code,
                    version, effective_period, recorded_period, rule_record
                ) VALUES (%s, %s, %s, %s, %s,
                          daterange(%s, %s, '[)'), tstzrange(%s, NULL, '[)'), %s)
            """, (
                published.local_revision_id, published.rule_id, published.program_code,
                published.jurisdiction_code, published.version,
                published.effective_from, published.effective_to, recorded_at,
                Jsonb(published.model_dump(mode="json")),
            ))
            return published

    def check(
        self,
        proposal: AxiomRuleRecord,
        expected_previous_revision_id: str | None,
        repo: PolicyRepositoryProtocol,
    ) -> None:
        with self.connection.transaction(), self.connection.cursor() as cursor:
            self._lock(cursor)
            cursor.execute("""
                SELECT source_record, item_digest FROM imported_axiom_records
                WHERE source_revision = %s AND collection = %s AND item_id = %s
            """, (
                proposal.source_revision, proposal.source_collection, proposal.source_record_id,
            ))
            sources = cursor.fetchall()
            if any(_digest(row[0]) != row[1] for row in sources):
                raise AxiomPublicationConflict("The stored source integrity check failed.")
            _validate_stored_source(proposal, [row[0] for row in sources])
            cursor.execute("""
                SELECT rule_record FROM published_axiom_rules
                WHERE upper_inf(recorded_period)
            """)
            current = [
                AxiomRuleRecord.model_validate(row[0]) for row in cursor.fetchall()
            ]
            _prepare_publication(
                proposal, expected_previous_revision_id, current, repo, datetime.now(UTC),
            )
