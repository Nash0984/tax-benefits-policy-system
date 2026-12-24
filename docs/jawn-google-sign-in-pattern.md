# Google sign-in pattern for JAWN products

This page describes how the Tax and Benefits Policy Navigator signs staff in with Google. Other JAWN products copy the pattern so staff see the same sign-in in each one.

## Decisions from the owner

- Every JAWN product signs people in with Google (OpenID Connect, "OIDC").
- Each product keeps its own session. Signing in to one product does not sign you in to another.
- No product stores passwords for staff. Google holds them.
- The goal is as compliant as possible and as easy as possible.

## What staff see

1. A page titled "Staff and partner sign-in" with one button, "Continue to sign in".
2. Google's own sign-in page, including two-step verification.
3. A return to the page they asked for, signed in with a role.

If sign-in fails, the staff member sees one generic message. Details stay in server logs.

## What each product must do

1. Use the Authorization Code flow with PKCE (`S256`), a one-use nonce and the `state` check. Never use the implicit flow.
2. Accept ID tokens signed with RS256 or ES256 only. Require HTTPS for the issuer, the callback and every discovered endpoint.
3. Read role, organization and assurance level only from the verified token or from server-side settings. Never trust a role sent by the browser.
4. Keep the session in one encrypted cookie: `HttpOnly`, `Secure`, `SameSite=Lax`, 8 hours at most. Hold only the subject, role, organization, assurance level, sign-in time and expiry.
5. Check the request origin on every write request made with a session cookie.
6. Send `Cache-Control: no-store` on `/auth/*`, strip the query string from `/auth/*` access logs, and accept only local paths for the return address.
7. Enforce the session limits below on the server.

## Settings per product

Set these in the host's secret store. Never commit them.

| Setting | Meaning |
| --- | --- |
| `OIDC_ISSUER_URL` | `https://accounts.google.com` |
| `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | A Google "web application" client made for this product only |
| `OIDC_AUDIENCE` | Required. Browser sign-in checks the client ID; set the same value unless the product also accepts API tokens |
| `APP_BASE_URL` | The product's HTTPS address, with no path. Register `APP_BASE_URL/auth/callback` in Google |
| `SESSION_SECRET` | At least 32 random characters, different for every product |
| `PLATFORM_OWNER_ORGANIZATION_ID` | The Workspace domain of the owner organization |
| `PLATFORM_OWNER_EMAIL` | The one account that becomes platform owner |
| `OIDC_STAFF_ROLE_BINDINGS` | JSON map of verified email or subject to `agency_id` and `role_code` |
| `OIDC_WORKSPACE_2SV_DOMAINS` | Comma separated Workspace domains whose admins enforce 2-Step Verification. Needed for AAL2, see below |

Google does not send `agency_id` or `role_code`. The product maps them on the server. A binding applies only when the email is verified and the token's hosted domain (`hd`) matches the bound organization.

This Workspace setup covers organization accounts; it does not create public resident accounts.
For resident uploads, the configured issuer must separately verify an account and provide its
`agency_id` with `role_code=applicant`. Applicant identities can upload and complete only their
own upload jobs and cannot use staff routes. Uploads receive server-generated unlinked staging
identifiers; the application does not attach them to a case based only on client-provided IDs.
The staff review queue is role-restricted and shows records only for the staff member's agency.

## Roles and assurance levels

- Approved roles: owner, caseworker, reviewer, supervisor, partner. Each maps to one policy role such as `eligibility_worker` or `qc_reviewer`.
- Most staff roles need AAL2, meaning two factors. `program_admin` needs AAL3, a hardware key.
- Owner needs AAL2 and must sign in from the owner organization. An Owner from another organization becomes a supervisor.
- Session limits: AAL1 24 hours. AAL2 staff 12 hours, AAL2 admin 4 hours, with a 60 minute idle limit. AAL3 8 hours, with a 15 minute idle limit.

## Assurance from Google

Google's published sign-in metadata lists no `amr`, `acr` or `auth_time` claim, and Google ignores the `claims` request parameter. Without more, every Google sign-in rates AAL1 and every staff role is refused.

The owner chose to trust Workspace policy. When a token comes from `https://accounts.google.com` with a verified email and a signed `hd` claim listed in `OIDC_WORKSPACE_2SV_DOMAINS`, the product rates it AAL2 with `amr` of `mfa` and `workspace_policy`. Rules:

- Real `amr` or `acr` evidence in the token always wins over this policy.
- Personal Gmail accounts have no `hd` and stay AAL1.
- The setting is a promise by the owner. Only list a domain after the Admin console enforces 2-Step Verification for every user in it.
- Google does not report when the person last signed in, so session age counts from the ID token's issue time, not the original Google sign-in.
- `program_admin` still needs AAL3, which Google sign-in cannot show.

## Passwords

Passwords belong to Google, so the minimum length is a Workspace setting, not a product setting. In the Workspace Admin console:

- Set the minimum password length to 8, the owner's choice for every JAWN product.
- Require 2-Step Verification for every staff account.

NIST SP 800-63B-4 sets 15 characters for password-only sign-in and 8 with a second factor. Requiring 2-Step Verification is what makes 8 acceptable.

## Reference code in this repository

- `src/policy_system/security/oidc_sign_in.py`: login, callback, logout, session cookie, log redaction.
- `src/policy_system/security/authentication.py`: token checks and session limits.
- `src/policy_system/security/claim_bindings.py`: server-side role binding and assurance levels.
- `src/policy_system/security/staff_principal.py`: staff role mapping and Owner rules.
- `src/policy_system/security/staff_access.py`: request dependencies and the origin check.

## Open items

- Live Google sign-in in production is not yet configured or verified (see `docs/agent-memory/staff-access-and-case-data.md`).
- Test a real Workspace sign-in with `OIDC_WORKSPACE_2SV_DOMAINS` set. Metadata and unit tests do not replace it.
