# Tax and Benefits Policy Navigator: Component Architecture & Grounding Ledger

> **Historical note:** This ledger records the earlier `v2.0` module layout and 73-chapter / 478-parameter seed corpus. For current `v5.1.0` domain packages and counts (1,406 chapters, 11,296 parameters, 44 MCP tools), see `README.md` and `docs/architecture.md`.

## 1. Architectural Invariants

1. **Zero Silent Fallbacks:** `main.py` connects to PostgreSQL via `POLICY_SYSTEM_DATABASE_URL` or `DATABASE_URL` and refuses to fall back to in-memory seed data unless `--seed-sql-dev` (or `POLICY_SYSTEM_ALLOW_SEED_SQL_DEV=1`) is explicitly passed.
2. **Per-Figure Primary-Source Quote Provenance:** Every row in `parameters` stores `citation`, verbatim `source_quote`, `source_url`, `checked_date`, and `quote_sha256` (`CHECK (quote_sha256 = encode(digest(source_quote, 'sha256'), 'hex'))`). Both `SeedSqlMemoryRepository` and `chat.py` verify SHA-256 integrity and literal numeric attestation in `source_quote`.
3. **Program-Specific Effective Periods & Unified Keys:** Fiscal-year benefit schedules (`[2025-10-01, 2026-10-01)` and `[2026-10-01, 2027-10-01)`) and calendar tax-year schedules (`[2025-01-01, 2026-01-01)` and `[2026-01-01, 2027-01-01)`) use identical `param_key` and `dimension` identifiers across years with zero GiST range overlaps.
4. **Corpus-Driven Search & Configurable Claude Model:** `settings.py` configures `default_claude_model = "claude-sonnet-5-5"`. `chat.py` ranks chapters via IDF-weighted stem indexing over stored `policy_chapters` and `parameters.source_quote` text with zero hardcoded topic keyword lists.

## 2. Module Responsibilities

* **`migrations/001_schema.sql` & `002_seed_programs.sql`:** PostgreSQL bi-temporal schema (`jurisdictions`, `policy_chapters`, `parameters`, append-only `audit_events`, with audit logging off by default) and 73-chapter, 478-parameter primary-source seed corpus.
* **`src/policy_system/repository.py` & `seed_repository.py`:** `PolicyRepositoryProtocol`, `psycopg` v3 PostgreSQL adapter, quote-aware SQL seed loader, and `verify_parameter_against_quote`.
* **`src/policy_system/units.py`:** Partitions one household roster into SNAP (`7 CFR sec. 273.1`), IRS Tax (`26 U.S.C. sec.sec. 2(b), 152`), and Medicaid/CHIP MAGI (`42 CFR sec. 435.603`) units while preserving `None != $0`.
* **`src/policy_system/evaluator.py`:** Stateless integer adjudicator for all 14 programs, including 8+ member SNAP scaling, IRS EIC Table whole-dollar calculation, separate childless vs with-children EITC phase-outs, Texas `TP 08` Parent/Caretaker Medicaid, NYC sliding-scale EITC, `$50,000` VITA Schedule C scope, and Philadelphia LOOP `120%` AMI + property tax compliance.
* **`src/policy_system/decide_eligibility/verification.py`:** Exact `QF_LIA` `unsat_core` denial proofs, 1-cent SNAP wage cliff optimization, Policy Studio parameter consistency gates, and 10-year Philadelphia Homestead vs LOOP comparison.
* **`src/policy_system/qc.py`:** Exact integer periodic pay conversion (`weekly x4.3`, `biweekly x2.15`), `P.L. 119-21 sec. 10104` internet shelter exclusion, and dynamic fiscal-year USDA FNS QC error tolerance checks.
* **`src/policy_system/chat.py`, `mcp_server.py`, `api_and_mcp.py`, `ui/*`:** Multi-page FastAPI web application (`/`, `/chat`, `/navigator`, `/rule-map`, `/screener`, `/studio`), SSE streaming chat, quote-attested entailment gate, and MCP server.