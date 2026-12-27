# Production delivery routes

The Tax and Benefits Policy Navigator is served by Railway using `railway.json` (Railpack V3 build; `Dockerfile` also supported for portable container hosting), backed by the in-project Railway PostgreSQL 18 service (`Postgres` on persistent volume `postgres-volume` in `us-east4-eqdc4a`).

## Hosting

| Item | Value |
| --- | --- |
| Host | Railway (`tax-benefits-policy-system` project, `production` environment, `us-east4-eqdc4a`) |
| Production domain | `https://navigator.appliedpolicysystems.com` |
| Railway service domain | `https://tax-benefits-policy-system-production-7d3854b0.up.railway.app` |
| Repository and branch | `Nash0984/tax-benefits-policy-system`, `main`; each push to `main` builds and deploys automatically |
| Runtime | Python 3.12, command `policy-system serve --host 0.0.0.0` (`railway.json`) |
| Database setup | `policy-system db-sync` runs before each deploy as Railway's pre-deploy command (`preDeployTimeoutSeconds: 900`); a failed sync stops the deploy and the running release stays up |
| Data | In-project Railway PostgreSQL 18 (`Postgres` on `postgres-volume`, `DATABASE_URL` / `POLICY_SYSTEM_DATABASE_URL`); all policy, partner, staff workspace, and multi-turn chat workflows persist across restarts |

Render, Vercel, Replit, and Neon are retired for this application. Do not point links or docs back at retired `onrender.com`, `vercel.app`, or Replit addresses.

## Revision verification

`GET /api/build` is public and read only. It returns the deployed commit from `RAILWAY_GIT_COMMIT_SHA` (or `VERCEL_GIT_COMMIT_SHA` if present) with an `available` status, or a null commit with an `unavailable` status if the host supplies neither. It does not infer a revision.
