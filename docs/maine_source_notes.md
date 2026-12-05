# Maine (`me`) source notes

Maine rows in `002_seed_programs.sql` carry a verbatim quote and SHA-256 from a source this
project fetched on 2026-12-05. Anything an official page blocked is listed under "Not seeded".

## Seeded

| Program | Parameter | Value | Source |
|---|---|---|---|
| SNAP | `snap_gross_limit_bps` | 20000 (FY2026 and FY2027) | USDA FNS Broad-Based Categorical Eligibility table, Maine row, pages updated 2026-06-29 (stored copy in `qc_platform`) and 2026-11-18 |
| SNAP | `hcsua_cents` | 109600 (FY2026 only) | 10-144 CMR ch. 301 § 999-3, Chart 8, adopted by Rule #244A (effective 2026-05-17, retroactive to 2025-10-01), as captured in `qc_platform` rule record `snap.state.hcsua` on 2026-10-12. The maine.gov PDF itself was not reachable from this build |
| CHIP | `chip_child_magi_limit_bps` | 30000 | 22 M.R.S. § 3174-G(1)(B) |
| State EITC | `state_eitc_match_bps` | 2500 default, 5000 `childless` | 36 M.R.S. § 5219-S(1-A) |

`me-medicaid-eligibility-groups` is a manual chapter without parameters. It quotes the 209%
pregnancy group, the 100% elderly or disabled group, and the 133% plus 5% adult group, which
equals the federal 138% default.

## Conflicts in the imported materials

- SNAP BBCE gross limit: `jawn-iee` and the axiom corpus say 185% FPL. The FNS table says 200%.
- Pregnancy and children: `jawn-iee` says 209%, the corpus says 200%. 22 M.R.S. § 3174-G says 209%
  (pregnancy) and 300% (under 21).
- TANF 60-month limit: the materials cite 22 M.R.S. § 3769, which is "Disbursements". The limit
  is in 22 M.R.S. § 3762(18). TANF is not a program in this schema.

## Not seeded (agency pages blocked this container, or no schema program)

- LIHEAP Maine state median income table (ACF attachment returned an empty 202 response).
- SNAP FFY2027 heating and cooling allowance: the captured $1,183 comes from proposed Rule #248P (posted 2026-09-30), not an adopted rule, so it stays on the federal default. Seed it when the adoption is confirmed. Non-heat ($598 FFY2026, $646 FFY2027) and phone ($114, $123) allowances have no parameter key.
- Maine property tax fairness credit, 36 M.R.S. § 5219-II. The schema has no program for it.

## Provenance of captured figures

The FFY2026 heating and cooling figure was read from the adopted rule's Chart 8 by an earlier session and signed off by the repo owner on 2026-10-12. Earlier third-party figures for the Maine basic ($5) and phone ($57) allowances were wrong against that chart and were not used.
