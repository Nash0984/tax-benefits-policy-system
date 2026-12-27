---
name: Production-only service resources
description: The user's instruction to create only production-facing resources for this application.
---

Create production resources only for this application. Do not configure a temporary preview URL for sign-in or present it as the production site. Avoid leaving confusing environment-specific resources.

Use a dedicated Railway project named `tax-benefits-policy-system` for this app; do not replace or deploy over a rules service. Production uses the in-project Railway PostgreSQL 18 service (`Postgres` on persistent volume `postgres-volume`).

**Why:** The user said to create a new project rather than replace the rules service, and earlier said, "We should only be creating production things and having previous things is confusing."

**How to apply:** Verify the Railway project, repository, service and production URL (`https://navigator.appliedpolicysystems.com`) before changing them. Keep the rules service untouched. Use the existing Railway PostgreSQL database; never retrieve or display its connection secret. Do not create preview-only external resources, and do not delete existing resources without confirming their ownership and impact.
