---
name: Policy-data persistence
description: Owner decisions about production database scope, FTI boundaries, and audit logging.
---

Use the existing production PostgreSQL database for policy, program, and staff case-workspace data. The owner chose to keep one database for now and clarified that the system currently has no actual FTI data; FTI is future product scope. Do not create a second FTI database or treat tests and planned code as live FTI. Do not store case or workflow state in process memory; persist workflows in PostgreSQL without adding a separate cache/session service so all workflows survive server restarts and scaling. Audit logging remains disabled by default, while keeping its existing code and schema.

**Why:** The owner explicitly stated there is no rule against storing household/case records in the database, rejected in-process case storage, and requires all staff workflows and services to survive restarts without adding a new service.

**How to apply:** Back staff case workspaces and similar multi-step workflows with PostgreSQL tables (`staff_workspace_sessions` and related tables) rather than process memory or extra session cookies. Keep audit logging off unless the owner explicitly reauthorizes it. The application uses `DATABASE_URL`; do not add production database credentials to source or chat. FTI persistence and document storage require an explicitly configured FTI boundary before they can be enabled.

The owner approved limited persistent partner-portal records: organization approval, account membership, certification facts, submission status, and reviewer decisions. Treat case references and certification facts as sensitive. Keep them separate from the policy corpus within the existing database and enforce organization and role access on the server; policy editing does not confer case access. Do not retain raw documents by default. Evidence acceptance does not determine benefit eligibility. QC exports remain deferred.

**Why:** The owner approved this limited-retention design so partners can return to submissions and reviewers can receive and review them independently of the submitting session.

**How to apply:** Establish applicable retention and deletion periods before enabling persistent submissions. Keep general audit logging off; only the explicitly approved review-history fields belong to this exception. Original-document retention requires a separate decision.

The owner separately approved persisting complete document metadata with ingestion jobs in the production PostgreSQL database so another worker can resume processing. Keep document facts, effective date, and consent only while a job is active; delete them when the job reaches a terminal status, while retaining job status and known state history. Route older active jobs that lack the original metadata to human review instead of reconstructing facts.

**Why:** The owner approved this specific exception for cross-worker recovery and chose deletion at job completion to limit retention.

**How to apply:** Keep original document inputs in the operational job record only during active processing. Do not add completed-job metadata retention or use created timestamps as substitutes for missing document facts without a separate owner decision.

Use an S3-compatible provider only when it supports customer-managed KMS encryption and S3 Object Lock COMPLIANCE retention. Railway buckets and Cloudflare R2 do not meet the current adapter's controls; AWS S3 is the verified compatible choice.

**Why:** The owner selected S3-compatible storage, and the document controls require key management and immutable retention.

**How to apply:** Do not claim provider compatibility based only on S3 API support, and do not provision billable storage or keys without approval.

Production runs on an in-project Railway PostgreSQL 18 service (`Postgres` on `postgres-volume`), replacing the retired Neon setup. When preparing migrations for any SQL runner that splits on semicolons without respecting comments or quoted strings, avoid extra semicolons inside comments or string literals where possible.
