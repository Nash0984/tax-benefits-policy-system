---
name: Production boundaries
description: Owner decisions about database scope, FTI readiness, object storage, and repository automation.
---

Keep one production PostgreSQL database for now. The owner clarified that the system currently has no actual FTI data; FTI is future product scope. Do not create a separate FTI database or treat test fixtures and planned code as live FTI. Keep FTI persistence and document storage unavailable until the owner builds and configures the required boundary.

**Why:** The owner chose one database for now and clarified that FTI is not currently present in production.

**How to apply:** Do not provision FTI resources or enable FTI data paths ahead of the feature build and an explicit boundary decision.

Use an S3-compatible provider only when it supports customer-managed KMS encryption and S3 Object Lock COMPLIANCE retention. Railway buckets and Cloudflare R2 do not meet the current adapter's controls; AWS S3 is the verified compatible choice.

**Why:** The owner selected S3-compatible storage, and the document controls require key management and immutable retention.

**How to apply:** Do not claim provider compatibility based only on S3 API support, and do not provision billable storage or keys without approval.

GitHub Actions are disabled for this repository and must not be used as the project's build or validation process.

**Why:** The owner said there should be no GitHub Actions.

**How to apply:** Keep Actions disabled at repository level; run project checks in the Replit environment instead.
