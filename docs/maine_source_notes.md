# Maine (`me`) source notes

Maine rows in `migrations/002_seed_programs.sql` carry a quote and its SHA-256.
`tests/test_maine_jurisdiction.py` checks every Maine quote hash and the figures below.
Navigator 4.4.0 and GitHub main (2.0.0) both seed Maine. This page records where they
differ and which figure the merged version keeps.

## Figures checked

| Program | Parameter | 4.4.0 | GitHub main | Kept | Source |
|---|---|---|---|---|---|
| SNAP | `snap_gross_limit_bps` | 20000, FY2026 and FY2027 | 20000, FY2026 and FY2027 | 20000 | USDA FNS Broad-Based Categorical Eligibility chart, Maine row, page updated 2026-11-18 |
| SNAP | `hcsua_cents` | 109600, FY2026 and FY2027 | 109600, FY2026 only | 109600 (see open questions) | 10-144 CMR ch. 301 sec. 999-3, Chart 8, adopted by Rule #244A; FNS FY2026 SUA table |
| CHIP | `chip_child_magi_limit_bps` | 30500 | 30000 | 30500 | 22 M.R.S. sec. 3174-G(1)(B) says 300%. 4.4.0 adds the 5-point MAGI disregard to every CHIP ceiling because the CHIP check has no separate disregard step |
| State EITC | `state_eitc_match_bps` | 2500 default and with a child, 5000 `childless` | same | same | 36 M.R.S. sec. 5219-S(1-A) |

## Corrected in migration 006

The Maine SNAP chapter (`me-snap-bbce-and-options`) said the gross income limit is 130% of
the federal poverty level. Its own parameter and the FNS chart say 200% with no asset limit.
Migration `006_maine_snap_chapter_correction.sql` corrects the summary, the guide and the
quoted authority. The seed repository applies the same text update.

## Open questions for the owner

- SNAP FFY2027 utility allowances. 4.4.0 carries the FY2026 FNS table figures into FY2027
  for 234 utility-allowance rows across the jurisdictions, Maine included. Maine's FFY2027
  figures are in proposed Rule #248P (posted 2026-09-30, proposed effective 2026-10-01); no
  adopted rule was found on 2026-12-12. Ending the Maine rows at 2026-09-30 alone would make
  Maine fall back to the `us` default of $464, which is a Texas figure, so the dates were
  left as they are. The FY2027 dates need one decision for all jurisdictions.
- The CHIP quote for Maine names the CMS eligibility-levels table as saying 305%. That table
  (data as of 2023-12-01) shows 300% for Maine children with no separate CHIP program. The
  figure works as an effective ceiling, but the quote wording does not match the CMS page.

## Not seeded

- Maine property tax fairness credit, 36 M.R.S. sec. 5219-II. The schema has no program for it.
- GitHub main's Maine state EITC document-review rule (its migration 013) belongs with the
  document verification rules table, which the documents part ports.
