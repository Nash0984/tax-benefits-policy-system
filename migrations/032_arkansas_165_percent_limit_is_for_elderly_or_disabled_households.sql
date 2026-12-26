-- 032: Arkansas's 165% SNAP gross income limit is for households with an elderly or disabled member, checked on 2026-12-26.
-- The row stored it under the "default" dimension, so the engine gave 165% to every Arkansas household with
-- resources at or under $5,500. The Arkansas Department of Human Services' SNAP Certification Manual, Appendix AA
-- (appendices dated October 1, 2026), sets 130% for regular households and 165% for aged or disabled households,
-- and the USDA BBCE chart (page updated November 18, 2026) has one Arkansas row for each. Rules jawn records the
-- same split (snap.state.opt.bbce-gross-pct-with-elderly-or-disabled, 165; ...-without-elderly-or-disabled, 130).
-- The row moves to the "elderly_or_disabled" dimension with the agency's own words. The old row stays as history;
-- running the file twice changes nothing, because no current row keeps the old dimension.

WITH moved_dimension (jurisdiction_code, param_key, old_dimension, new_dimension, effective_period, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('ar', 'snap_bbce_conditional_gross_limit_bps', 'default', 'elderly_or_disabled', '[2025-10-01, 2027-10-01)', 'Arkansas DHS Division of County Operations, SNAP Certification Manual, Appendix AA, Broad Based Categorical Eligibility (appendices dated October 1, 2026)', 'Broad Based Categorical Eligibility (BBCE) applies to all SNAP households who fall under the TANF BBCE income limits which are 130% FPL for regular households and 165% FPL for aged/disabled households.', 'https://humanservices.arkansas.gov/wp-content/uploads/SNAP-Appendices-10.01.2026.pdf', '2026-12-26', '2b111e5709453af89ac3198e43d0ec51b85be3cd4290b558a8f5445fbc64e0b1')
),
closed AS (
    UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
    FROM moved_dimension m
    WHERE p.jurisdiction_code = m.jurisdiction_code AND p.param_key = m.param_key AND p.dimension = m.old_dimension
      AND p.effective_period = m.effective_period::daterange AND upper_inf(p.recorded_period)
    RETURNING p.chapter_id, p.jurisdiction_code, p.param_key, p.dimension, p.value_int, p.unit, p.effective_period, p.agency_id
)
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT d.chapter_id, d.jurisdiction_code, d.param_key, m.new_dimension, d.value_int, d.unit, m.citation, m.source_quote, m.source_url, m.checked_date::date, m.quote_sha256, d.effective_period, d.agency_id
FROM closed d
JOIN moved_dimension m ON m.jurisdiction_code = d.jurisdiction_code AND m.param_key = d.param_key AND m.old_dimension = d.dimension;
