-- 022: The VITA photo ID quote matches the rules jawn record, checked on 2026-12-19.
-- The Navigator's quote for this yes or no figure was a sentence from an unrelated IRS Safeguards memo
-- ("1. 45-day notification reporting requirements ..."), which only passed the "figure appears in the
-- quote" audit because it starts with "1.". Rules jawn now quotes IRS Publication 5166 (QSR #3). The audit
-- skips yes or no (boolean_int) figures, so this quote needs no number. The row is replaced bi-temporally
-- and skipped once it matches, exactly as in 021. Characters outside ASCII would be E'...' strings.

WITH corrected (jurisdiction_code, param_key, dimension, effective_period, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('us', 'doc_vita_unexpired_photo_id_required', 'default', '[2025-01-01, 2028-01-01)', 'IRS Pub. 5166 (Rev. 10-2026), VITA/TCE Volunteer Quality Site Requirements, QSR #3', 'Original photo identification (ID) for the taxpayer (and spouse, if married filing jointly)', 'https://www.irs.gov/pub/irs-pdf/p5166.pdf', '2026-12-19', '7565065242fbba6e6b0b95a6baefd3c84c4c3a54b982cdfb04ffb78644e8ec1e')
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
