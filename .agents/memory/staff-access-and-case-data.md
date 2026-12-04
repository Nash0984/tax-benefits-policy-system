---
name: Staff access and case data
description: The owner's approved staff identity and role model, plus the unresolved case-data lifecycle.
---

The owner withdrew the earlier choice of Clerk and approved Auth0 conditionally as its replacement. Do not use Clerk or Replit-managed authentication as the selected provider. Do not migrate protected access until Auth0 organization-specific roles are verified as available for the account. The approved caseworker, independent reviewer, supervisor, Owner, and Navigator roles remain. Owner is the application administrator and may publish policy revisions; enforce permissions on the server.

SNAP outreach providers, ACA navigators, benefits-access workers, and VITA navigators are models for the single Navigator role, not a request to build a provider directory or four separate account roles. Public service options should tailor guidance. Every service should retain a public option; public access does not include protected household documents, review work, or administrative publishing.

Session-only in-memory processing is approved. Do not persist real household documents, OCR text, extracted facts, or review results to databases, files, browser storage, or logs, except for the explicitly approved limited partner-portal records described in [Policy-data persistence](policy-data-persistence.md). That exception does not authorize raw-document retention or persistent general household workspaces.

**Why:** The owner approved Auth0 only after verifying the account's access to its Early Access organization-role feature. Replit-managed authentication was rejected. The role and data-access decisions remain separate from provider choice.

**How to apply:** First verify organization-role availability in the actual Auth0 account. Until it is confirmed, do not change protected sign-in, role checks, or provider configuration. Afterward, verify actual Auth0 token claims and role assignments before relying on them. Keep case data transient in memory for the active session and provide explicit session clearing. Do not add a persistent household-record store without a separate decision.

Do not carry Clerk-specific token or organization-role assumptions into the replacement provider. A passing test with locally generated claims does not prove real sign-in or authorization.

**Why:** Auth0 has not been configured for this app, so its actual claim format and membership assignments are not yet verified.

**How to apply:** Recheck the selected provider's primary documentation and verify a genuine sign-in before mapping claims to app roles.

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

A role being defined by an identity provider does not prove it is assigned to a user or
available in the relevant organization.

**Why:** The app needs verified user-role assignments, not merely a role name present in
provider configuration.

**How to apply:** Verify actual assigned claims or memberships with the replacement
provider. Preserve existing user access unless the owner approves a migration.

Pre-issuance SNAP QC checks remain available without sign-in. Keep the submitted facts transient and do not extend that public access to protected documents, review work, or administrative publishing.

**Why:** The owner explicitly chose to keep pre-issuance QC public.

**How to apply:** Do not add sign-in to the pre-issuance QC endpoint solely because its audience includes program professionals. Preserve the existing no-storage and no-audit-log boundaries.
