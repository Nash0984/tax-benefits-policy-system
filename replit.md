# Running the application

This project is a Python 3.11+ FastAPI application. Its runtime dependencies are declared in
`pyproject.toml`; no Replit-specific application package is required.

## Replit preview

The `Start application` workflow runs:

```bash
env -u DATABASE_URL policy-system serve --seed-sql-dev --host 0.0.0.0 --port 5000
```

This explicitly selects the repository's SQL-seed development mode, even when the shell already
provides a `DATABASE_URL`. It does not connect to, migrate, or modify a database. The application
features and API remain unchanged.

## Run outside Replit

Install the project using its existing dependency declarations, then start it with the same
development mode:

```bash
python -m pip install -e .
env -u DATABASE_URL policy-system serve --seed-sql-dev --host 0.0.0.0 --port 8000
```

For PostgreSQL-backed use, set `DATABASE_URL` and run the packaged schema and seed migrations as
described in `README.md`. LLM provider credentials are optional.
