-- 046: The federal 7 percent cap on CCDF family co-payments, from 2025 until it was rescinded.
-- The Navigator held the cap for 2027 only, and used 7 percent for every other date. The 2024 rule's
-- cap at 45 CFR 98.45(l)(3) ran until July 13, 2026, when HHS rescinded it (91 FR 25796). The cap now
-- runs from January 1, 2025 to July 13, 2026, and the 2027 row ends; with no row, a family's
-- co-payment follows the jurisdiction's schedule.

WITH added_figure (jurisdiction_code, param_key, dimension, unit, like_param_key, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('us', 'ccdf_max_copay_income_bps', 'default', 'bps', 'ccdf_asset_limit_cents', '[2025-01-01, 2026-07-13)', 700, '45 CFR sec. 98.45(l)(3) (2024 CCDF final rule, 89 FR 15366), as quoted in HHS ACF, Restoring Flexibility in the CCDF, 91 FR 25796 (May 12, 2026), effective July 13, 2026; the figure ends here because the rule that set it was rescinded', 'The final rule at sec. 98.45(l)(3) rescinds the requirement for States, Territories, and Tribes to establish co-payment policies for families that are "not to exceed 7 percent of income for all families, regardless of the number of children in care who may be receiving CCDF assistance."', 'https://www.federalregister.gov/documents/2026/05/12/2026-09382/restoring-flexibility-in-the-child-care-and-development-fund-ccdf', '2026-12-26', '23003ad3636070bc18516faa79efacec96080e591663b2667ca380eda1cc80f4')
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

WITH retired_figure (jurisdiction_code, param_key, dimension, effective_period) AS (VALUES
    ('us', 'ccdf_max_copay_income_bps', 'default', '[2027-01-01, 2028-01-01)')
)
UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
FROM retired_figure r
WHERE p.jurisdiction_code = r.jurisdiction_code AND p.param_key = r.param_key AND p.dimension = r.dimension
  AND p.effective_period = r.effective_period::daterange AND upper_inf(p.recorded_period);
