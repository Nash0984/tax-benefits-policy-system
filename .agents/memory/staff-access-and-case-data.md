---
name: Staff access and case data
description: The owner's approved staff identity and role model, plus the unresolved case-data lifecycle.
---

Use the owner's own external Clerk tenant for staff identity; never use Replit-managed authentication. The owner approved caseworker, independent reviewer, supervisor, Owner, and one Navigator role. Owner is the application administrator and may publish policy revisions; publishing is not controlled by a separate operator edit switch. Enforce permissions on the server.

SNAP outreach providers, ACA navigators, benefits-access workers, and VITA navigators are models for the single Navigator role, not a request to build a provider directory or four separate account roles. Public service options should tailor guidance. Every service should retain a public option; public access does not include protected household documents, review work, or administrative publishing.

Session-only in-memory processing is approved. Do not persist real household documents, OCR text, extracted facts, or review results to databases, files, browser storage, or logs, except for the explicitly approved limited partner-portal records described in [Policy-data persistence](policy-data-persistence.md). That exception does not authorize raw-document retention or persistent general household workspaces.

**Why:** The owner selected external Clerk, approved Owner as administrator with publishing access, clarified the Navigator role models, requested public options across services, and authorized only active-session case processing.

**How to apply:** Fail closed when the external identity provider is not configured. Keep case data transient in memory for the active session and provide explicit session clearing. Do not add a persistent household-record store without a separate decision.

Match authentication tests to Clerk's current documented session-token format, not an assumed organization object. A real Google sign-in exposed an organization-claim mismatch that tests had reproduced rather than caught. Clerk's organization-membership API uses role keys such as `org:caseworker`, but the v2 session token's `o.rol` claim contains the role without `org:`; do not normalize API role keys as if they were token claims.

**Why:** The provider assigned the approved role correctly, but the app rejected the real account because the verifier and its tests shared an incorrect claim shape. The membership API and session token use different role-key representations.

**How to apply:** Recheck the provider's primary token documentation when changing authentication. Keep the server allowlist on the bare `o.rol` value. Never treat a passing test with locally issued claims as proof of live sign-in.

Isolated task previews can have a different address from the original development
preview. Live sign-in must use an explicitly authorized address; temporary test
authorization belongs only in development and must be restored afterward.

**Why:** A genuine provider sign-in succeeded, but the application correctly rejected
its origin because the isolated preview address was absent from the development
allowlist. This was not a reason to replace authentication or fabricate session claims.

**How to apply:** Compare the actual preview address with the development allowlist
before live checks. Keep authorization narrow, preserve the original value for
restoration, and delete approved temporary users, organizations, and sign-in tickets
after testing. Do not alter production settings for a task-preview test.

Development preview proxies can expose `SameSite=None` in the browser even when the
application emits `SameSite=Strict`.

**Why:** Real signed-in browser checks observed the proxy's cookie attributes rather
than the application's original response policy.

**How to apply:** Verify the server's cookie policy separately from the proxied
browser, retain Secure and HttpOnly checks, and exercise actual authenticated
requests. Do not weaken the application's cookie policy to fit preview transport.

A role existing in the external Clerk instance does not make it assignable in an
organization. It must also be included in that organization's role set.

**Why:** Community Partner existed in the provider's role catalog but was absent from
the assignable role set, so creating a membership failed despite the role being listed.

**How to apply:** Verify both the instance role and the organization's role set when
testing role assignment. Preserve creator/default roles and existing memberships;
do not replace the role set to add a missing role.

Pre-issuance SNAP QC checks remain available without sign-in. Keep the submitted facts transient and do not extend that public access to protected documents, review work, or administrative publishing.

**Why:** The owner explicitly chose to keep pre-issuance QC public.

**How to apply:** Do not add sign-in to the pre-issuance QC endpoint solely because its audience includes program professionals. Preserve the existing no-storage and no-audit-log boundaries.
