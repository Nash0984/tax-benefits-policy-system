-- 042: The Virgin Islands SNAP gross income limit of 200 percent says its start date is not confirmed.
-- USDA's broad-based categorical eligibility chart (updated November 18, 2026) lists 200 percent for the
-- Virgin Islands. The agency's own FY2026 table says 175 percent through September 30, 2026, and no agency
-- page gives the date 200 percent began. Rules jawn starts it on November 12, 2026; the Navigator keeps
-- October 1, 2026, the start of the fiscal year, and now says in the citation that the date is not
-- confirmed. The value, quote and address stay the same.

WITH corrected (jurisdiction_code, param_key, dimension, effective_period, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('vi', 'snap_gross_limit_bps', 'default', '[2026-10-01, 2027-10-01)', 'USDA FNA, Broad-Based Categorical Eligibility (BBCE) chart (page updated November 18, 2026); the Virgin Islands agency has not published the date its 200 percent limit began, so this row starts with the fiscal year on October 1, 2026', 'Virgin Islands | All households are eligible (brochure) | No limit on assets | 200%', 'https://www.fna.usda.gov/snap/broad-based-categorical-eligibility', '2026-12-26', 'cd8684eb72ee98ca3561dfbedb5b455f82b02c3b8d9a7e660ba9c5173cb7a54b')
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
