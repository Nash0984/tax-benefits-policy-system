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

Google does not send `agency_id` or `role_code`. The product maps them on the server. A binding applies only when the email is verified and the token's hosted domain (`hd`) matches the bound organization.

Google Workspace staff bindings cover organization accounts; they do not assign resident agencies.
Residents use a single-use, agency-bound invitation. The callback requires Google's verified email
to match the invitation before it assigns the agency and creates a resident-only session. The raw
email and invitation token are not stored; the invitation is not emailed automatically. Residents
can upload and complete only their own upload jobs and cannot use staff routes. Uploads receive
server-generated unlinked staging identifiers; the application does not attach them to a case based
only on client-provided IDs. The staff review queue is role-restricted and shows records only for
the staff member's agency.

The database stores an HMAC of the invited email and a SHA-256 digest of the link token while an
invitation is active. Successful redemption deletes that invitation row; revocation clears both
digests, and expired rows are purged when staff open or create invitations.

## Roles and assurance levels

- Approved roles: owner, caseworker, reviewer, supervisor, partner. Each maps to one policy role such as `eligibility_worker` or `qc_reviewer`.
- Most staff roles need AAL2, meaning two factors. `program_admin` needs AAL3, a hardware key.
- Owner needs AAL2 and must sign in from the owner organization. An Owner from another organization becomes a supervisor.
- Session limits: AAL1 24 hours. AAL2 staff 12 hours, AAL2 admin 4 hours, with a 60 minute idle limit. AAL3 8 hours, with a 15 minute idle limit.

## Assurance from Google

Google's Security Bundle can provide signed `amr` and `auth_time` ID-token claims. Google requires
the OAuth app to be published and verified before enabling these signals. Enable **Session age
claims** and **Authentication strength claims** in Google Auth Platform settings, and request both
as essential ID-token claims.

The application grants staff AAL2 only when the verified token contains Google's signed `mfa`
authentication-method claim and `auth_time`. A Workspace domain setting is not a substitute for
proof of the individual sign-in. Google may omit these claims; in that case, staff sign-in fails
closed. Invited residents may sign in at AAL1 because their session grants access only to their own
unlinked upload.

Google documents `amr` and `auth_time` in its [Security Bundle guide](https://developers.google.com/identity/siwg/security-bundle).
The guide states that the claims may be absent even when requested, so a successful metadata
request or unit test does not prove staff MFA works. Google also requires an app published and
verified before the Security Bundle signals can be enabled.

## Passwords

Passwords belong to Google, so the minimum length is a Workspace setting, not a product setting. In the Workspace Admin console:

- Set the minimum password length to 8, the owner's choice for every JAWN product.
- Require 2-Step Verification for every staff account.

NIST SP 800-63B-4 sets 15 characters for password-only sign-in and 8 with a second factor. Requiring 2-Step Verification is what makes 8 acceptable.

## Reference code in this repository

- `src/policy_system/sign_in_and_access/oidc_sign_in.py`: login, callback, logout, session cookie, log redaction.
- `src/policy_system/sign_in_and_access/authentication.py`: token checks and session limits.
- `src/policy_system/sign_in_and_access/claim_bindings.py`: server-side role binding and assurance levels.
- `src/policy_system/work_a_case/staff_principal.py`: staff role mapping and Owner rules.
- `src/policy_system/work_a_case/staff_access.py`: request dependencies and the origin check.

## Open items

- Live Google sign-in in production is not yet configured or verified (see `docs/agent-memory/staff-access-and-case-data.md`).
- Publish and verify the Google OAuth app, enable both Security Bundle claims, then test a real
  Workspace sign-in. Metadata and unit tests do not replace that check.
