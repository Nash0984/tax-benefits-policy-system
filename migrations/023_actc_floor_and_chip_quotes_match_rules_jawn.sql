-- 023: The ACTC earned income floor and New Mexico CHIP quotes match the rules jawn records, checked on 2026-12-19.
-- ACTC earned income floor (FY2025 and FY2026): the Navigator's quote spliced 26 U.S.C. 24(d)(1)(B)(i)
-- with "..." and 24(h)(6). Rules jawn now leads with the 24(h)(6) sentence, which holds the $2,500 figure,
-- and keeps 24(d)(1)(B)(i) as its second source (see rules jawn ade1241f, 7b3da1fe).
-- New Mexico CHIP (FY2025 and FY2026): the Navigator's quote left out the clause for children age 6 to 18;
-- the rules jawn quote is verbatim in the State plan amendment 26-0010.
-- Each row is replaced bi-temporally and skipped once it matches, exactly as in 021 and 022.

WITH corrected (jurisdiction_code, param_key, dimension, effective_period, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('nm', 'chip_child_magi_limit_bps', 'default', '[2025-10-01, 2026-10-01)', 'NM HCA MAGI CHIP State Plan (SPA NM-26-0010)', 'Under the current MAGI methodology, children age 0 to 5 between 240% and 300% FPL along with children age 6 to 18 between 190% and 240% FPL can qualify for CHIP under New Mexico Medicaid eligibility rules.', 'https://hca.nm.gov/sites/default/files/2026-11/26-0010%20CHIP_%20Pending%20SPAs%20Webpage%20Materials.pdf', '2026-12-19', 'e8e9fb5bfae7875be19fa07b918654887cd95fb76774129ab25e6324d951fe3e'),
    ('nm', 'chip_child_magi_limit_bps', 'default', '[2026-10-01, 2027-10-01)', 'NM HCA MAGI CHIP State Plan (SPA NM-26-0010)', 'Under the current MAGI methodology, children age 0 to 5 between 240% and 300% FPL along with children age 6 to 18 between 190% and 240% FPL can qualify for CHIP under New Mexico Medicaid eligibility rules.', 'https://hca.nm.gov/sites/default/files/2026-11/26-0010%20CHIP_%20Pending%20SPAs%20Webpage%20Materials.pdf', '2026-12-19', 'e8e9fb5bfae7875be19fa07b918654887cd95fb76774129ab25e6324d951fe3e'),
    ('us', 'actc_earned_income_floor_cents', 'default', '[2025-01-01, 2026-01-01)', '26 U.S.C. Sec. 24(h)(6)', E'Subsection (d)(1)(B)(i) shall be applied by substituting \u201c$2,500\u201d for \u201c$3,000\u201d.', 'https://uscode.house.gov/us/usc/t26/s24', '2026-12-19', '72219bd79a3237fb2ae534a33e1291ecc7f4b5e8b90c1e0c6f9091a299dd89dc'),
    ('us', 'actc_earned_income_floor_cents', 'default', '[2026-01-01, 2027-01-01)', '26 U.S.C. Sec. 24(h)(6)', E'Subsection (d)(1)(B)(i) shall be applied by substituting \u201c$2,500\u201d for \u201c$3,000\u201d.', 'https://uscode.house.gov/us/usc/t26/s24', '2026-12-19', '72219bd79a3237fb2ae534a33e1291ecc7f4b5e8b90c1e0c6f9091a299dd89dc')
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
