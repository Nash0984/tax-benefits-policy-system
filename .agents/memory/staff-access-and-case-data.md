---
name: Staff access and case data
description: The owner's approved staff identity and role model, plus the unresolved case-data lifecycle.
---

Use the owner's own external Clerk tenant for staff identity; never use Replit-managed authentication. The owner approved caseworker, independent reviewer, and supervisor roles, with policy editing kept separate. Enforce permissions on the server.

Session-only in-memory processing is approved. Do not persist real household documents, OCR text, extracted facts, or review results to databases, files, browser storage, or logs, except for the explicitly approved limited partner-portal records described in [Policy-data persistence](policy-data-persistence.md). That exception does not authorize raw-document retention or persistent general household workspaces.

**Why:** The owner selected external Clerk, accepted the proposed roles, and authorized only active-session processing. Retention, export, and deletion can be decided if persistent records are ever needed.

**How to apply:** Fail closed when the external identity provider is not configured. Keep case data transient in memory for the active session and provide explicit session clearing. Do not add a persistent household-record store without a separate decision.
