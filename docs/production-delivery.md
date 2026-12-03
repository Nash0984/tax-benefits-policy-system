# Production delivery routes

Observed 2026-12-03. This records public behavior, not private hosting
configuration; public routes and asset fingerprints can change.

## Public entry points

| Entry point | What it serves | Path to the policy application |
| --- | --- | --- |
| `https://grahamoneill.com/` | Graham O’Neill’s separate portfolio site, delivered as a Vite-built frontend with its own title and hashed assets. | Its rendered `/tools` page links “Living Policy Manual” and “Open the manual” to `https://tax-benefits-policy-system.onrender.com`. |
| `https://appliedpolicysystems.com/` | Applied Policy Systems’ separate company site, delivered as a Vite-built frontend with its own title and hashed assets. | Its rendered `/tools` page links “Living Policy Manual” and “Open the manual” to `https://tax-benefits-policy-system.onrender.com`. |

Both `/tools` pages were loaded in a browser. Each displayed the app link and a
separate link to the SNAP quality-control platform at
`https://qc.appliedpolicysystems.com`. The two root pages return their own
site-specific HTML and JavaScript; requests to application-only paths such as
`/api/v1/capabilities` and `/openapi.json` return site-specific 404 pages there.
The roots are not proxies to the policy application and should not be replaced
with it.

## Policy application

`https://tax-benefits-policy-system.onrender.com/` identifies as the Living
Policy Manual and returns HTML from Uvicorn. Its `/openapi.json` and
`/api/v1/capabilities` endpoints return the policy API; the latter returned
24 capability records during the check.

The served `/static/service-coverage.js` and `/static/branding.css` have the
same SHA-256 digests as the corresponding files in this workspace:

- `service-coverage.js`: `b573667287832c7bfe3dc3b215b2fcd095685fe31e8dbd1a64a1705220c29864`
- `branding.css`: `b667d85862215cda09ac7b87769ff37ad1c3d7a39c92d04d89b38deb862a3127`

The current Python wheel build includes the HTML pages and static UI files, so
the package build does not omit the browser application.

## Revision and owner-access limit

The public application response does not expose a Git commit or a deploy record
that can identify the exact Render revision. The matching asset digests prove
that these served UI files match the checked source files, but do not identify
the full deployed commit. Render’s service repository, branch, build command,
auto-deploy setting, and deploy history are not accessible from this
workspace.

No repository-controlled site-link or routing correction was indicated by the
public checks: both sites already link to the intended application, and their
separate root content is working. To verify the exact deployed revision, an
owner with Render access must compare that service’s configured repository and
branch with its latest successful deploy record. Do not change DNS, Cloudflare,
site content, or Render settings as part of this investigation.
