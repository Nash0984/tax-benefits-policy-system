---
name: Production-only service resources
description: The user's instruction to create only production-facing resources for this application.
---

Create production resources only for this application. Do not configure a temporary preview URL for sign-in or present it as the production site. Avoid leaving confusing environment-specific resources.

Railway project inventory must be matched by repository, service, and production domain before changes. The current intended app is `benefit-and-tax-rules` / `rules-jawn-api` from `Nash0984/benefit-and-tax-rules`, at `rules.appliedpolicysystems.com`; do not assume the older `airy-harmony` / `tax-benefits-policy-system` service is the target.

**Why:** The user said, "We should only be creating production things and having previous things is confusing."

**How to apply:** Verify the actual production deployment, repository, service and exact URL before changing production authentication or integrations. Do not create preview-only external resources, and do not delete existing resources without confirming their ownership and impact.
