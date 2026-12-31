# Verification-rule database reconciliation

## Read-only operator check

Run this command explicitly against the configured PostgreSQL database:

```bash
python -m policy_system check-verification-rules \
  --as-of 2026-12-03 --jurisdiction phl
```

The installed `policy-system check-verification-rules` entry point is equivalent.
`POLICY_SYSTEM_DATABASE_URL` takes precedence over `DATABASE_URL`. Supply either
through the environment; do not put a connection string on the command line.
There is no seed-mode fallback, even if development seed mode is enabled elsewhere.
The command is not run at startup, merge, or publication.

Output is **text only**, as selected by the owner. Exit codes are:

- **0:** required tables have unrestricted row visibility for the effective role,
  and all packaged records agree, apart from exact approved additions.
- **1:** missing records, changed fields, unapproved additions, additional database
  records, records outside the current recorded-time window, jurisdiction ancestry
  differences, or differences in date/jurisdiction query results require review.
- **2:** the check could not complete, including connection failure, missing table
  or column, insufficient read permissions, unknown requested jurisdiction, invalid
  data, timeout, or failure to read the packaged definitions. Partial comparisons
  are not printed as successful reports.

The owner selected **stop before comparison** when unrestricted database visibility
cannot be established. The report then says `Result: INCOMPLETE_COVERAGE` and exits
**2**, identifying the affected table and reason. No record counts, missing-record
classifications, or partial comparisons are produced. A hidden row is not evidence
that a rule is absent. An authorized database operator must review access separately;
the command never repairs permissions or switches roles.

The expected IDs and complete policy definitions are parsed separately from
migrations 010 and 011 (GitHub main's 006 to 009, plus the Maine rule from main's 013)
using the SQL-seed parser in `policy_system.check_documents.repository_document_rules`. The check compares every
record field, including source text, generated quotation checksum, policy dates,
and every nested definition field. JSON object ordering is immaterial; list order
and boolean-versus-number differences are preserved. Reports identify changed,
missing, and additional field paths without printing arbitrary stored field values.
Database records with other IDs are reported separately, not silently ignored.

Only the six exact ID/`source_scope`/value combinations documented below are approved
additions. The reviewed approval data is stored in the
`verification_rule_approved_additions` table (migration 013, GitHub main's 015), which the select-only
reconciliation role must be able to read. Approvals stored in the audited database are
only as trustworthy as who can write that table, so restrict writes to the same operators
who apply migrations.
Other changes on those same records still require review. This approval is a
reporting classification, not a runtime rule substitution or a database update.
The extra scope note changes the displayed note because `source_scope` takes
precedence over `source_boundary`; reports call out that intentional difference.

Without `--as-of`, the policy query date is the operator machine's current date.
Without `--jurisdiction`, query checks cover every native jurisdiction/program pair
in the packaged rules. With `--jurisdiction`, they cover all packaged programs for
the requested jurisdiction. Actual repository queries are compared with packaged
expectations. Jurisdiction ancestry is also compared for all shared packaged
jurisdictions, and absent packaged jurisdictions are reported. A database-only
jurisdiction can be queried, but its packaged ancestry is unresolved and requires
review.

Every packaged record's program, jurisdiction, purpose, stage, and half-open policy
period are printed, including records not applicable on the query date. The start
date is included and the end date is excluded. Federal rules are available through
ancestor inheritance; state or municipal rules do not apply to siblings or parents.
Purpose and stage are compared as stored fields; runtime stage filtering also
includes rules with stage `any`.

All database reads use one **repeatable-read, read-only transaction**, one
recorded-time query instant, a 10-second connection timeout, and a 30-second limit
per SQL statement. A row with a closed or future recorded-time period remains in
the inventory and is distinguished from a missing ID. Recorded-period starts are
not compared with the seed parser's fixed test timestamp: database insertion time
is not a packaged definition or proof of script execution. Arbitrary historical
recorded-time queries are outside this check's scope.

The command requires table SELECT access to `document_verification_rules` and
`jurisdictions`, and read access to the PostgreSQL system catalog `pg_class`.
Within the same read-only transaction, it resolves both names through the current
search path and checks their relation kinds, effective SELECT privileges, and
effective row-level security using PostgreSQL's `row_security_active` function.
Missing or invisible relations, missing table SELECT privileges, and relations
other than base or partitioned tables stop the check. Views and foreign tables
cannot establish unrestricted underlying database coverage through this check.

Active row-level security also stops the check, even if every packaged ID is
visible or a policy currently allows all rows. The check does not evaluate policy
expressions to guess completeness, count hidden rows, or disclose hidden IDs.
PostgreSQL determines effective owner, inherited-role, superuser, and `BYPASSRLS`
behavior; enabled RLS alone is not a failure when the effective role bypasses it.
`FORCE ROW LEVEL SECURITY` applies to ordinary owners but does not override
superuser or `BYPASSRLS` behavior. No new privileged role is required or created
by the command.

The command also sets transaction-local `row_security = off`: PostgreSQL raises
an error instead of silently filtering a later query if RLS becomes applicable
during the check. This does **not** bypass RLS, disable it on a table, or change
any policy or persistent setting. A database error discards the comparison report
and exits 2, rather than printing partial success.

It does not read chapters, parameters, audit events, partner records, household
facts, or uploaded documents from PostgreSQL. Successful coverage concerns the
resolved tables in this transaction, not records in other databases or schemas.
It does not certify legal completeness, historical migration execution, or the
published app's database connection.
It never applies migrations, replaces records, repairs differences, or exposes
connection strings or driver error text. Any correction requires a separately
approved operation.

PostgreSQL's transaction controls, not application comments, enforce read-only
behavior. Primary references:
[SET TRANSACTION](https://www.postgresql.org/docs/17/sql-set-transaction.html)
and [Repeatable Read Isolation](https://www.postgresql.org/docs/17/transaction-iso.html#XACT-REPEATABLE-READ).
Visibility checks follow PostgreSQL's
[row security behavior](https://www.postgresql.org/docs/17/ddl-rowsecurity.html),
[access inquiry functions](https://www.postgresql.org/docs/17/functions-info.html#FUNCTIONS-INFO-ACCESS-TABLE),
and [`pg_class` catalog](https://www.postgresql.org/docs/17/catalog-pg-class.html).
As PostgreSQL documents, read-only transactions prohibit ordinary table writes,
not every possible side effect of arbitrary database functions; this command uses
fixed SELECT queries and transaction-local settings, not supplied SQL.

To exercise the command and its safety checks against isolated PostgreSQL:

```bash
env -u DATABASE_URL -u POLICY_SYSTEM_DATABASE_URL \
  -u POLICY_SYSTEM_ALLOW_SEED_SQL_DEV \
  python -m pytest tests/test_verification_rule_reconciliation.py
```

The tests create and destroy their own PostgreSQL databases over a private Unix
socket. They require `initdb` and `pg_ctl` on PATH. They do not connect to the
application database.

The isolated tests include hidden packaged rows, a hidden additional row while all
55 packaged IDs remain visible, default-deny RLS, an all-rows policy, hidden
jurisdictions, ordinary and forced owners, superuser and `BYPASSRLS` access, a
filtering view, and a role without SELECT. They verify the real command's exit
status and output and preserve policy records and security metadata across checks.
Role and policy creation in these tests is confined to the disposable local server.

Validation of the visibility changes: **106 passed, 26 subtests passed** across the
reconciliation, document-rule coverage, document verification, SNAP recertification,
and isolated PostgreSQL policy-publishing tests. Ruff passed for the changed Python
files, and the reconciliation module passed its targeted mypy check. A concurrent
RLS-enablement test also confirms that later filtering produces no partial report.
These tests did not connect to the configured application database.

## Approved database change

The history below uses GitHub main's migration numbers; in this repository, main's 006
to 008 are in `migrations/010_document_verification_rules.sql` and main's 009 is
`migrations/011_recovered_document_verification_rules.sql`.

On December 3, 2026, the owner approved adding the 13 missing records from
`src/policy_system/migrations/009_recovered_document_verification_rules.sql`
to the external PostgreSQL database configured by `POLICY_SYSTEM_DATABASE_URL`,
while preserving existing records.

This database change **has already been applied**. Merging this document does not
apply a database migration. No application startup or merge hook was added.
The published application's connection was not independently verified.

## Reconciliation

Read-only inspection found 41 verification-rule records corresponding to the
packaged records from migrations 006 to 008. All 13 records from migration 009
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
  tests/test_postgres_document_rules.py
```

Result: **78 passed, 12 subtests passed**. The PostgreSQL tests used their own
isolated local database, not the connected application database. The migration
test applies migrations 010 and 011 twice and checks effective-date boundaries and
PostgreSQL/seed agreement.

This verifies policy availability through HTTP and MCP. It does not establish
genuine staff sign-in, signed-in form behavior, or the published deployment's
database connection.

## Regression protection and revised conflict policy

The isolated PostgreSQL regression now reproduces the 41-record starting state
from migrations 006 to 008, including the six additional `source_scope` warnings.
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
