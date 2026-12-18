---
name: GitHub reference access
description: Recover read-only access to the owner's reference repositories when the connector cannot supply credentials.
---

If the attached GitHub connector returns no usable connections, check whether the existing GitHub CLI authentication works before asking the owner to reconnect or upload repository exports.

**Why:** Connector attachment reported success but supplied no connections, while the already-authenticated CLI successfully read the owner's private reference repositories. Public repository search did not locate those repositories and did not establish their absence.

**How to apply:** Use `gh api user` to confirm the authenticated account, then read repository metadata and contents through `gh api`. Do not extract, print, or copy credentials. Keep reference repositories read-only unless the owner requests changes. Recheck access rather than assuming a prior session's authentication still works.
