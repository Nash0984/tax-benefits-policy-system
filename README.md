# Tax and Benefits Policy Navigator (`v5.1.0`)

Bi-temporal Rules-as-Code, formal neurosymbolic `QF_LIA` verification, and tax-to-benefits decision engine covering **all 61 US jurisdictions** (`50` states, `DC`, `5` territories, `4` municipal/county jurisdictions, and the federal baseline), **`40` declarative `QF_LIA` Rule IR programs**, **`1,406` bi-temporal policy chapters**, and **`11,296` SHA-256 primary-source quote-attested parameters**.

**Live site:** https://navigator.appliedpolicysystems.com (deployed on Railway via `railway.json`).

## Where this version came from

Version 5.0.0 combines the GitHub 2.0.0 line with the 4.4.0 package from Drive, with 4.4.0
as the base. See [CHANGELOG.md](CHANGELOG.md) for what came from each side and why the
version is 5.0.0.

## Shared rules

The owner's shared rules repository, rules jawn (`Nash0984/rules-jawn`, formerly
`Nash0984/benefit-and-tax-rules`), is the shared source of register figures across apps. The
Navigator pins one verified commit in `rules-jawn/release-lock.json` and `rules-jawn/records/`
(via `policy-system pin-rules-jawn`), verifies every record's SHA-256 against the lock file, and
applies those dated figures alongside the seed and correction migrations. During
`policy-system db-sync`, the Navigator can also follow the latest verified release from
`https://rules.appliedpolicysystems.com` and fall back to the pinned commit when offline or when
`--pinned` is requested; any record that fails quote, unit, or approved-host checks is held whole
and never written to the database. See
[docs/rules-jawn-switch-plan-2026-12-19.md](docs/rules-jawn-switch-plan-2026-12-19.md) for the
migration background.

A check on December 12, 2026 found the federal SNAP allotments, standard deductions,
shelter cap and minimum benefit for FY2026 and FY2027 equal to the FNS cost-of-living
memos. The homeless shelter deduction was $143 and is now corrected by migration 018 (see the changelog).

## Screaming Domain Architecture (`src/policy_system/`)

- `decide_eligibility/rules/` (`household_units.py`, `ir_ast.py`, `ir_programs.py`, `healthcare_ir.py`, `nutrition_ir.py`, `housing_and_work_ir.py`, `tax_and_local_ir.py`, `evaluator.py`, `conformance.py`, `staleness.py`): Statutory household unit construction (`26 U.S.C. sec. 152`, `42 CFR sec. 435.603`, `7 CFR sec. 273.1`), dual-target declarative `QF_LIA` Rule IR compiler across all 40 QF_LIA program schedules (39 + CrossProgram_SSI_TANF_SNAP_DAG) and 61 jurisdictions, Python-vs-Z3 bisimulation proofs, three-valued Open-World (`Unknown`) symbolic pruning, and PercepLog demand-driven target-field planning.
- `decide_eligibility/verification/` (`prover_denial.py`, `prover_cliffs.py`, `oracle.py`, `solver_pool.py`): Minimal `QF_LIA` / `CP-SAT` `UNSAT` denial cores, 61-jurisdiction Rule-IR 1-cent multi-program benefit cliff explorer, 10-year Philadelphia Homestead vs LOOP comparison, and Ed25519 RFC 8785 JCS-signed proof-carrying MCP oracle.
- `decide_eligibility/kernel/` (`client.py`, `pack.py`, `server.mjs`): the pinned rules jawn release run as a local Node process.
- `check_documents/` (`documents.py`, `calibration.py`, `ingestion_worker.py`): Zero-OCR PercepLog document sufficiency (`7 CFR sec. 273.2(f)`, `42 CFR sec. 435.952`), empirical Wilson LCB abstention calibration, and bounded async ingestion queue.
- `screen_a_household/` (`pay_conversion_routes.py`, `official_next_steps.py`, `public_directory_api.py`): pay conversion, the public directory and official next steps.
- `notices/` (`generator.py`, `glossary.py`, `glossary_engine.py`, `translation_guard.py`): Bilingual Grade-6 statutory notices (`7 CFR sec. 273.10(g)`, `42 CFR sec. 431.210`, `Goldberg v. Kelly` 7-element CAPER check), 53-jurisdiction plain-language glossary, SARIF v2.1.0 linter, and numeric/citation translation preservation guards.
- `quality_control/` (`pre_issuance.py`, `fns380_models.py`, `fns380_review_engine.py`, `statutory_diff.py`): Periodic pay conversion, initial SNAP proration, `P.L. 119-21 sec. 10104` internet shelter fee stripping, FNS-380-1 supervisory sampling and review queue, and AAL3 dual-custody statutory diff simulation.
- `persistence/` (`repository.py`, `seed_repository.py`, `blob_storage.py`): Bi-temporal PostgreSQL repository (`psycopg_pool` connection pooling, DB-backed `document_submissions` / `fti_tax_extractions` / `qc_case_reviews` queues), versioned SQL schema and seed migrations, `26 U.S.C. secs. 6103 & 7216` FTI segregation, SHA-256 hash-chained audit ledger, and S3-compatible + GCS document storage. S3 providers must support customer-managed KMS encryption and Object Lock COMPLIANCE retention.
- `security/` (`authentication.py`, `authorization.py`): OIDC JWT verification with HTTP JWKS discovery (`kid`-miss refresh), conditional walkthrough signer (`POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH=1`), AAL1-AAL3 assurance enforcement, Fetch Metadata (`Sec-Fetch-Site` + `Origin`) CSRF protection, and agency-isolated RBAC (`app.agency_id` `ENABLE + FORCE ROW LEVEL SECURITY` across all 18 protected tables).
- `interfaces/` (`http_api.py`, `web_ui.py`, `mcp_protocol.py`, `policy_chat.py`, `cli.py`, `workspace_catalog.py`): FastAPI REST/SSE API (`/healthz`, `/readyz`), server-rendered Jinja2 workspaces (`/screener`, `/staff`, `/partners`, `/sign-in`), 44-tool JSON-RPC 2.0 MCP server, quote-entailed policy Q&A, and `policy-system` CLI (`db-sync`, `check-windows`, `info`).

## Quick Verification

```bash
python3 -m ruff check src tests
python3 -m mypy --strict src
python3 -m pytest
python3 -m policy_system check-windows --seed-sql-dev --as-of 2026-12-09 --fail-on-expired
python3 -m policy_system check-windows --seed-sql-dev --as-of 2027-01-15 --fail-on-expired
```

## Run locally

```bash
uv sync --locked --extra dev
# Node 22 or newer must be on PATH for the rules kernel. Check it:
uv run policy-system check-kernel
source .venv/bin/activate
env -u DATABASE_URL policy-system serve --seed-sql-dev --host 0.0.0.0 --port 8000
```

For PostgreSQL, set `POLICY_SYSTEM_DATABASE_URL` or `DATABASE_URL` and run
`python -m policy_system db-sync` to apply the schema, seeds and migrations. The server also
honors `PORT`. LLM provider credentials are optional. Tests must not touch the application
database; the partner-storage tests need an isolated UTF-8 PostgreSQL started with
`initdb --no-locale --encoding=UTF8` and passed as `POLICY_PARTNER_TEST_SOCKET`.

Staff sign-in uses standard OIDC variables: `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`,
`OIDC_CLIENT_SECRET`, `OIDC_AUDIENCE`, `APP_BASE_URL`, `SESSION_SECRET` and
`PLATFORM_OWNER_ORGANIZATION_ID`. Signed-in browser checks need real OIDC identities and
server-created sessions, never forged claims, real household records or committed fixtures.
Residents use this same issuer through a single-use invitation tied to one agency. The verified
Google email must match the invitation before the server assigns the agency; the app stores neither
the raw email nor the invitation token. Applicants can upload and complete only their own upload
jobs. Uploads receive server-generated unlinked staging identifiers and are not attached to
applications automatically; staff review remains limited by role and agency. Applicant identities
cannot use staff routes.
Browser checks of page layout, keyboard access, forced colors and brand tokens run against a
running app: `python tests/browser_brand_layouts.py APP_ORIGIN` and
`python tests/browser_brand_explanation.py APP_ORIGIN`. Chromium comes from
`PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`, or from `chromium` on the PATH.
