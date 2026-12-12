---
name: Production-only service resources
description: The user's instruction to create only production-facing resources for this application.
---

Create production resources only for this application. Do not configure a temporary preview URL for sign-in or present it as the production site. Avoid leaving confusing environment-specific resources.

**Why:** The user said, "We should only be creating production things and having previous things is confusing."

**How to apply:** Verify the actual production deployment and its exact URL before changing production authentication or integrations. Do not create preview-only external resources, and do not delete existing resources without confirming their ownership and impact.
