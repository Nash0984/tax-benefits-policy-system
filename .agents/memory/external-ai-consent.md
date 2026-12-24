---
name: External AI consent
description: Owner-approved consent boundary for document extraction.
---

Require separate, explicit document-owner consent before raw document bytes are sent to an outside AI provider. Selecting an extraction mode or signing IRC sec. 7216 consent is not consent for model processing.

**Why:** The user chose explicit consent because documents can include tax, income, identity, or other personal information.

Authenticated document uploads may be made by residents and staff; anonymous public checks remain a separate journey.

**Why:** The user chose residents and staff as uploaders after sign-in.

Residents and staff use the existing OIDC sign-in, with the applicant identity kept distinct from staff roles.

**Why:** The user chose to reuse the current sign-in provider rather than add a second login system.

Uploads without independently verified case ownership remain unlinked, and review access stays limited by staff role and agency.

**Why:** The application cannot establish case ownership from client-supplied case or person identifiers.

**How to apply:** Require a verified resident or staff identity before accepting or externally processing uploaded documents. Keep resident access limited to the resident's own uploads and do not grant applicant identities staff permissions. Never attach a resident upload to a case using only client-supplied identifiers. Show the disclosure to the person whose document is being processed and retain a minimal consent receipt. Keep public checks that do not upload a file independent.
