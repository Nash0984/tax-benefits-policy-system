-- 029: SNAP gross income limits for the Virgin Islands and Ohio that change inside the period, checked on 2026-12-25.
-- Each row held one limit for October 1, 2025 to September 30, 2027.
--   * Virgin Islands: the Department of Human Services' own FY2026 table (October 1, 2025 to September 30,
--     2026) sets the maximum gross monthly income at 175% of poverty (200% for elderly or disabled
--     households), and its October 1, 2025 press release says the same; earlier editions of the USDA chart
--     also showed 175%. FY2026 takes 175%; FY2027 keeps 200% from the current USDA chart. The agency has not
--     published the date 200% started; this file uses October 1, 2026. Rules jawn holds 200% from October 1, 2025.
--   * Ohio: Ohio Administrative Code 5101:4-2-02, effective November 1, 2026, raises the limit to 200%, as rules
--     jawn records (snap.state.opt.bbce-gross-pct.oh, with its quote). Until then Ohio stays at 130%, which the
--     USDA chart (page updated November 18, 2026) still shows.
-- Migration 030 gives the parts that keep the old value their source's words. The old row stays as history;
-- running the file twice changes nothing, because no current row keeps the two-year period.

WITH split_period (jurisdiction_code, param_key, dimension, old_period, first_period, second_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('oh', 'snap_gross_limit_bps', 'default', '[2025-10-01, 2027-10-01)', '[2026-11-01, 2027-10-01)', '[2025-10-01, 2026-11-01)', 20000, 'Ohio Administrative Code 5101:4-2-02, Food assistance: categorically eligible assistance groups (Ohio Department of Job and Family Services), effective November 1, 2026', 'An AG with gross income at or below two hundred per cent of the federal poverty level according to their AG size that is provided a notice and a text message with a link that includes information about Ohio careline services and how to access those services.', 'https://codes.ohio.gov/assets/laws/administrative-code/authenticated/5101/4/2/5101$4-2-02_20261101.pdf', '2026-12-25', '17ecf47d075dd85c4e9f17ce907672ac194325bf8b3c172a65f15863a3e5ff83'),
    ('vi', 'snap_gross_limit_bps', 'default', '[2025-10-01, 2027-10-01)', '[2025-10-01, 2026-10-01)', '[2026-10-01, 2027-10-01)', 17500, 'U.S. Virgin Islands DHS Division of Family Assistance, SNAP FY 2026 COLA Adjustments and Deductions Table (October 1, 2025 to September 30, 2026)', 'Maximum Gross Monthly Income 175% of Poverty', 'https://dhs.vi.gov/wp-content/uploads/2025/10/DFA_FY-2026-COLA-ADJUSTMENTS-AND-DEDUCTIONS-TABLE.pdf', '2026-12-25', '1495c1fdf9eb81b4f90b2b6fd7ebff3a469c206336aa275132e9825748713f1d')
),
closed AS (
    UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
    FROM split_period s
    WHERE p.jurisdiction_code = s.jurisdiction_code AND p.param_key = s.param_key AND p.dimension = s.dimension
      AND p.effective_period = s.old_period::daterange AND upper_inf(p.recorded_period)
    RETURNING p.chapter_id, p.jurisdiction_code, p.param_key, p.dimension, p.value_int, p.unit, p.citation,
              p.source_quote, p.source_url, p.checked_date, p.quote_sha256, p.agency_id
),
first_rows AS (
    INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
    SELECT d.chapter_id, d.jurisdiction_code, d.param_key, d.dimension, s.value_int, d.unit, s.citation, s.source_quote, s.source_url, s.checked_date::date, s.quote_sha256, s.first_period::daterange, d.agency_id
    FROM closed d
    JOIN split_period s ON s.jurisdiction_code = d.jurisdiction_code AND s.param_key = d.param_key AND s.dimension = d.dimension
    RETURNING 1
)
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT d.chapter_id, d.jurisdiction_code, d.param_key, d.dimension, d.value_int, d.unit, d.citation, d.source_quote, d.source_url, d.checked_date, d.quote_sha256, s.second_period::daterange, d.agency_id
FROM closed d
JOIN split_period s ON s.jurisdiction_code = d.jurisdiction_code AND s.param_key = d.param_key AND s.dimension = d.dimension;
