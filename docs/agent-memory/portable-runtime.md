---
name: Portable runtime
description: The user's portability requirement for this public-service application.
---

Do not introduce host-specific runtime dependencies; this application runs on any host (Railway today). Replit is retired.

**Why:** The user explicitly said, "we want no Replit dependencies."

**How to apply:** Avoid host-managed auth, connectors, storage, and runtime-only packages in application code. Use externally configurable, portable interfaces, and verify the app does not depend on any one host's services to run.
