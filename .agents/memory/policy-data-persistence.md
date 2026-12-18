---
name: Policy-data persistence
description: Owner decisions about Neon storage scope and audit logging.
---

Use the Neon project `tax-benefits-policy-system` in `aws-us-east-1` for policy, program, and staff case-workspace data. Do not store case or workflow state in process memory; persist workflows in PostgreSQL without adding a separate cache/session service so all workflows survive server restarts and scaling. Audit logging remains disabled by default, while keeping its existing code and schema.

**Why:** The owner explicitly stated there is no rule against storing household/case records in the database, rejected in-process case storage, and requires all staff workflows and services to survive restarts without adding a new service.

**How to apply:** Back staff case workspaces and similar multi-step workflows with PostgreSQL tables (`staff_workspace_sessions` and related tables) rather than process memory or extra session cookies. Keep audit logging off unless the owner explicitly reauthorizes it. Use a least-privileged, password-manager-generated app credential stored as `POLICY_SYSTEM_DATABASE_URL` on Replit; standard `DATABASE_URL` remains supported elsewhere. Never put the connection string in source or chat.

The owner approved limited persistent partner-portal records: organization approval, account membership, certification facts, submission status, and reviewer decisions. Treat case references and certification facts as sensitive. Keep them separate from the policy corpus within the existing database and enforce organization and role access on the server; policy editing does not confer case access. Do not retain raw documents by default. Evidence acceptance does not determine benefit eligibility. QC exports remain deferred.

**Why:** The owner approved this limited-retention design so partners can return to submissions and reviewers can receive and review them independently of the submitting session.

**How to apply:** Establish applicable retention and deletion periods before enabling persistent submissions. Keep general audit logging off; only the explicitly approved review-history fields belong to this exception. Original-document retention requires a separate decision.

The owner separately approved persisting complete document metadata with ingestion jobs in Neon so another worker can resume processing. Keep document facts, effective date, and consent only while a job is active; delete them when the job reaches a terminal status, while retaining job status and known state history. Route older active jobs that lack the original metadata to human review instead of reconstructing facts.

**Why:** The owner approved this specific exception for cross-worker recovery and chose deletion at job completion to limit retention.

**How to apply:** Keep original document inputs in the operational job record only during active processing. Do not add completed-job metadata retention or use created timestamps as substitutes for missing document facts without a separate owner decision.

Neon migration preparation splits SQL on semicolons without respecting comments or quoted strings. Avoid semicolons inside migration comments and string literals passed to the preparer.

**Why:** The migration preparer rejected valid SQL when it split text inside a comment and a string literal.

**How to apply:** Before preparing a migration through Neon, check for semicolons beyond statement terminators and rewrite those phrases without semicolons.
