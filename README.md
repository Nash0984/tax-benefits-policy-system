# Tax and Benefits Policy Navigator (`v4.4.0`)

Bi-temporal Rules-as-Code, formal neurosymbolic `QF_LIA` verification, and tax-to-benefits decision engine covering **all 61 US jurisdictions** (`50` states, `DC`, `5` territories, `4` municipal/county jurisdictions, and the federal baseline), **`40` declarative `QF_LIA` Rule IR programs**, **`1,404` bi-temporal policy chapters**, and **`7,310` SHA-256 primary-source quote-attested parameters**.

## Screaming Domain Architecture (`src/policy_system/`)

- `rules/` (`household_units.py`, `rule_ir.py`, `healthcare_ir.py`, `nutrition_ir.py`, `housing_and_work_ir.py`, `tax_and_local_ir.py`, `evaluator.py`, `conformance.py`, `staleness.py`): Statutory household unit construction (`26 U.S.C. sec. 152`, `42 CFR sec. 435.603`, `7 CFR sec. 273.1`), dual-target declarative `QF_LIA` Rule IR compiler across all 40 QF_LIA program schedules (39 + CrossProgram_SSI_TANF_SNAP_DAG) and 61 jurisdictions, Python-vs-Z3 bisimulation proofs, three-valued Open-World (`Unknown`) symbolic pruning, and PercepLog demand-driven target-field planning.
- `verification/` (`prover.py`, `oracle.py`, `solver_pool.py`): Minimal `QF_LIA` / `CP-SAT` `UNSAT` denial cores, 61-jurisdiction Rule-IR 1-cent multi-program benefit cliff explorer, 10-year Philadelphia Homestead vs LOOP comparison, and Ed25519 RFC 8785 JCS-signed proof-carrying MCP oracle.
- `intake/` (`documents.py`, `calibration.py`, `ingestion_worker.py`): Zero-OCR PercepLog document sufficiency (`7 CFR sec. 273.2(f)`, `42 CFR sec. 435.952`), empirical Wilson LCB abstention calibration, and bounded async ingestion queue.
- `notices/` (`generator.py`, `glossary.py`, `glossary_engine.py`, `translation_guard.py`): Bilingual Grade-6 statutory notices (`7 CFR sec. 273.10(g)`, `42 CFR sec. 431.210`, `Goldberg v. Kelly` 7-element CAPER check), 53-jurisdiction plain-language glossary, SARIF v2.1.0 linter, and numeric/citation translation preservation guards.
- `quality_control/` (`pre_issuance.py`, `fns380_review.py`, `statutory_diff.py`): Periodic pay conversion, initial SNAP proration, `P.L. 119-21 sec. 10104` internet shelter fee stripping, FNS-380-1 supervisory sampling and review queue, and AAL3 dual-custody statutory diff simulation.
- `persistence/` (`repository.py`, `seed_repository.py`, `blob_storage.py`): Bi-temporal PostgreSQL 19 repository (`psycopg_pool` connection pooling, DB-backed `document_submissions` / `fti_tax_extractions` / `qc_case_reviews` queues), two-file greenfield SQL baseline (`migrations/001_schema.sql` + `migrations/002_seed_programs.sql`), `26 U.S.C. secs. 6103 & 7216` FTI segregation, SHA-256 hash-chained audit ledger, and vendor-neutral `httpx` S3 (AWS/GovCloud/MinIO/R2) + GCS storage.
- `security/` (`authentication.py`, `authorization.py`): OIDC JWT verification with HTTP JWKS discovery (`kid`-miss refresh), conditional walkthrough signer (`POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH=1`), AAL1-AAL3 assurance enforcement, Fetch Metadata (`Sec-Fetch-Site` + `Origin`) CSRF protection, and agency-isolated RBAC (`app.agency_id` `ENABLE + FORCE ROW LEVEL SECURITY` across all 13 protected tables).
- `interfaces/` (`http_api.py`, `web_ui.py`, `mcp_protocol.py`, `policy_chat.py`, `cli.py`, `workspace_catalog.py`): FastAPI REST/SSE API (`/healthz`, `/readyz`), server-rendered Jinja2 workspaces (`/screener`, `/staff`, `/partners`, `/sign-in`), 38-tool JSON-RPC 2.0 MCP server, quote-entailed policy Q&A, and `policy-system` CLI (`db-sync`, `check-windows`, `info`).

## Quick Verification

```bash
python3 -m ruff check src tests
python3 -m mypy --strict src
python3 -m pytest
python3 -m policy_system check-windows --seed-sql-dev --as-of 2026-12-09 --fail-on-expired
python3 -m policy_system check-windows --seed-sql-dev --as-of 2027-01-15 --fail-on-expired
```
