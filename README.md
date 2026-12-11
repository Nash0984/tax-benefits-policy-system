# Tax and Benefits Policy Navigator

The **Tax and Benefits Policy Navigator** is a standalone bi-temporal **policy manual**, **Quote-Verified Policy Chat**, **Interactive Rule Map**, and deterministic **Rules-as-Code** platform spanning **40 hierarchical jurisdictions** (the federal baseline, `pa`, `phl`, `ny`, `nyc`, `ca`, `va`, `dc`, `nm`, `tx`, `me`, `pr`, and 28 more states with USDA-sourced SNAP gross income limits) and **14 explicit programs** (`SNAP`, `Medicaid`, `CHIP`, `LIHEAP`, `EITC`, `Child Tax Credit`, `Additional Child Tax Credit`, `VITA`, `State Earned Income Tax Credit`, `Pennsylvania Property Tax Rent Rebate Program`, `Philadelphia Homestead Exemption`, `Philadelphia Longtime Owner Occupants Program`, `Philadelphia Wage Tax Refund`, and `Cross Program`).

## Multi-Page Web Application & MCP Server

The FastAPI application (`policy-system serve`) serves task-focused public pages, rule-analysis tools, and an externally authenticated staff workspace. Public pages use self-hosted CSS and the vendored official USWDS 3.14.0 package (`ui/static/uswds/`); protected pages use Auth0 Universal Login and server-verified encrypted session cookies, without a provider browser SDK. REST routes and MCP tools are separate adapters over the same policy service, repository, and deterministic evaluator:

1. **Start page and capabilities directory (`/`, `/capabilities`):** Resident and practitioner capability links, verified official referral links, program/jurisdiction selection, and coverage information.
2. **Ask a policy question (`/chat`, `/api/v1/chat`, `/api/v1/chat/stream`):** Searches stored chapter text and parameter quotes directly without hardcoded keyword lists. Every emitted dollar figure and percentage is checked against SHA-256 verified primary-source quotes or deterministic case worksheets before display.
3. **Look up a rule (`/navigator`, `/api/v1/manual/*`):** Inspects verbatim eCFR, IRS Revenue Procedure, USDA FNS COLA, and state/municipal authorities across program-specific effective periods (Oct 1 to Sep 30 for SNAP/Medicaid/CHIP/LIHEAP; Jan 1 to Dec 31 for tax and property relief).
4. **Compare years (`/rule-map`, `/api/v1/manual/rule-map`):** Renders worksheet dependency graphs, FY2026 vs FY2027 parameter diffs, and formal `QF_LIA` cliff and `unsat_core` proofs.
5. **Check a household (`/screener`, `/api/v1/evaluate`, `/api/v1/qc/*`):** Partitions one roster into SNAP (`7 CFR § 273.1`), IRS Tax (`26 U.S.C. § 152`), and Medicaid MAGI (`42 CFR § 435.603`) units, evaluates IRS EIC Table whole-dollar credits, checks fiscal-year USDA FNS QC error tolerances (`$58` in FY2026, `$59` in FY2027), and compares 10-year Philadelphia Homestead vs LOOP savings.
6. **Propose a rule change (`/studio`, `/api/v1/studio/chapters`):** Public drafting and checks; only an Auth0-authenticated Owner in the configured owner organization can publish. Verifies candidate parameter edits with `QF_LIA` consistency constraints before recording non-destructive bi-temporal chapter revisions.
7. **Rule analysis (`/analysis`, `/api/v1/cliffs`, `/api/v1/notices/draft`, `/api/v1/qc/prorate-initial`, `/api/v1/proofs/denial`, `/api/v1/audit/verify`):** Uses the existing rules engine for wage sweeps, review-only notice drafts, SNAP first-month proration, formal SNAP denial proofs, and audit hash-chain verification. These new public analysis routes do not write household inputs or results to the audit ledger.
8. **Protected document review (`/staff`, `/api/v1/staff/*`):** Auth0 access tokens are checked server-side for issuer, audience, expiration, organization and approved role permissions. Owner is the application administrator, including case review and policy publication. Local PDF text extraction and Tesseract OCR feed worker-confirmed facts into the existing evaluator. Files and review records remain in process memory and are cleared by a supervisor or Owner, or on 30-minute idle expiry.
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
│   ├── mcp_server.py                    # Official MCP SDK server, stdio and Streamable HTTP adapters
│   ├── mcp_auth.py                      # Auth0 OAuth token validation for hosted MCP
│   ├── api_and_mcp.py                   # FastAPI routes and shared policy application service
│   ├── mcp_tools.py                      # Separate MCP tools/resources over the shared service
│   ├── conformance.py                   # Float-rejecting YAML vector loader & auditor
│   ├── migrations/                      # Shipped inside the package so a standard install can seed
│   │   ├── 001_schema.sql               # Bi-temporal PostgreSQL schema + SHA-256 quote check + GiST
│   │   ├── 002_seed_programs.sql        # Existing quote-attested policy data
│   │   ├── 003_audit_hash_chain.sql     # Additive audit-chain migration; operator-applied only
│   │   ├── 004_navigator_audit_role.sql # Audit role update
│   │   ├── 004_partner_certifications.sql # Limited-retention partner records
│   │   ├── 005_product_brand_settings.sql # Saved branding options
│   │   └── 006_document_verification_rules.sql # Source-linked verification rules
│   └── ui/                              # Task, analysis, developer and staff pages
│       └── static/uswds/                # Vendored USWDS 3.14.0 CSS, JS, fonts and icons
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
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/005_product_brand_settings.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/006_document_verification_rules.sql
      psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/007_expanded_document_verification_rules.sql
      psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/008_all_program_document_review_rules.sql
      psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/009_recovered_document_verification_rules.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/010_published_axiom_rules.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/011_imported_axiom_records.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/012_axiom_source_collection.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/013_maine_state_eitc_document_review_rules.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/014_app_reference_data.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/015_reference_data_files.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/016_partner_certification_jurisdictions.sql
     psql "$POLICY_SYSTEM_DATABASE_URL" -f src/policy_system/migrations/017_rename_to_tax_and_benefits_policy_system.sql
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

   Hosted MCP uses Streamable HTTP at the exact production URL configured by
   `POLICY_SYSTEM_MCP_RESOURCE_URL` (ending in `/mcp`) and requires `AUTH0_DOMAIN`.
   Auth0 must issue OAuth access tokens for that URL with the `policy:use` scope.
   The endpoint stays disabled until both settings are configured; local `stdio`
   remains available. The server does not provide open client registration.

## Document review and data handling

- Install Tesseract OCR 5 or later on the host and ensure `tesseract` is on `PATH`; PDF text extraction, OCR, and fact extraction run locally without a document AI provider.
- Configure Auth0 using the steps below. Owner includes staff access; publishing additionally requires the organization set by `AUTH0_OWNER_ORGANIZATION_ID`. No Replit authentication or runtime service is used.
- Documents and review work remain in process memory only. Staff in the same organization share one active workspace; it is cleared by a supervisor or after 30 minutes without activity or when the process stops.
- Caseworkers can see and change only their own uploads, reviewers see only assigned or unassigned sampled cases, and supervisors can access the organization workspace. This session-only store is single-process; do not run multiple workers or replicas because they do not share memory.
- Use `POST /api/v1/evaluate/ephemeral` for calculations that must not write to the audit ledger. MCP tools suppress audit writes for their request context, even when the separate application audit setting is enabled.
- `003_audit_hash_chain.sql` is not applied at startup. Review it with the existing schema and seed, then apply it explicitly in a controlled environment before persistent-store chain verification. No production database was changed for this task.

## Policy dates and federal source monitoring

The policy-editor page at `/studio` can inspect all stored parameter windows without
changing rules or sending household data anywhere. Expiry warnings use a configurable
60-day horizon. End dates are exclusive. Historical versions covered by a later active
version are reported separately, not treated as missing current rules. `UNVERIFIED`
means the stored quote/hash/value check failed; passing that check does not establish
legal correctness or current authority.

```bash
policy-system check-windows --seed-sql-dev --as-of 2026-12-01 --warn-days 60
policy-system check-sources --seed-sql-dev
policy-system check-sources --seed-sql-dev --offline
```

Omit `--seed-sql-dev` for the configured PostgreSQL database. These commands are
read-only and do not run migrations, write audit events, or publish updates.
`check-windows` exits 1 for an expired/unverified parameter and 0 otherwise.
`check-sources` exits 1 when review is required, 2 when the live check is incomplete
or not requested, and 0 when every recognized source check completed without a
newer reported change. Exit 0 is not a legal currency certification.

`GET /api/v1/staleness/windows` returns the offline report.
`GET /api/v1/staleness/sources` describes recognized references without network access.
Both accept `as_of_date` and `warn_days`. An explicit Owner-authorized
`POST /api/v1/staleness/sources` performs live checks; the page offers the same action
after sign-in. MCP exposes `audit_parameter_windows` and `check_regulatory_sources`
(live access requires the explicit `live=true` argument).

The monitor queries the eCFR title metadata API and recognized Federal Register
document URLs found in stored parameters and their owning chapters. Owning chapter
references use the linked parameter's stored verification date. It reports unmonitored
parameter IDs, unavailable or incomplete API coverage, and broad title-level review
signals explicitly. It does not yet monitor chapters without parameters, every federal
publication, or state/local websites. No background polling or scan-history storage
was added. A changed CFR title does not automatically disable calculations or prove
the cited section changed; a policy owner must review the actual source.

## Imported policy source comparison

### Full axiom corpus storage and activation

The same Python evaluator used by the website, API, staff tools, chat tools and MCP
also checks locally activated axiom revisions using Z3. There is no second runtime
or calculator. Applying migrations `010` and `011` creates policy storage only;
it does not activate upstream rule strings.

In the Owner workspace at `/studio/imported-sources`, **Load all source
representations** imports the integrity-checked pinned corpus into the existing
database. Counts include alternate exports, historical representations, parameters,
catalog metadata and raw evidence files; they are not a count of distinct executable
rules. Imports are atomic and repeatable. Differing stored source content stops the
whole import without replacing it. No household or case records are imported.

Owners can prepare individual source-backed revisions with explicit effective
dates, typed fact/parameter bindings, an executable expression, transformation
explanation and exact authority quotations. The service retrieves the approved
HTTPS authorities, checks the quotations, parses the assertions with Z3, validates
parameter coverage across the effective interval and checks overlapping/inherited
rules. It repeats validation while serializing publication in a database transaction.
Replacements require the exact reviewed prior revision, preserve its effective
interval and retain recorded-time history. Actor, version and timestamps are set by
the server, not the request. These mutation routes are not exposed as MCP tools.

Corpus inspection and activation use `/api/v1/studio/axiom-corpus`, with protected
`/storage`, `/load`, `/check` and `/activate` endpoints. Loading source records is
not proof of working program coverage. Activated checks distinguish missing facts,
missing parameters, unsupported expressions, inconsistent rules, unmet conditions,
solver limits and operational failures; a satisfied rule subset is never reported
as complete program eligibility or a benefit amount. Program-specific fact
collection and the full source-to-runtime binding work are not complete.

Open `/studio/imported-sources` or follow **Compare imported policy source records**
from the policy editor. The sign-in shell is public; both report endpoints require
the Owner role in `AUTH0_OWNER_ORGANIZATION_ID`. `GET /api/v1/studio/imported-sources`
reads packaged import scope only. An explicit `POST` compares repository records.
Neither endpoint publishes, writes audit events, runs migrations, or edits policy.

The comparison derives its repositories, full commit pins, file paths, record IDs,
and historical periods from packaged `project_reference` metadata. It resolves each
repository's default branch to a fixed commit, then reads the complete referenced
JSON files at both revisions. It compares every source-record field, including
quotations, units, values, expressions, notes, review evidence, and effective dates.
Inclusive source end dates are converted to exclusive bounds for matching imports;
publication and verification dates are not substituted for effective dates.
Other periods remain separate, including expired versions.

Set `POLICY_SOURCE_GITHUB_TOKEN` as a server-side environment Secret using a
GitHub-issued fine-grained token restricted to the relevant repositories with
**Contents: Read-only**. No GitHub CLI, platform connector, or Replit runtime package
is required by the application. Tokens never reach the browser, reports, or logs.
Access failures, incomplete evidence, removed/renamed records, invalid dates, and
quotation-hash mismatches remain explicit gaps—not claims of currency or repeal.

The report shows full pinned records, the imported document-review adaptation, and
later candidates. Recorded approvals are reported as claims, not independently
authenticated Owner decisions. A changed record retaining the old review evidence
is an unapproved candidate. For changed candidates the existing exact-host,
public-HTTPS source retriever consults primary authority links already recorded in
the rule before a further review; excerpt presence does not establish applicability.
No new review is automatically requested. Unknown source fields are compared too;
this is a structural, evidence-preserving comparison, not automated legal interpretation.
Reports are request-local and marked `no-store`; there is no polling or saved scan history.

## Shared product brand options

Open `/admin/brand-options` to maintain the neutral public-service, JAWN-led and
agency co-brand directions and combine them across six shared product areas.
Only an Owner in `AUTH0_OWNER_ORGANIZATION_ID` can load the editor or save settings;
other organization owners do not receive platform-wide branding access.

For an existing PostgreSQL installation, apply only
`src/policy_system/migrations/005_product_brand_settings.sql` before running this
version. It adds one non-personal configuration table without touching policy rules,
partner records or audit history. No startup migration or seed overwrite occurs.
SQL-seed development can display defaults but explicitly cannot save brand settings.
No second application database or runtime dependency is introduced.

Document verification rules live in the same PostgreSQL database as policy chapters and
parameters. Apply `006_document_verification_rules.sql` and then
`007_expanded_document_verification_rules.sql` and
`008_all_program_document_review_rules.sql`, followed by
`009_recovered_document_verification_rules.sql` after schema and seed setup. These migrations
store only versioned policy definitions and source citations; uploaded files, extracted
household facts, and scan assessments remain transient. The expanded rules cover federal
Medicaid and CHIP verification, upcoming Medicaid community-engagement documentation dates,
IRS VITA intake and federal tax-credit preparer checks, state earned-income tax-credit
records, Pennsylvania PTRR evidence, Philadelphia Homestead, LOOP and Wage Tax refund
document workflows, and cross-program tax-refund rules. Every active program/jurisdiction
scope has a source-backed scanner response; this does not mean every state-specific
verification plan or document checklist is encoded. Those limits are stated in the rule.

The recovered rules retain pinned `qc_platform` repository references and its reviewed
policy periods. They add SNAP recertification evidence, federal and state response
periods, California and Virginia medical-expense procedures, and Medicaid/separate-CHIP
renewal protections. The original rule pack's inclusive end dates are converted to
exclusive database bounds. Source review dates remain separate from policy periods;
guidance-date versions are not presented as the first legal effective date.

See [database reconciliation and real-interface verification](docs/verification-rule-database-reconciliation.md)
for the approved application of migration 009, preservation checks, and remaining
database-versus-seed warning differences.

See [brand options, source evidence and accessibility checks](docs/brand-options.md)
for configuration boundaries and verification results.

## Partner certifications and retention

`/partners` is the real organization-scoped workspace where partners certify monthly
activity hours for the SNAP work requirement and Medicaid community engagement.
It uses the same configured PostgreSQL database and external Auth0 tenant as the
policy service, not a new database or Replit account service. Apply
`src/policy_system/migrations/004_partner_certifications.sql` explicitly after
schema/seed setup. No live database is migrated automatically. Seed mode does not
store partner records; protected data requests return a clear storage-configuration error.

The verified Auth0 organization and role permission determine access. A `supervisor` registers
a partner's external organization ID, records a verification basis, approves or
suspends the link, and independently reviews certifications. A `partner` submits
attested activity facts and an internal evidence reference, checks status, and
corrects returned records. Account membership remains in the external identity
provider; this app does not mint API keys or build a parallel invitation system.
Policy `owner` access does not grant partner case-record access.

Each certification names its program. SNAP activities are employment, education,
training, work experience, community service and workfare, counted under
[7 CFR 273.24(a)](https://www.ecfr.gov/current/title-7/section-273.24). Medicaid
activities use the words of [42 CFR 435.552](https://www.ecfr.gov/current/title-42/section-435.552):
work, community service, work program and educational program. A Medicaid
educational program record carries the enrollment status the school set; at least
half-time meets the month without hours, and less than half-time counts hours under
435.552(d). Medicaid records are refused for a partner in a territory, because the
rule covers the 50 States and the District of Columbia (42 CFR 435.550).

Only approved certifications reach the rules. A supervisor asks
`GET /api/v1/partners/cases/{case_reference}/work-requirement?month=YYYY-MM`, or uses
the "Count approved hours for a case" panel, and `MultiProgramEvaluator` adds the
approved hours for that agency's case and month against each program's 80-hour
monthly rule. One record counts toward both programs where the two rules
define the activity the same way: paid, in-kind and unpaid work, community service,
and work programs, which include SNAP E&T (7 CFR 273.24(a)(2)-(3), 273.7(e)(2);
42 CFR 435.552(b)). Medicaid school enrollment counts only for Medicaid, and SNAP
workfare only for SNAP, because a record does not show whether the workfare runs
inside E&T. Partners submit each set of hours once. The answer is "met by approved records", "not shown by approved
records" or "does not apply here". It is not an eligibility decision: exemptions,
exclusions, income-based compliance and other data sources stay with the agency.
No exclusion under 42 CFR 435.554, including medical frailty, is assessed here.

Each relationship requires a confirmed retention period and basis before any
submission can be accepted. The configured period cannot be shorter than 36 months,
the SNAP floor below; the agency confirms any longer Medicaid requirement. The [2026 annual CFR, 7 CFR 272.1(f)](
https://www.govinfo.gov/content/pkg/CFR-2026-title7-vol4/xml/CFR-2026-title7-vol4-sec272-1.xml)
requires state agencies to retain program records at least three years from the
month of origin, with different rules for some records. This is not a universal
retention rule for every partner, record or program. The responsible agency must
confirm applicable state, contract, fiscal, investigation and other longer requirements.
No claim of a current legal determination is made from the annual edition alone.

The workflow keeps certification facts, status and decision history, not raw
documents. Case/evidence references remain sensitive. The deletion date starts
at submission plus the configured months and is extended, never shortened, after
review or correction. Supervisors can hold records; held records are excluded
from deletion.

```bash
policy-system purge-partner-records           # preview due, unheld record count
policy-system purge-partner-records --execute # permanently delete those records
```

Run preview first. Schedule the execute command using the host's existing scheduler
only after approving the retention configuration. Cleanup is operator-run, not
automatic at page load or startup. The command requires the configured database,
does not delete organization approvals or policy data, and never selects held
records. No cleanup was run against a user database for this change. General audit
logging stays off; the limited workflow's decision history is separate.

Partner endpoints are documented in the generated API schema under
`/api/v1/partners/organizations`, `/api/v1/partners/certifications` and
`/api/v1/partners/cases/{case_reference}/work-requirement`, including
organization status, record correction, review and retention holds. Submissions
require a client UUID `request_id`; retries with the same identity and unchanged
facts reuse the existing record. Corrections/reviews require the displayed
`revision` to prevent overwriting someone else's change.

## English, Spanish and bilingual review drafts

`POST /api/v1/notices/draft` accepts `language` set to `en`, `es`, or `bilingual`
(default `en`). `/analysis` offers the same choice. It evaluates once and renders
the same result, worksheet, missing-fact identifiers and citations. Draft prose
uses an explicit translation catalog; source labels/identifiers/citations remain
verbatim and relevant term help is bilingual. Unknown explanations fail explicitly
for Spanish rather than silently using untranslated prose. These are not
agency-approved translations, official notices, denial letters, appeal deadlines
or hearing-right determinations. Missing authority is never converted into denial.

## Hosted mode

The server reads the `PORT` and `HOST` environment variables that the hosting platform sets (`PORT` defaults to 8000, `HOST` to 127.0.0.1). Build with `pip install .` and start with `policy-system serve --host 0.0.0.0` and a database URL set (see Railway below). Add `--seed-sql-dev` only for local development without a database.

### Railway

The repository carries `railway.json` and a `Dockerfile` for Railway. These files are configuration only; this repository does not record a completed move to Railway.

- **Start command:** `policy-system serve --host 0.0.0.0` (set in `railway.json`). Railway supplies `PORT`. The command has no `--seed-sql-dev`, so the app refuses to start unless a database URL is set.
- **Image:** `python:3.11-slim` plus the `tesseract-ocr` package for document OCR. PDF handling uses the `pypdf` and `pypdfium2` wheels, so no other system package is installed.
- **Database:** set `POLICY_SYSTEM_DATABASE_URL` (or `DATABASE_URL`) as a service variable to the Navigator's PostgreSQL database, and apply the migrations in `src/policy_system/migrations/` first (see the migration list above). Without a database URL the app stops with an error naming both variables. The in-memory seed repository has no brand store, so the rename migration `018` would have nothing to update there.
- **Auth0 variables (names only, set values in Railway's variable store):** `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`, `AUTH0_CLIENT_SECRET`, `AUTH0_AUDIENCE`, `AUTH0_OWNER_ORGANIZATION_ID`. Also set `SESSION_SECRET` and `APP_BASE_URL` as described under Auth0 configuration.
- **Replicas:** one. Document review state lives in process memory, so more than one replica splits users across separate stores.
- **Build revision:** `GET /api/build` reports `RENDER_GIT_COMMIT` or, when that is unset, `RAILWAY_GIT_COMMIT_SHA`.

Public drafting and checks remain available without sign-in. Publishing through `POST /api/v1/studio/chapters` requires verified Auth0 access with the `staff:owner` permission and the configured owner organization. The former `POLICY_SYSTEM_ALLOW_EDITS` setting and `--allow-edits` flag no longer grant publishing access. `GET /api/v1/studio/status` describes public access, and `POST /api/v1/studio/check` runs the check without saving. Neither MCP transport exposes a publishing tool.

Audit logging is off by default. Setting `POLICY_SYSTEM_AUDIT_LOGGING=1` explicitly enables the existing audit records, which include request and response contents; do not enable it for household or chat data without a separate data-handling decision.

An Auth0 access token must contain `org_id` and exactly one approved role permission: `staff:owner`, `staff:caseworker`, `staff:reviewer`, `staff:supervisor`, or `staff:partner`. Owner is the application administrator for staff actions; organization and record-level restrictions still apply, and Owner does not grant partner-record access. Global policy publishing requires membership in `AUTH0_OWNER_ORGANIZATION_ID`. No role is inferred from an email address, display label, browser state, or an arbitrary administrator role. Public Navigator service choices tailor assistance steps for SNAP outreach, ACA navigation, benefits access, and VITA without changing eligibility calculations or conferring certification. See `GET /api/v1/navigator/services` for the steps and primary-source references.

### Auth0 configuration and migration

1. Use the existing Auth0 Regular Web Application. Set `AUTH0_DOMAIN` to its tenant hostname and `AUTH0_CLIENT_ID` to its client ID. Store `AUTH0_CLIENT_SECRET` and an existing strong `SESSION_SECRET` (at least 32 characters) in the host's secret store.
2. Set `APP_BASE_URL` to the application's approved HTTPS origin. Add `APP_BASE_URL/auth/callback` to the Auth0 application's Allowed Callback URLs and the origin to Allowed Logout URLs. These are descriptions of values to configure, not literal environment-variable expansion in Auth0's dashboard.
3. Create or select an Auth0 API and set `AUTH0_AUDIENCE` to its exact HTTPS identifier. Enable RBAC and **Add Permissions in the Access Token**. Define the five `staff:*` permissions above. Verify organization-specific role support in the actual Auth0 tenant; assign each approved member exactly one corresponding organization role. Do not substitute globally assigned roles for organization-scoped access.
4. Configure the application's organization login experience so users sign in through their organization. Set `AUTH0_OWNER_ORGANIZATION_ID` to the verified platform-owner organization ID. No automatic owner assignment is performed.
5. Browser entry points are `/auth/login`, `/auth/callback`, and `/auth/logout`; the official Auth0 SDK handles state, PKCE, token exchange and encrypted HttpOnly/Secure cookies. The SDK currently sets a 60-second login-transaction cookie; a slow login must be started again. Browser mutations require a matching Origin or Referer. API clients may send a signed Auth0 access token with the configured API audience; cookies and bearer tokens are not interchangeable.
6. Hosted MCP has its own exact `/mcp` audience and `policy:use` scope. Register its OAuth clients in Auth0; configuring browser login alone does not activate hosted MCP. Local stdio does not require hosted OAuth.
7. Sign in genuinely as each approved role and verify organization isolation before declaring the migration operational. Local JWT-based authorization tests test the code contract only, not tenant configuration or real sign-in. Old provider sessions are not accepted or converted.

The packaged server disables HTTP access logs so OAuth callback authorization
codes are not written into URL logs. If starting Uvicorn directly, use
`--no-access-log` and configure any upstream proxy not to retain callback queries.
Auth0 error responses do not expose SDK exception details.

The application does not store an identity-provider user directory or passwords.
Policy and brand data do not need a schema change for this provider replacement.
Existing partner links and certification actor IDs, if present, must be mapped using
verified old/new provider identities in one controlled database transaction; never
guess mappings or create links based on display names. The connected database had
zero partner-link and certification rows when checked during the migration, so no
partner identity rewrite was performed. No policy records were modified.

Signed-in browser runners accept a private mode-0600 JSON manifest with a `users`
array. Each entry supplies `user_id`, `organization`, `role`, and `storage_state`
(a private mode-0600 Playwright state file captured after a genuine Auth0 login).
Do not commit these files or use household data. The server verifies every
session before the runner proceeds. Remove temporary identities and state files
afterward. The branding runner additionally needs its documented disposable
database and explicitly configured HTTPS test origin.

Existing PostgreSQL databases require explicit application of `004_navigator_audit_role.sql` before enabling audit logging for the Navigator audience. Fresh schemas include this role. The migration does not enable logging or alter existing records; no database migration is run at startup.

For anonymous browser checks, install the project’s development extras and Chromium, start the app, and run `python tests/browser_public_access.py https://your-app-origin`. It exercises the real sign-in pages, public checks, and Navigator service selectors at phone, tablet, and desktop widths without injecting a user or session. On this Nix workspace, run with `PLAYWRIGHT_NODEJS_PATH="$(command -v node)"` if Playwright's bundled Node cannot find `libatomic.so.1`. These checks do not replace signed-in staff verification.
