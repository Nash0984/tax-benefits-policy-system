---
name: External AI consent
description: Owner-approved consent boundary for document extraction.
---

Require separate, explicit document-owner consent before raw document bytes are sent to an outside AI provider. Selecting an extraction mode or signing IRC sec. 7216 consent is not consent for model processing.

**Why:** The user chose explicit consent because documents can include tax, income, identity, or other personal information.

**How to apply:** Gate every external-model document path before provider transmission; show the disclosure to the person whose document is being processed and retain a minimal consent receipt. Keep local pre-classified processing independent.
