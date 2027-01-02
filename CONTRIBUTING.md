# Contributing

Thank you for your interest in contributing to the Tax and Benefits Policy Navigator.

## Development Environment

- **Python:** 3.12 (see `.python-version`)
- **Package manager:** `uv` (`uv sync --locked --extra dev`)
- **Node.js:** 26 (for inline JS syntax checks)
- **System tools:** `postgresql` and `tesseract-ocr` for full test and PostgreSQL 19 RLS integration suites

Run static analysis, typechecking, and tests locally before opening a pull request:

```bash
uv sync --locked --extra dev
ruff check src/ tests/
mypy src/policy_system
pytest -q
policy-system --seed-sql-dev info
policy-system --seed-sql-dev check-windows --as-of 2026-12-09 --fail-on-expired
```

## Policy Citations and Privacy

- Ground all statutory parameters, income limits, deductions, and eligibility rules in primary federal or state legal citations (U.S. Code, CFR, state statutes, or official agency guidance).
- Never commit or include real household or taxpayer personally identifiable information (PII) or live case records in code, fixtures, tests, issues, or pull requests.

## Pull Request Process

1. Create a branch off `main`.
2. Ensure Ruff, Mypy, and pytest checks pass.
3. Open a pull request against `main` for maintainer review.
