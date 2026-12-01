---
name: Portable runtime
description: The user's portability requirement for this public-service application.
---

Do not introduce Replit-specific runtime dependencies; keep this application runnable outside Replit.

**Why:** The user explicitly said, “we want no Replit dependencies.”

**How to apply:** Avoid Replit-managed auth, connectors, storage, and runtime-only packages in application code. Use externally configurable, portable interfaces, and verify the app does not depend on Replit services to run.
