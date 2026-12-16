# Running the application

This project is a Python 3.11+ FastAPI application. Its runtime dependencies are declared in
`pyproject.toml`; no Replit-specific application package is required.

## Replit preview

The `Start application` workflow runs:

```bash
env -u DATABASE_URL DATABASE_URL="$POLICY_SYSTEM_DATABASE_URL" python -m policy_system serve --host 0.0.0.0 --port 5000
```

The workflow unsets the Replit-managed `DATABASE_URL` and passes the external
`POLICY_SYSTEM_DATABASE_URL` Secret to the application's PostgreSQL repository. The workflow does
not migrate or modify the database on startup; run `python -m policy_system db-sync` explicitly
when applying schema or seed updates. For local development without PostgreSQL, pass
`--seed-sql-dev` to `python -m policy_system serve`.

## Run outside Replit

Install the project with the exact versions in `uv.lock`, then start it with the same
development mode:

```bash
uv sync --locked
source .venv/bin/activate
env -u DATABASE_URL policy-system serve --seed-sql-dev --host 0.0.0.0 --port 8000
```

For PostgreSQL-backed use, set `POLICY_SYSTEM_DATABASE_URL` or `DATABASE_URL` and run the packaged
schema and seed migrations as described in `README.md`. LLM provider credentials are optional.

## Development verification

Install the development extras from the lock file with `uv sync --locked --extra dev`.
Tests must not use the application's database. To include the partner-storage checks, start
an isolated UTF-8 PostgreSQL instance on a private Unix socket:

```bash
(
  set -eu
  PGDIR=$(mktemp -d /tmp/policy-partner-pg.XXXXXX)
  initdb -D "$PGDIR/data" -A trust --no-locale --encoding=UTF8 > "$PGDIR/init.log"
  pg_ctl -D "$PGDIR/data" -o "-k $PGDIR -p 55439 -h ''" -l "$PGDIR/server.log" -w start
  trap 'pg_ctl -D "$PGDIR/data" -m fast -w stop >/dev/null; rm -rf "$PGDIR"' EXIT
  env -u DATABASE_URL -u POLICY_SYSTEM_DATABASE_URL -u POLICY_SYSTEM_ALLOW_SEED_SQL_DEV \
    POLICY_PARTNER_TEST_SOCKET="$PGDIR" python -m pytest
)
```

The explicit encoding matters: `--no-locale` alone can select SQL_ASCII and reject multilingual
policy seeds. These server tools are development requirements, not application runtime dependencies.

The public browser checks use the real application and Chromium:

```bash
PLAYWRIGHT_NODEJS_PATH="$(command -v node)" python tests/browser_tool_access.py APP_ORIGIN
PLAYWRIGHT_NODEJS_PATH="$(command -v node)" python tests/browser_public_access.py APP_ORIGIN
```

Replace `APP_ORIGIN` with the running application's HTTPS origin. On this Nix environment, use
the existing Node executable through Playwright's supported `PLAYWRIGHT_NODEJS_PATH` setting;
the bundled Node executable can fail to load `libatomic.so.1`.

Signed-in browser checks require genuine OIDC-provider identities and server-created sessions.
Never use forged claims, real household records, or committed authentication fixtures.
Private browser-state files used by the signed-in runners must be mode 0600, outside Git,
and removed with temporary test accounts and organizations after verification.
OIDC staff sign-in uses standard host environment variables (`OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_AUDIENCE`, `APP_BASE_URL`, `SESSION_SECRET`, and `PLATFORM_OWNER_ORGANIZATION_ID`), not a Replit runtime SDK.
