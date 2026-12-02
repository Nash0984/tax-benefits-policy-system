---
name: Actual browser zoom checks
description: How to verify real browser zoom in this workspace when automated zoom controls do not affect rendered pages.
---

Use a persistent headed Chromium profile and set the Page zoom through Chrome Settings. Verify that `devicePixelRatio` and the CSS viewport width change as expected before testing pages.

**Why:** In this workspace, automated zoom APIs and keyboard shortcuts reported or appeared to run without changing the page layout or screenshot, which could produce a false 200% result.

**How to apply:** For an actual 200% check, set Chrome's Page zoom to 200%, confirm a 2× device-pixel ratio and roughly half-width CSS viewport, then exercise the routes at that setting.
