---
name: Neuro-symbolic document review
description: The owner's required relationship between document intelligence and policy evaluation.
---

Document intelligence is not a separate eligibility decision-maker. Scanning/OCR and extraction propose facts; the existing deterministic, citation-backed rules engine evaluates only facts a worker confirms. Keep extraction uncertainty visible and require staff review before using extracted facts in a policy calculation.

**Why:** The owner clarified that this product already has a neuro-symbolic rules engine and that scanning, extraction, rule-engine evaluation, and staff review are all in scope.

**How to apply:** Keep OCR local and transient, never send household documents to an external model, and connect confirmed extracted facts to the existing evaluator without changing policy formulas.

Document scanning must be available to public users for self-service as well as professionals beyond caseworkers. Keep public per-person sessions separate from professional workspaces limited to one organization; do not let one household or role see another household's documents.

**Why:** The user explicitly approved public self-service scanning and clarified that not all professionals are caseworkers. The named Code for America/Anthropic and Nava analogs are operator-focused, so public access is an intentional extension rather than a claim copied from those products.

**How to apply:** Preserve local, transient processing and confirmation before evaluation. Keep policy-source document work distinct from household evidence, and do not expose document uploads through an interface that cannot bind them to an authorized caller or private session.
