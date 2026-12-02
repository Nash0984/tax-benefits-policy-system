---
name: Policy source host screening
description: How to interpret source hostnames already present in screened policy materials
---

All source-host hits found in the project's screened policy materials have already been screened and should remain eligible as exact-host allowlist candidates; do not narrow them by agency category or domain type.

**Why:** The owner stated that all hits found are already screened and instructed not to be restrictive.

**How to apply:** Inventory all source URLs in the relevant screened corpus, preserve each hostname exactly, and require reviewed code changes for allowlist additions. Do not turn an exact-host allowlist into suffix or wildcard trust.
