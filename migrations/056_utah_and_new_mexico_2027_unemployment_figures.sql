-- 056: Utah's maximum weekly unemployment benefit and New Mexico's taxable wage base for 2027,
-- checked on 2027-01-01. Both 2027 rows held the 2026 amount because no 2027 source had been found.
-- Utah DWS now gives $838 for new claims effective on or after January 1, 2027 (2026: $806), and
-- New Mexico DWS gives a $36,000 taxable wage base for wages paid in 2027 (2026: $34,800).
-- Illinois and Nebraska have not published 2027 maximums yet, and Tennessee's $7,000 wage base is
-- set in its statute, so those rows keep their labeled amounts. Running the file twice changes nothing.

WITH replaced_figure (jurisdiction_code, param_key, dimension, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('ut', 'ui_max_wba_cents', 'default', '[2027-01-01, 2028-10-01)', 83800, 'Utah DWS, Unemployment Insurance Frequently Asked Questions, question 12 (weekly benefit amount formula)', 'up to $838 for new claims effective on or after January 1, 2027', 'https://jobs.utah.gov/ui/FAQ.html', '2027-01-01', 'a94ba54d1446583910410341c969f9d37eb1ed7f3bcd21f81f31fc6c59627fd7'),
    ('nm', 'ui_taxable_wage_base_cents', 'default', '[2027-01-01, 2028-10-01)', 3600000, 'NM Dept. of Workforce Solutions, Unemployment Insurance Tax Information, Taxable Wage Base', 'The taxable wage base for wages paid during calendar year 2027 is $36,000.00', 'https://www.dws.state.nm.us/UI-Tax-Information', '2027-01-01', 'a1952d9301ab8198e503d43f81bffc9b085785c9e99c82746aec9136225b5521')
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
