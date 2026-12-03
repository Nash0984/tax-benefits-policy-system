---
name: Verification migration conflict decisions
description: Owner-approved handling of differences between stored and packaged verification rules.
---

For recovered verification rules, skip identical target records, but stop and report
different target records without automatically overwriting them. Preserve approved
database-only warnings on earlier, unrelated records.

**Why:** The owner chose to stop on differences because silently skipping a conflicting
ID protects its data but falsely suggests that the packaged rules were fully installed.
Earlier scope-warning differences were explicitly approved for preservation.

**How to apply:** Keep content agreement separate from installation-time history.
Reconcile a reported difference explicitly rather than automatically replacing the
stored rule or expanding the conflict check to unrelated approved records.
