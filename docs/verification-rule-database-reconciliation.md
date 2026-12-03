# Verification-rule database reconciliation

## Approved database change

On December 3, 2026, the owner approved adding the 13 missing records from
`src/policy_system/migrations/009_recovered_document_verification_rules.sql`
to the external PostgreSQL database configured by `POLICY_SYSTEM_DATABASE_URL`,
while preserving existing records.

This database change **has already been applied**. Merging this document does not
apply a database migration. No application startup or merge hook was added.
The published application's connection was not independently verified.

## Reconciliation

Read-only inspection found 41 verification-rule records corresponding to the
packaged records from migrations 006–008. All 13 records from migration 009
were absent. The inspected database catalog contained no migration-history table,
so this establishes record coverage, not the historical execution of each script.

The verification-rule table's columns, generated quotation checksum, constraints,
indexes, policies, and non-internal triggers were inspected. All 41 quotation
checksums matched their source quotations.

Thirty-five existing records matched the packaged definitions exactly. Six SNAP
initial-application records had one additional definition field:

```text
source_scope:
Federal SNAP baseline only; state and local document procedures are not encoded.
```

Those six records cover income, residency, identity, utility expenses, medical
expenses, and disability evidence. Their record-specific `source_boundary`
warnings remain present, but the assessment code displays `source_scope` first.
Running assessments against the stored and packaged versions confirmed differences
only in displayed scope notes for those comparisons, not matching criteria, status,
review summaries, quotations, citations, or policy dates. The origin of the added
field was not established. The owner explicitly approved preserving these records;
the database-versus-seed display difference remains.

## Application and preservation checks

Only migration 009's existing insert was applied. Validation occurred inside its
transaction before commit:

- Required the expected starting count of 41 and absence of the 13 target IDs.
- Compared every existing verification record, including its recorded-time range
  and definition, before and after the insert; all 41 were unchanged.
- Compared all 13 added records with the packaged source definitions through the
  PostgreSQL repository; all matched.
- Confirmed the resulting total of 54 records, then committed.

No existing records were replaced, no other migrations were rerun, and no
household facts, documents, assessments, or credentials were retained.

## Real-interface verification

The running application's HTTP endpoint
`GET /api/v1/document-verification/rules` and the actual
`python -m policy_system.main mcp` standard-input/output server's
`get_document_verification_rules` tool were exercised against PostgreSQL.
The MCP process had SQL-seed mode disabled and database transactions restricted
to read-only. HTTP responses were compared with MCP results and packaged records,
not merely checked for successful status codes.

For SNAP, Pennsylvania, recertification, on December 3, 2026:

| Purpose | Returned rule | Stored parameter |
| --- | --- | --- |
| Income | `snap-recertification-income-change` | Income change: 5,000 cents |
| Medical expense | `snap-recertification-medical-expense-change` | Expense change: 2,500 cents |
| Utility expense | `snap-recertification-actual-utility-expense` | Expense change: 2,500 cents |

All three HTTP requests returned 200, and all three MCP calls returned
`SOURCE_RULES_FOUND` with identical records. Repeating those three queries for
December 21, 2016, before the stored December 22 start, returned empty lists
through both interfaces and `NO_VERIFIED_AUTHORITY` through MCP.
These were policy queries without household data. No fallback rule values were
introduced.

## Automated checks

With application database environment variables removed:

```bash
env -u DATABASE_URL -u POLICY_SYSTEM_DATABASE_URL \
  -u POLICY_SYSTEM_ALLOW_SEED_SQL_DEV \
  python -m pytest \
  tests/test_document_rule_coverage.py \
  tests/test_document_verification.py \
  tests/test_snap_recertification_document_facts.py \
  tests/test_postgres_policy_publishing.py
```

Result: **78 passed, 12 subtests passed**. The PostgreSQL tests used their own
isolated local database, not the connected application database. The migration
test applies migrations 006–009 twice and checks effective-date boundaries and
PostgreSQL/seed agreement.

This verifies policy availability through HTTP and MCP. It does not establish
genuine staff sign-in, signed-in form behavior, or the published deployment's
database connection.

## Regression protection and revised conflict policy

The isolated PostgreSQL regression now reproduces the 41-record starting state
from migrations 006–008, including the six additional `source_scope` warnings.
It applies migration 009 twice, compares complete stored rows (including
recorded-time ranges and additional definition fields) after each run, and checks
all 13 recovered records against the packaged definitions through the repository.
The second run also preserves every newly inserted row's recorded-time range.

The original `ON CONFLICT (rule_id) DO NOTHING` behavior was exercised against a
differing pre-existing target record: it silently kept that record and inserted
the other missing records. It prevented overwriting, but did not establish agreement
with the packaged rules.

The owner subsequently chose to **stop on differing target records**. Migration
009 now stages its packaged records in a transaction-local table and checks
existing target IDs before inserting anything. Identical records are skipped;
different records raise PostgreSQL error `23505` with the conflicting IDs.
Recorded-time ranges are excluded from the content comparison because installation
times naturally differ; existing ranges are never updated. A write lock keeps
the comparison and insertion consistent while allowing ordinary readers.
The seed-data reader also recognizes the staged definitions.

The conflict regression runs the migration twice against a differing target
definition and explicitly rolls back each failed transaction. It confirms that
all original records, including the conflicting record, remain unchanged and
none of the missing target records are added. The six earlier approved warnings
are outside migration 009's target IDs and are preserved, not treated as conflicts.

Validation after this revision:

- Focused reconciliation checks: **80 passed, 16 subtests passed**.
- Full suite: **235 passed, 6 skipped, 324 subtests passed**. The six skips are
  partner-certification tests requiring their separate PostgreSQL test setup.
- Changed Python files passed Ruff; the seed reader passed mypy.
- Deliberately removing preserved warnings, rewriting recorded-time ranges, or
  bypassing the conflict guard each caused the new regression to fail as intended.
- The application restarted successfully and its public page rendered.

The transaction-local table, write lock, and conflict handling follow PostgreSQL's
documented [temporary-table behavior](https://www.postgresql.org/docs/17/sql-createtable.html),
[lock modes](https://www.postgresql.org/docs/17/explicit-locking.html), and
[`ON CONFLICT` semantics](https://www.postgresql.org/docs/17/sql-insert.html).

This revises the packaged migration only. No automated test used the application
database, and no migration was applied to it during this work. The earlier
reconciliation remains a historical record of what was applied at that time.
