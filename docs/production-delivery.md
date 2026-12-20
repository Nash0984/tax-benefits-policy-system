# Production delivery routes

The Tax and Benefits Policy Navigator is served by Railway using `Dockerfile` and `railway.json`,
backed by Neon PostgreSQL (`tax-benefits-policy-system` in `aws-us-east-1`).

## Hosting

| Item | Value |
| --- | --- |
| Host | Railway (`tax-benefits-policy-system-production-7d3854b0.up.railway.app`) |
| Repository and branch | `Nash0984/tax-benefits-policy-system`, `main`; each push to `main` builds and deploys via `Dockerfile` |
| Runtime | Python 3.12 (`Dockerfile`), command `policy-system serve --host 0.0.0.0` (`railway.json`) |
| Database setup | `policy-system db-sync` runs before each deploy as Railway's pre-deploy command (`railway.json`); a failed sync stops the deploy and the running release stays up |
| Data | Neon PostgreSQL (`DATABASE_URL` / `POLICY_SYSTEM_DATABASE_URL`); all policy, partner, staff workspace, and multi-turn chat workflows persist across restarts |

Render and Vercel are retired for this application. Do not point links or docs back at retired
`onrender.com` or `vercel.app` addresses.

## Revision verification

`GET /api/build` is public and read only. It returns the deployed commit from
`RAILWAY_GIT_COMMIT_SHA` (or `VERCEL_GIT_COMMIT_SHA` if present) with an `available` status, or a
null commit with an `unavailable` status if the host supplies neither. It does not infer a revision.
