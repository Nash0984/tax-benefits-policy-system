---
name: Verification coverage visibility
description: Owner-selected reporting when database access cannot establish complete policy-rule coverage.
---

Stop before comparing records when unrestricted database visibility cannot be
established. Report incomplete coverage with exit code 2; do not classify unseen
IDs as absent or print partial comparisons.

**Why:** The owner chose stopping over explicitly partial comparisons. Hidden
additional records can make every expected ID appear to match while coverage
remains incomplete.

**How to apply:** Keep permission and row-security uncertainty distinct from
verified policy-record differences. Never automatically change grants, policies,
credentials, or policy records to make the check pass.
