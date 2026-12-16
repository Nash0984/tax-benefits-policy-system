# Real-World Product Positioning & Operational Use Cases

## 1. Platform Summary

`tax-benefits-policy-system` (the **Tax and Benefits Policy Navigator**) unifies a bi-temporal **policy manual**, a **14-Program Tax & Benefits Screener**, a **Pre-Issuance Quality Control (QC) Auditor**, and an **MCP Grounding Server** over a single quote-attested statutory database.

## 2. Benchmark Comparison

| Category | Typical Limitation | How `tax-benefits-policy-system` Addresses It |
| :--- | :--- | :--- |
| **Policy RAG Chatbots** | Retrieve prose chunks without exact integer benefit math or quote-level number verification. | Pairs corpus-indexed rule search with integer-cent adjudication and SHA-256 primary-source quote verification (`verify_parameter_against_quote`). |
| **Static Microsimulators** | Require code changes for parameter updates, default missing inputs to `$0`, and omit caseworker QC workflows. | Stores parameters in bi-temporal SQL with `None != $0` tri-state halting and `QF_LIA` `unsat_core` + 1-cent cliff proofs. |
| **Single-Unit Screeners** | Treat a physical address as one flat household size and miss VITA or municipal property-tax rules. | Splits one roster into separate SNAP (`7 CFR sec. 273.1`), IRS Tax (`26 U.S.C. sec. 152`), and Medicaid MAGI (`42 CFR sec. 435.603`) units, enforces `26 U.S.C. sec. 7216` consent, and compares 10-year Philadelphia Homestead vs LOOP relief. |
| **Post-Issuance QC Reviews** | Catch SNAP payment errors months after issuance during federal FNS-380 sampling. | Runs pre-issuance checks against the fiscal-year USDA FNS QC error tolerance (`$58` in FY2026; `$59` in FY2027), `7 CFR sec. 273.10(c)(2)` pay conversion, and `P.L. 119-21 sec. 10104` internet shelter exclusions. |

## 3. Core Deployment Modes

### A. Pre-Issuance SNAP & Medicaid Quality Control Sidecar
Plugs `/api/v1/qc/pre-issuance` before case authorization to flag payroll variances exceeding the active fiscal-year FNS QC threshold and prohibited internet shelter deductions while generating cited caseworker narratives.

### B. Integrated VITA Tax-to-Benefits & Municipal Relief Workbench
Screens IRS Publication 4012 scope (`$50,000` Schedule C expense ceiling), enforces `26 U.S.C. sec. 7216` taxpayer consent, tracks the 12-month `26 U.S.C. sec. 6409` tax refund shield, computes whole-dollar IRS EIC Table credits plus state/NYC EITC stacks, and compares Philadelphia Homestead (`1.3998%` tax rate on `$100,000`) against LOOP (`120%` AMI + tax compliance).

### C. Authoritative MCP Server for Civic & Call-Center Assistants
Runs `policy-system mcp` over stdio with the official MCP Python SDK 2.x (`MCPServer`, `mcp>=2.3,<3`) so external AI clients query quote-attested rules and deterministic benefit calculations. Setting `POLICY_SYSTEM_MCP_RESOURCE_URL` (the exact public HTTPS `/mcp` address) and `OIDC_ISSUER_URL` also serves streamable HTTP at `/mcp`, where every request needs a signed OIDC access token for that address with the `policy:use` scope.