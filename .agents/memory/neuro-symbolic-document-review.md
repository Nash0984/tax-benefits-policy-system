---
name: Neuro-symbolic document review
description: The owner's required relationship between document intelligence and policy evaluation.
---

Document intelligence is not a separate eligibility decision-maker. Scanning/OCR and extraction propose facts; the existing deterministic, citation-backed rules engine evaluates only facts a worker confirms. Keep extraction uncertainty visible and require staff review before using extracted facts in a policy calculation.

**Why:** The owner clarified that this product already has a neuro-symbolic rules engine and that scanning, extraction, rule-engine evaluation, and staff review are all in scope.

**How to apply:** Keep OCR local and transient, never send household documents to an external model, and connect confirmed extracted facts to the existing evaluator without changing policy formulas.
