# Independent Parity Audit: Verified Capabilities vs. Remaining Statutory Scope

> **Historical note:** This audit records the `v2.0` baseline (40 jurisdictions, 14 programs). For current `v5.1.0` coverage (61 jurisdictions, 40 Rule IR programs, 1,406 chapters, 11,296 parameters), see `README.md`, `docs/architecture.md`, and `docs/statutory_scope_and_parity.md`.

## Executive Summary

`tax-benefits-policy-system` v2.0 delivers a standalone, primary-source-verified vertical slice across 40 jurisdictions (`us`, `pa`, `phl`, `ny`, `nyc`, `ca`, `va`, `dc`, `nm`, `tx`, `me`, `pr` and 28 more states with USDA-sourced SNAP gross income limits) and 14 programs. Every numeric parameter in `migrations/002_seed_programs.sql` carries an official citation, a verbatim primary-source quote, a canonical URL, a verification date, and a SHA-256 digest checked on load and during policy chat entailment verification.

## 1. Upgraded Capabilities Verified in v2.0

* **Program-Specific Effective Calendars & Unified Parameter Keys:** SNAP, Medicaid, CHIP, and LIHEAP rows are dated on federal fiscal years (`[2025-10-01, 2026-10-01)` for FY2026 and `[2026-10-01, 2027-10-01)` for FY2027), while federal, state, and municipal tax programs are dated on calendar tax years (`[2025-01-01, 2026-01-01)` for TY2025 and `[2026-01-01, 2027-01-01)` for TY2026) under identical `param_key` names across every period.
* **SNAP Household Scaling & Fiscal-Year QC Tolerance:** `evaluator.py` scales FPL and maximum allotments cleanly for 8+ member households using `each_additional` increments, and `qc.py` resolves `snap_qc_error_tolerance_cents` by fiscal year (`$58` in FY2026 per PM 25-04; `$59` in FY2027 per PM 26-05).
* **IRS EIC Table Whole-Dollar Method & Separate Childless Phase-Out Thresholds:** Federal EITC models `eitc_phase_out_start_with_children_cents` (`$31,160` MFJ / `$23,890` other in TY2026) separately from `eitc_phase_out_start_no_children_cents` (`$18,140` MFJ / `$10,860` other in TY2026) and rounds via the IRS Form 1040 / Publication 596 EIC Table method.
* **Local & State Statutory Completeness:**
  * **Philadelphia LOOP:** Enforces the 120% AMI household income cap by family size (`1..10`) and requires property taxes to be current or in an Owner-Occupied Payment Agreement (`real_estate_taxes_current_or_in_payment_agreement`).
  * **Texas Medicaid:** Models Parents and Caretaker Relatives (`TP 08`, Texas Works Handbook `C-131.2`) after the 5% FPL standard MAGI disregard (`A-1340`), alongside `0%` non-expansion for childless adults.
  * **New York City EITC:** Implements the 9-band NYAGI sliding scale (`10%` to `30%` with `0.00002` per-dollar transition ramps) under Form IT-215 Worksheet C.
  * **VITA Scope:** Applies the `$50,000` Schedule C expense limit from current IRS Publication 4012.
* **Multi-Page Web UI:** Six server-routed workspaces (`/`, `/chat`, `/navigator`, `/rule-map`, `/screener`, `/studio`) call `/api/v1/*` directly with zero duplicate client-side benefit math.

## 2. Remaining Statutory Boundaries Outside v2.0 Scope

* **Additional SNAP Deductions (`7 CFR sec. 273.9(d)`):** Dependent care, court-ordered child support paid, elderly/disabled excess medical expenses above `$35/mo`, and New York's 3-tier BBCE split (`200%` elderly/disabled, `150%` earned income, `130%` general) remain future extensions.
* **Full IRC sec. 152 Tie-Breaker & Non-Filer MAGI Rules:** `units.py` partitions SNAP, IRS Tax, and Medicaid MAGI units from explicit dependency and co-residence fields rather than full 6-month residency, support-share, or non-custodial Form 8332 questionnaires.
* **Income Tax Liability & PA Schedule SP Dollar Forgiveness:** Federal income tax liability is accepted as an input field on `DwellingAndCaseFacts`, and Philadelphia Wage Tax Refund screens withholding eligibility rather than computing PA-40 Schedule SP forgiveness tiers directly.