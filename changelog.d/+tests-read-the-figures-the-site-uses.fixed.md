Four test files checked figures that the site no longer uses. `test_rules_conformance_and_units`
(including the 20 hand-worked conformance vectors), `test_ex_parte_renewals`,
`test_z3_session_and_gcs` and `test_policy_studio_drafts_and_checks` built the repository from
the raw 002 seed, which skips every later correction (migrations 016 onward) and rules jawn's
pinned figures. A figure fixed in a migration could not show up in them, and a correction could
change the site without failing them. They now read the figures the site's seed mode uses. Two
expectations were checking old figures and are corrected: the homeless shelter deduction case
in `test_05` now uses FY2027's $205.66 cap ($468, was $466 with the $143 in 7 CFR
273.10(e)(1)(i)(G)), and `test_02` counts current chapters. A new test stops a test from loading
the raw seed again.
