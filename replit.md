# Running the application

This project is a Python 3.11+ FastAPI application. Its runtime dependencies are declared in
`pyproject.toml`; no Replit-specific application package is required.

## Replit preview

The `Start application` workflow runs:

```bash
env -u DATABASE_URL policy-system serve --seed-sql-dev --host 0.0.0.0 --port 5000
```

The workflow explicitly allows SQL-seed development mode and unsets the Replit-managed
`DATABASE_URL`. If `POLICY_SYSTEM_DATABASE_URL` is set as a Secret, the application connects to
that PostgreSQL database instead; otherwise it uses the packaged development seed. The workflow
does not migrate or modify a database.

## Run outside Replit

Install the project using its existing dependency declarations, then start it with the same
development mode:

```bash
python -m pip install -e .
env -u DATABASE_URL policy-system serve --seed-sql-dev --host 0.0.0.0 --port 8000
```

For PostgreSQL-backed use, set `POLICY_SYSTEM_DATABASE_URL` or `DATABASE_URL` and run the packaged
schema and seed migrations as described in `README.md`. LLM provider credentials are optional.
