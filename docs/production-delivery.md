# Production delivery routes

> Note added 2026-12-11: the hosting provider for the policy application may
> change, and this repository now carries Railway configuration (`railway.json`
> and `Dockerfile`). The findings below are the 2026-12-03 observations and are
> unchanged. Nothing here records a move to Railway or a change in where the
> application is served.

Observed 2026-12-03. This records public behavior, not private hosting
configuration; public routes and asset fingerprints can change.

## Public entry points

| Entry point | What it serves | Path to the policy application |
| --- | --- | --- |
| `https://grahamoneill.com/` | Graham O'Neill's separate portfolio site, delivered as a Vite-built frontend with its own title and hashed assets. | Its rendered `/tools` page links "Living Policy Manual" and "Open the manual" to `https://tax-benefits-policy-system.onrender.com`. |
| `https://appliedpolicysystems.com/` | Applied Policy Systems' separate company site, delivered as a Vite-built frontend with its own title and hashed assets. | Its rendered `/tools` page links "Living Policy Manual" and "Open the manual" to `https://tax-benefits-policy-system.onrender.com`. |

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

## Revision verification

The initial public route check did not identify a Git commit. The matching
asset digests proved only that the checked UI files matched the workspace
files, not that the full deployed source matched.

The application exposes a public, read-only `GET /api/build` response. It reads
Render's `RENDER_GIT_COMMIT` value and returns the exact commit with an
`available` status, or a null commit with an `unavailable` status if Render
does not supply the value. It does not infer a revision. See
[Render's default environment variables](https://render.com/docs/environment-variables).

The owner-provided Render details, GitHub history, and public endpoint
subsequently verified the deployed revision; see below. This verification did
not inspect Render's build command or auto-deploy setting.

No repository-controlled site-link or routing correction was indicated by the
public checks: both sites already link to the intended application, and their
separate root content is working. Do not change DNS, Cloudflare, site content,
or Render settings as part of this investigation.

## Render deployment verification

Verified 2026-12-03 from the Render service page, GitHub, and a read-only
request to the public application:

- Render service: `tax-benefits-policy-system`
- Repository: `Nash0984/tax-benefits-policy-system`
- Configured branch: `main`
- Latest successful live deployment: `8aab7f0347d338ec3ee4cbb5d0bb400b3a3d479c`
- GitHub `main` points to the same full commit.
- `GET /api/build` returned that same commit with status `available`.

The deployed revision therefore matches the current head of the configured
repository branch. This task workspace is still at
`7a218d395ec34a593acff1539da895d4c87f9485`; GitHub reports `main` is two
commits ahead with no divergence. The workspace checkout is consequently not
the same revision as the deployment, even though the deployment matches the
configured GitHub branch. This verified result supersedes the earlier
owner-access limitation recorded above.
