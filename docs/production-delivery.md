# Production delivery routes

The Tax and Benefits Policy Navigator is served by Vercel at
`https://tax-benefits-policy-system.vercel.app`. Render no longer serves it.

Checked 2026-12-12: the page checks after PR 31 merged (commit `af14bf5`), the
`/api/build` check after PR 33 merged (commit `03a0098`). This records public behavior,
not private hosting configuration; public routes can change.

## Hosting

| Item | Value |
| --- | --- |
| Host | Vercel, team "Vercel JAWN", project `tax-benefits-policy-system` |
| Address | `https://tax-benefits-policy-system.vercel.app` |
| Repository and branch | `Nash0984/tax-benefits-policy-system`, `main`; each merge to `main` deploys |
| Runtime | Python 3.12 (`.python-version`), entry point `app.py`, settings in `vercel.json` |
| Data | Built-in rule data until a database is connected; Neon is the planned database |

Render is retired for this application. Its service was suspended on 2026-12-12 and
is kept, not deleted. Do not point links or docs back at the old `onrender.com`
address.

Railway is not a public host. `railway.json` and the `Dockerfile` remain, and a
Railway service still builds this repository from them; neither website links to
it.

## Public entry points

| Entry point | Path to the Navigator |
| --- | --- |
| `https://grahamoneill.com/tools` | Links to the Vercel address; the website repository owns the link. |
| `https://appliedpolicysystems.com/tools` | Links to the Vercel address; that site's repository owns the link. |

Both sites serve their own HTML and are not proxies to the Navigator. Application
paths such as `/api/v1/capabilities` return each site's own 404 page there.

## Checks on 2026-12-12

- `/` loads with the title "Tax and benefit rules with sources".
- `/developer` loads with the heading "Connect to the policy service".
- `/api/v1/jurisdictions` returns 61 jurisdictions.
- `/api/v1/manual/chapters` returns chapter records.

## Revision verification

`GET /api/build` is public and read only. It returns the commit from Vercel's
`VERCEL_GIT_COMMIT_SHA` system variable, or else Railway's `RAILWAY_GIT_COMMIT_SHA`,
with an `available` status, or a null commit with an `unavailable` status if the
host supplies neither. It does not infer a revision. Vercel passes its variable to
the running app only while "Enable access to System Environment Variables" is
checked under Project Settings > Environment Variables; a change takes effect on
the next deployment. On 2026-12-12 it was checked, and `/api/build` returned
commit `03a0098bdade13955b985ecf74c28dca9d1da09c`. See
[Vercel's system environment variables](https://vercel.com/docs/environment-variables/system-environment-variables).
