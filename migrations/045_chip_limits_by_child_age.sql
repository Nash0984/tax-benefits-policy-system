-- 045: CHIP income limits for children by age, as California and New Mexico set them.
-- California's limit for children was 322 percent everywhere. Children's Medi-Cal (OTLICP) covers
-- up to 266 percent statewide; the County Children's Health Initiative Program's 266 to 322 percent
-- covers Santa Clara, San Francisco and San Mateo counties only, now held under county_fips
-- dimensions that apply when a case gives its county. New Mexico's limit was 300 percent for
-- every child; its own page gives 300 percent to age 5 and 240 percent from age 6, now held under
-- the dimension age:6_18.

WITH replaced_figure (jurisdiction_code, param_key, dimension, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('ca', 'chip_child_magi_limit_bps', 'default', '[2025-10-01, 2026-10-01)', 26600, 'DHCS, Program Income Eligibility Comparison (2025), note 3; the County Children''s Health Initiative Program''s 266% to 322% covers Santa Clara, San Francisco and San Mateo counties only (DHCS MEDIL I 26-12)', 'The Optional Targeted Low-Income Children''s Program (OTLICP) serves children under 19 years of age with a household MAGI up to 266% FPL.', 'https://www.dhcs.ca.gov/wp-content/uploads/2025/10/Program-Income-Eligibility-Comparison2025.pdf', '2026-12-26', 'd97ad64ea05f6d635b647b039a4e457978573acdb24c88fca2a6dd8d312b81e7'),
    ('ca', 'chip_child_magi_limit_bps', 'default', '[2026-10-01, 2027-10-01)', 26600, 'DHCS, Program Descriptions by FPL, Enclosure 3 (April 27, 2026); the County Children''s Health Initiative Program''s 266% to 322% covers Santa Clara, San Francisco and San Mateo counties only (DHCS MEDIL I 26-12)', '266% FPL | = ACA OTLIC', 'https://www.dhcs.ca.gov/services/medi-cal-resources/medi-cal-eligibility-division/all-county-welfare-directors-medi-cal-eligibility-division-information-letters/program-descriptions-by-fpl-enclosure-3', '2026-12-26', '075c9baea310ce3719abecf122c04249d84ce370e3beff3110ad477460d3433a')
),
closed AS (
    UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
    FROM replaced_figure f
    WHERE p.jurisdiction_code = f.jurisdiction_code AND p.param_key = f.param_key AND p.dimension = f.dimension
      AND p.effective_period = f.effective_period::daterange AND upper_inf(p.recorded_period)
      AND p.value_int <> f.value_int
    RETURNING p.chapter_id, p.jurisdiction_code, p.param_key, p.dimension, p.unit, p.effective_period, p.agency_id
)
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT d.chapter_id, d.jurisdiction_code, d.param_key, d.dimension, f.value_int, d.unit, f.citation, f.source_quote, f.source_url, f.checked_date::date, f.quote_sha256, d.effective_period, d.agency_id
FROM closed d
JOIN replaced_figure f ON f.jurisdiction_code = d.jurisdiction_code AND f.param_key = d.param_key AND f.dimension = d.dimension
  AND f.effective_period::daterange = d.effective_period;

WITH added_figure (jurisdiction_code, param_key, dimension, unit, like_param_key, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('ca', 'chip_child_magi_limit_bps', 'county_fips:06075', 'bps', 'chip_child_magi_limit_bps', '[2025-10-01, 2026-10-01)', 32200, 'DHCS Medi-Cal Eligibility Division Information Letter I 26-12 (April 20, 2026), CCHIP Eligibility; San Francisco County (FIPS 06075)', 'CCHIP is only available in Santa Clara, San Francisco, and San Mateo counties. It provides full scope coverage to children ages 0-19 whose families have incomes between 266% and 322% of the FPL.', 'https://www.dhcs.ca.gov/services/medi-cal/eligibility/letters/Documents/I-26-12.pdf', '2026-12-26', '2fc05a27ff47a8710a5fd87e1e253a44771e82b21f191a25944e744499654a0f'),
    ('ca', 'chip_child_magi_limit_bps', 'county_fips:06075', 'bps', 'chip_child_magi_limit_bps', '[2026-10-01, 2027-10-01)', 32200, 'DHCS Medi-Cal Eligibility Division Information Letter I 26-12 (April 20, 2026), CCHIP Eligibility; San Francisco County (FIPS 06075)', 'CCHIP is only available in Santa Clara, San Francisco, and San Mateo counties. It provides full scope coverage to children ages 0-19 whose families have incomes between 266% and 322% of the FPL.', 'https://www.dhcs.ca.gov/services/medi-cal/eligibility/letters/Documents/I-26-12.pdf', '2026-12-26', '2fc05a27ff47a8710a5fd87e1e253a44771e82b21f191a25944e744499654a0f'),
    ('ca', 'chip_child_magi_limit_bps', 'county_fips:06081', 'bps', 'chip_child_magi_limit_bps', '[2025-10-01, 2026-10-01)', 32200, 'DHCS Medi-Cal Eligibility Division Information Letter I 26-12 (April 20, 2026), CCHIP Eligibility; San Mateo County (FIPS 06081)', 'CCHIP is only available in Santa Clara, San Francisco, and San Mateo counties. It provides full scope coverage to children ages 0-19 whose families have incomes between 266% and 322% of the FPL.', 'https://www.dhcs.ca.gov/services/medi-cal/eligibility/letters/Documents/I-26-12.pdf', '2026-12-26', '2fc05a27ff47a8710a5fd87e1e253a44771e82b21f191a25944e744499654a0f'),
    ('ca', 'chip_child_magi_limit_bps', 'county_fips:06081', 'bps', 'chip_child_magi_limit_bps', '[2026-10-01, 2027-10-01)', 32200, 'DHCS Medi-Cal Eligibility Division Information Letter I 26-12 (April 20, 2026), CCHIP Eligibility; San Mateo County (FIPS 06081)', 'CCHIP is only available in Santa Clara, San Francisco, and San Mateo counties. It provides full scope coverage to children ages 0-19 whose families have incomes between 266% and 322% of the FPL.', 'https://www.dhcs.ca.gov/services/medi-cal/eligibility/letters/Documents/I-26-12.pdf', '2026-12-26', '2fc05a27ff47a8710a5fd87e1e253a44771e82b21f191a25944e744499654a0f'),
    ('ca', 'chip_child_magi_limit_bps', 'county_fips:06085', 'bps', 'chip_child_magi_limit_bps', '[2025-10-01, 2026-10-01)', 32200, 'DHCS Medi-Cal Eligibility Division Information Letter I 26-12 (April 20, 2026), CCHIP Eligibility; Santa Clara County (FIPS 06085)', 'CCHIP is only available in Santa Clara, San Francisco, and San Mateo counties. It provides full scope coverage to children ages 0-19 whose families have incomes between 266% and 322% of the FPL.', 'https://www.dhcs.ca.gov/services/medi-cal/eligibility/letters/Documents/I-26-12.pdf', '2026-12-26', '2fc05a27ff47a8710a5fd87e1e253a44771e82b21f191a25944e744499654a0f'),
    ('ca', 'chip_child_magi_limit_bps', 'county_fips:06085', 'bps', 'chip_child_magi_limit_bps', '[2026-10-01, 2027-10-01)', 32200, 'DHCS Medi-Cal Eligibility Division Information Letter I 26-12 (April 20, 2026), CCHIP Eligibility; Santa Clara County (FIPS 06085)', 'CCHIP is only available in Santa Clara, San Francisco, and San Mateo counties. It provides full scope coverage to children ages 0-19 whose families have incomes between 266% and 322% of the FPL.', 'https://www.dhcs.ca.gov/services/medi-cal/eligibility/letters/Documents/I-26-12.pdf', '2026-12-26', '2fc05a27ff47a8710a5fd87e1e253a44771e82b21f191a25944e744499654a0f'),
    ('nm', 'chip_child_magi_limit_bps', 'age:6_18', 'bps', 'chip_child_magi_limit_bps', '[2025-10-01, 2026-10-01)', 24000, 'NM HCA MAGI CHIP State Plan (SPA NM-26-0010); children age 6 to 18', 'Under the current MAGI methodology, children age 0 to 5 between 240% and 300% FPL along with children age 6 to 18 between 190% and 240% FPL can qualify for CHIP under New Mexico Medicaid eligibility rules.', 'https://hca.nm.gov/sites/default/files/2026-11/26-0010%20CHIP_%20Pending%20SPAs%20Webpage%20Materials.pdf', '2026-12-26', 'e8e9fb5bfae7875be19fa07b918654887cd95fb76774129ab25e6324d951fe3e'),
    ('nm', 'chip_child_magi_limit_bps', 'age:6_18', 'bps', 'chip_child_magi_limit_bps', '[2026-10-01, 2027-10-01)', 24000, 'NM HCA MAGI CHIP State Plan (SPA NM-26-0010); children age 6 to 18', 'Under the current MAGI methodology, children age 0 to 5 between 240% and 300% FPL along with children age 6 to 18 between 190% and 240% FPL can qualify for CHIP under New Mexico Medicaid eligibility rules.', 'https://hca.nm.gov/sites/default/files/2026-11/26-0010%20CHIP_%20Pending%20SPAs%20Webpage%20Materials.pdf', '2026-12-26', 'e8e9fb5bfae7875be19fa07b918654887cd95fb76774129ab25e6324d951fe3e')
)
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT l.chapter_id, a.jurisdiction_code, a.param_key, a.dimension, a.value_int, a.unit, a.citation, a.source_quote, a.source_url, a.checked_date::date, a.quote_sha256, a.effective_period::daterange, l.agency_id
FROM added_figure a
JOIN LATERAL (
    SELECT p.chapter_id, p.agency_id FROM parameters p
    WHERE p.jurisdiction_code = a.jurisdiction_code AND p.param_key = a.like_param_key AND upper_inf(p.recorded_period)
    ORDER BY p.effective_period DESC LIMIT 1
) l ON true
-- db-sync reruns numbered migrations before every deploy. Skip only an exact active
-- row; if a row with this key has different data, the exclusion constraint still
-- rejects the insert instead of silently treating the mismatch as complete.
WHERE NOT EXISTS (
    SELECT 1 FROM parameters existing
    WHERE existing.chapter_id = l.chapter_id
      AND existing.agency_id = l.agency_id
      AND existing.jurisdiction_code = a.jurisdiction_code
      AND existing.param_key = a.param_key
      AND existing.dimension = a.dimension
      AND existing.effective_period = a.effective_period::daterange
      AND upper_inf(existing.recorded_period)
      AND existing.value_int = a.value_int
      AND existing.unit = a.unit
      AND existing.citation = a.citation
      AND existing.source_quote = a.source_quote
      AND existing.source_url = a.source_url
      AND existing.checked_date = a.checked_date::date
      AND existing.quote_sha256 = a.quote_sha256
);
