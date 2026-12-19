---
name: JAWN Google sign-in
description: Every JAWN product uses the same Google sign-in experience with separate sessions per product and no stored staff passwords.
---

Every JAWN product signs staff in with Google using the same pattern, so the experience matches across products. Each product keeps its own session. Do not build shared single sign-on across products and do not add password sign-in.

**Why:** The owner wants the same sign-in experience everywhere, as compliant as possible and as easy as possible. The owner said not to sign in once across all products.

**How to apply:** Follow `docs/jawn-google-sign-in-pattern.md`. Set the 8-character minimum password length and required 2-Step Verification in the Google Workspace Admin console, not in application code.
