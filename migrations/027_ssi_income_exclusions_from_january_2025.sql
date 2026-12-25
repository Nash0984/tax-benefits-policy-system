-- 027: SSI income exclusions for January to September 2025, and the regulation's own words, checked on 2026-12-25.
-- The $20 general income exclusion (20 CFR 416.1124(c)(12)), the $65 earned income exclusion and the
-- one-half remainder exclusion (20 CFR 416.1112(c)(5) and (c)(7)) carry out 42 U.S.C. 1382a(b)(2)(A)
-- and (b)(4)(B)-(C), in force at these amounts since SSI began in 1974. The 002 seed held them only
-- from 2025-10-01, while the SSI federal benefit rate and resource limit start 2025-01-01, so SSI had
-- no answer for January to September 2025. This file adds the same figures for
-- [2025-01-01, 2025-10-01), the earliest SSI period the Navigator holds, in the same chapter as the
-- 2025 benefit rate.
-- The 002 quotes were summaries, not the regulation's words. Each quote below is copied from the
-- eCFR text of 20 CFR Part 416 (current through 2026-12-22): the first sentence of 416.1124(c)(12)
-- and the whole of 416.1112(c)(5) and (c)(7). The current rows for [2025-10-01, 2028-01-01) are
-- replaced bi-temporally with these quotes, as 021 does; the old rows stay as history.
-- The section sign is written as \u00a7 in E'...' strings, because the repository holds no non-ASCII bytes.
-- Running the file twice changes nothing: the new rows conflict with themselves on the parameters
-- exclusion constraint, and a current row that already holds its quote is skipped.

INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period) VALUES
    ('20000000-0000-4000-8000-000000000001', 'us', 'ssi_general_income_exclusion_cents', 'default', 2000, 'cents', '20 CFR sec. 416.1124(c)(12)', E'The first $20 of any unearned income in a month other than income in the form of in-kind support and maintenance received in the household of another (see \u00a7 416.1131) and income based on need.', 'https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/section-416.1124', '2026-12-25', 'ab5800a88f8e4d0e25e7676a320ed3fad86578a19debed6bf5ee3200940203ac', '[2025-01-01, 2025-10-01)'),
    ('20000000-0000-4000-8000-000000000001', 'us', 'ssi_earned_income_exclusion_cents', 'default', 6500, 'cents', '20 CFR sec. 416.1112(c)(5)', '$65 of earned income in a month;', 'https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/section-416.1112', '2026-12-25', '84855ca550c0ad96e03a1b9d63d8ae5bc5c4506a328364416f167b3a4bf11db7', '[2025-01-01, 2025-10-01)'),
    ('20000000-0000-4000-8000-000000000001', 'us', 'ssi_earned_income_remainder_disregard_bps', 'default', 5000, 'bps', '20 CFR sec. 416.1112(c)(7)', 'One-half of remaining earned income in a month;', 'https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/section-416.1112', '2026-12-25', 'ded1ee44b3d54b75a8cbb4f9dac4f0e7aa7a0cd4b0ab46ab9e653075cb905dba', '[2025-01-01, 2025-10-01)')
ON CONFLICT DO NOTHING;

WITH corrected (jurisdiction_code, param_key, dimension, effective_period, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('us', 'ssi_general_income_exclusion_cents', 'default', '[2025-10-01, 2028-01-01)', '20 CFR sec. 416.1124(c)(12)', E'The first $20 of any unearned income in a month other than income in the form of in-kind support and maintenance received in the household of another (see \u00a7 416.1131) and income based on need.', 'https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/section-416.1124', '2026-12-25', 'ab5800a88f8e4d0e25e7676a320ed3fad86578a19debed6bf5ee3200940203ac'),
    ('us', 'ssi_earned_income_exclusion_cents', 'default', '[2025-10-01, 2028-01-01)', '20 CFR sec. 416.1112(c)(5)', '$65 of earned income in a month;', 'https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/section-416.1112', '2026-12-25', '84855ca550c0ad96e03a1b9d63d8ae5bc5c4506a328364416f167b3a4bf11db7'),
    ('us', 'ssi_earned_income_remainder_disregard_bps', 'default', '[2025-10-01, 2028-01-01)', '20 CFR sec. 416.1112(c)(7)', 'One-half of remaining earned income in a month;', 'https://www.ecfr.gov/current/title-20/chapter-III/part-416/subpart-K/section-416.1112', '2026-12-25', 'ded1ee44b3d54b75a8cbb4f9dac4f0e7aa7a0cd4b0ab46ab9e653075cb905dba')
),
closed AS (
    UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
    FROM corrected c
    WHERE p.jurisdiction_code = c.jurisdiction_code AND p.param_key = c.param_key AND p.dimension = c.dimension
      AND p.effective_period = c.effective_period::daterange AND upper_inf(p.recorded_period)
      AND (p.quote_sha256, p.citation, p.source_url) IS DISTINCT FROM (c.quote_sha256, c.citation, c.source_url)
    RETURNING p.chapter_id, p.jurisdiction_code, p.param_key, p.dimension, p.value_int, p.unit, p.effective_period, p.agency_id
)
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT d.chapter_id, d.jurisdiction_code, d.param_key, d.dimension, d.value_int, d.unit, c.citation, c.source_quote, c.source_url, c.checked_date::date, c.quote_sha256, d.effective_period, d.agency_id
FROM closed d
JOIN corrected c ON c.jurisdiction_code = d.jurisdiction_code AND c.param_key = d.param_key AND c.dimension = d.dimension
  AND c.effective_period::daterange = d.effective_period;
