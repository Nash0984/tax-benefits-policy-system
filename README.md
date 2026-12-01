# Living Policy Manual, Grounded Policy Navigator, and Multi-Program Rules Engine

A standalone bi-temporal **Living Policy Manual**, **Quote-Verified Policy Chat**, **Interactive Rule Map**, and deterministic **Rules-as-Code** platform spanning **11 hierarchical jurisdictions** (`us`, `pa`, `phl`, `ny`, `nyc`, `ca`, `va`, `dc`, `nm`, `tx`, `pr`) and **14 explicit programs** (`SNAP`, `Medicaid`, `CHIP`, `LIHEAP`, `EITC`, `Child Tax Credit`, `Additional Child Tax Credit`, `VITA`, `State Earned Income Tax Credit`, `Pennsylvania Property Tax Rent Rebate Program`, `Philadelphia Homestead Exemption`, `Philadelphia Longtime Owner Occupants Program`, `Philadelphia Wage Tax Refund`, and `Cross Program`).

## Multi-Page Web Application & MCP Server

The FastAPI application (`policy-system serve`) serves task-focused public pages, rule-analysis tools, and an externally authenticated staff workspace. Public pages use self-hosted CSS; the Clerk browser SDK is loaded only on the staff page. REST routes and MCP tools are separate adapters over the same policy service, repository, and deterministic evaluator:

1. **Start page and task routes (`/`, `/tasks`):** Resident and practitioner task links, verified official referral links, program/jurisdiction selection, and coverage information.
2. **Ask a policy question (`/chat`, `/api/v1/chat`, `/api/v1/chat/stream`):** Searches stored chapter text and parameter quotes directly without hardcoded keyword lists. Every emitted dollar figure and percentage is checked against SHA-256 verified primary-source quotes or deterministic case worksheets before display.
3. **Look up a rule (`/navigator`, `/api/v1/manual/*`):** Inspects verbatim eCFR, IRS Revenue Procedure, USDA FNS COLA, and state/municipal authorities across program-specific effective periods (Oct 1 to Sep 30 for SNAP/Medicaid/CHIP/LIHEAP; Jan 1 to Dec 31 for tax and property relief).
4. **Compare years (`/rule-map`, `/api/v1/manual/rule-map`):** Renders worksheet dependency graphs, FY2026 vs FY2027 parameter diffs, and formal `QF_LIA` cliff and `unsat_core` proofs.
5. **Check a household (`/screener`, `/api/v1/evaluate`, `/api/v1/qc/*`):** Partitions one roster into SNAP (`7 CFR § 273.1`), IRS Tax (`26 U.S.C. § 152`), and Medicaid MAGI (`42 CFR § 435.603`) units, evaluates IRS EIC Table whole-dollar credits, checks fiscal-year USDA FNS QC error tolerances (`$58` in FY2026, `$59` in FY2027), and compares 10-year Philadelphia Homestead vs LOOP savings.
6. **Propose a rule change (`/studio`, `/api/v1/studio/chapters`):** Verifies candidate parameter edits with `QF_LIA` consistency constraints before recording non-destructive bi-temporal chapter revisions. Saving is off unless `POLICY_SYSTEM_ALLOW_EDITS=1` is set (see Hosted mode).
7. **Rule analysis (`/analysis`, `/api/v1/cliffs`, `/api/v1/notices/draft`, `/api/v1/qc/prorate-initial`, `/api/v1/proofs/denial`, `/api/v1/audit/verify`):** Uses the existing rules engine for wage sweeps, review-only notice drafts, SNAP first-month proration, formal SNAP denial proofs, and audit hash-chain verification. These new public analysis routes do not write household inputs or results to the audit ledger.
8. **Protected document review (`/staff`, `/api/v1/staff/*`):** External Clerk session tokens are checked server-side for organization ID and caseworker/reviewer/supervisor role. A separate owner role is limited to policy publication and cannot access case records. Local PDF text extraction and Tesseract OCR feed worker-confirmed facts into the existing evaluator. Files and review records remain in process memory and are cleared on session end or 30-minute idle expiry.
9. **Developer onboarding (`/developer`, `/api/v1/integration-catalog`):** Shows the live REST route catalog, OpenAPI docs, registered MCP tools and resource, and setup guidance.

## Repository Layout

```text
tax-benefits-policy-system/
├── pyproject.toml
├── README.md
├── conformance/
│   └── real_world_vectors.yaml          # Hand-worked primary-source statutory conformance vectors
├── src/policy_system/
│   ├── __init__.py
│   ├── py.typed
│   ├── settings.py                      # Runtime settings (default_claude_model = claude-sonnet-5-5)
│   ├── main.py                          # policy-system CLI (serve, mcp, info)
│   ├── repository.py                    # PolicyRepositoryProtocol, psycopg adapter & quote verifier
│   ├── seed_repository.py               # Quote-verified SQL seed repository (--seed-sql-dev & tests)
│   ├── units.py                         # 3-unit household partitioner (SNAP, IRS Tax, Medicaid MAGI)
│   ├── evaluator.py                     # Stateless integer evaluator (all 14 programs)
│   ├── verification.py                  # QF_LIA unsat_core proofs, 1-cent cliffs, Homestead vs LOOP
│   ├── qc.py                            # 7 CFR 273.10(c)(2) pay conversion & fiscal-year FNS QC check
│   ├── chat.py                          # Corpus-indexed search & quote-attested entailment verifier
│   ├── mcp_server.py                    # FastMCP (mcp>=1.2,<2) & JSON-RPC 2.0 MCP server
│   ├── api_and_mcp.py                   # FastAPI routes and shared policy application service
│   ├── mcp_tools.py                      # Separate MCP tools/resources over the shared service
│   ├── conformance.py                   # Float-rejecting YAML vector loader & auditor
│   ├── migrations/                      # Shipped inside the package so a standard install can seed
│   │   ├── 001_schema.sql               # Bi-temporal PostgreSQL schema + SHA-256 quote check + GiST
│   │   ├── 002_seed_programs.sql        # Existing quote-attested policy data
│   │   └── 003_audit_hash_chain.sql     # Additive audit-chain migration; operator-applied only
│   └── ui/                              # Task, analysis, developer and staff pages
├── tests/
│   └── test_conformance.py              # Hand-worked primary-source test suite (pytest & unittest)
└── docs/
    ├── system_stitching_ledger.md
    ├── independent_parity_audit.md
    └── real_world_positioning.md
```

## Quickstart

1. **Install the package and dev dependencies:**
   ```bash
   pip install -e ".[dev]"
   ```

2. **Run tests, linter, and strict type checks:**
   ```bash
   pytest
   ruff check src tests
   mypy --strict src tests
   ```

3. **Launch the multi-page web application locally:**
   * **Explicit SQL-seed development mode:**
     ```bash
     policy-system serve --seed-sql-dev
     ```
   * **PostgreSQL-backed mode (fails closed if neither connection variable is set):**
     ```bash
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/001_schema.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/002_seed_programs.sql
     policy-system serve
     ```
     Set `POLICY_SYSTEM_DATABASE_URL` for a custom provider such as Neon, or use the standard
     `DATABASE_URL` variable on other hosts. In Replit, store the custom connection string as a
     Secret named `POLICY_SYSTEM_DATABASE_URL`; the app has no Replit-specific runtime dependency.
   * **Optional Live LLM Tool-Calling Synthesis for `/api/v1/chat`:**
     Set `ANTHROPIC_API_KEY` (defaults to `claude-sonnet-5-5`, overridable via `POLICY_SYSTEM_CLAUDE_MODEL`), `GEMINI_API_KEY`, or `OPENAI_API_KEY`.

4. **Run the MCP server over `stdio`:**
   ```bash
   policy-system mcp --seed-sql-dev
   ```

## Document review and data handling

- Install Tesseract OCR 5 or later on the host and ensure `tesseract` is on `PATH`; PDF text extraction, OCR, and fact extraction run locally without a document AI provider.
- Set `CLERK_ISSUER`, `CLERK_PUBLISHABLE_KEY`, and `CLERK_AUTHORIZED_PARTIES` in the deployment environment. Clerk session tokens must include the organization ID and an approved role: `caseworker`, `reviewer`, `supervisor`, or `owner`. Only the owner role can publish policy revisions, and it does not grant case-record access. No Replit authentication or runtime service is used.
- Documents and review work remain in process memory only. Staff in the same organization share one active workspace; it is cleared by a supervisor or after 30 minutes without activity or when the process stops.
- Caseworkers can see and change only their own uploads, reviewers see only assigned or unassigned sampled cases, and supervisors can access the organization workspace. This session-only store is single-process; do not run multiple workers or replicas because they do not share memory.
- Use `POST /api/v1/evaluate/ephemeral` for calculations that must not write to the audit ledger. Existing `/api/v1/evaluate` and MCP household evaluation follow `POLICY_SYSTEM_AUDIT_LOGGING`, which is off by default; keep it off for household or chat data unless separately authorized.
- `003_audit_hash_chain.sql` is not applied at startup. Review it with the existing schema and seed, then apply it explicitly in a controlled environment before persistent-store chain verification. No production database was changed for this task.

## Hosted mode

The server reads the PORT and HOST environment variables that hosts such as Render set. Build with `pip install .` and start with `policy-system serve --seed-sql-dev --host 0.0.0.0`.

A hosted copy is read-only by default: `POST /api/v1/studio/chapters` returns 403 and Propose a rule change shows a notice. To let people save rule changes on your own copy, set `POLICY_SYSTEM_ALLOW_EDITS=1` (or `true`), or start with `policy-system serve --allow-edits`. `GET /api/v1/studio/status` reports the setting, and `POST /api/v1/studio/check` runs the check without saving.

Audit logging is off by default. Setting `POLICY_SYSTEM_AUDIT_LOGGING=1` explicitly enables the existing audit records, which include request and response contents; do not enable it for household or chat data without a separate data-handling decision.
