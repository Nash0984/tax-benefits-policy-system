---
name: USWDS guidance
description: The app ships the official USWDS 3 package; pages move onto it a few at a time.
---

The user approved the official USWDS code package on 2026-12-11. Version 3.14.0 is vendored under `src/policy_system/ui/static/uswds/` (its README names the source, the files kept and how to update). Use USWDS components and utilities for new and changed UI, and keep `ui/static/project.css` to what USWDS does not cover.

**Why:** The user asked to move the UI onto USWDS 3 instead of keeping custom classes that imitate it.

**How to apply:** Do not claim certification, endorsement or government status. The service stays independent and shows no government banner. Pages that still load `ui/static/styles.css` have not moved yet; when the last one moves, delete that file and `branding.css`. Verify each component against current USWDS guidance.
