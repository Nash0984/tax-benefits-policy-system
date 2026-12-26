-- Maine's SNAP utility allowances from October 1, 2026 keep the FY2026 amounts until Maine adopts
-- its next rule.
--
-- Migration 033 took Maine's $1,183 heating and $646 non-heat allowances from SNAP Rule #248P,
-- which DHHS lists as proposed (posted September 30, 2026; comments to November 2, 2026) and not as
-- adopted. Maine adopts these figures by rule, as it adopted the FY2026 amounts in Rule #244
-- (adopted May 13, 2026, retroactive to October 1, 2025). Until the next rule is adopted, the
-- period from October 1, 2026 holds the adopted FY2026 amounts, $1,096 and $598, and the page says
-- the current year's amount is not confirmed.

WITH replaced_figure (jurisdiction_code, param_key, dimension, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('me', 'hcsua_cents', 'default', '[2026-10-01, 2027-10-01)', 109600, 'Maine DHHS SNAP Rule #244, adopted May 13, 2026, retroactive to October 1, 2025; 10-144 CMR ch. 301 s. 999-3 Chart 8 (columns Max Shelter, FSUA, NHUA, PhUA, Homeless), as reprinted in the next proposed rule; held until Maine adopts its next rule', 'FFY 2026 10/1/25 - 9/30/26 $744 $1,096 $598 $114 $198.99', 'https://www.maine.gov/dhhs/sites/maine.gov.dhhs/files/rule-2026-09/SNAP%20248%20Rule%20Pages%20(TC).pdf', '2026-12-26', '95a5d4f79236d21a4ee8f466b1f01c405d50440eb2bb9df36d24daeb0ad8d853'),
    ('me', 'lua_cents', 'default', '[2026-10-01, 2027-10-01)', 59800, 'Maine DHHS SNAP Rule #244, adopted May 13, 2026, retroactive to October 1, 2025; 10-144 CMR ch. 301 s. 999-3 Chart 8 (columns Max Shelter, FSUA, NHUA, PhUA, Homeless), as reprinted in the next proposed rule; held until Maine adopts its next rule', 'FFY 2026 10/1/25 - 9/30/26 $744 $1,096 $598 $114 $198.99', 'https://www.maine.gov/dhhs/sites/maine.gov.dhhs/files/rule-2026-09/SNAP%20248%20Rule%20Pages%20(TC).pdf', '2026-12-26', '95a5d4f79236d21a4ee8f466b1f01c405d50440eb2bb9df36d24daeb0ad8d853')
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
JOIN replaced_figure f ON f.jurisdiction_code = d.jurisdiction_code AND f.param_key = d.param_key AND f.dimension = d.dimension;

-- The Navigator held a federal ("us") heating and cooling allowance of $464 for FY2026 and FY2027,
-- quoted from the Texas Works Handbook. No federal amount exists: each state agency sets its own
-- (7 CFR 273.9(d)(6)(iii)), and Guam, Hawaii and the Virgin Islands have none (USDA FNS FY 2026
-- SUA table: 0). Those rows are ended, so no jurisdiction can fall back to a Texas amount.
WITH retired_figure (jurisdiction_code, param_key, dimension, effective_period) AS (VALUES
    ('us', 'hcsua_cents', 'default', '[2025-10-01, 2026-10-01)'),
    ('us', 'hcsua_cents', 'default', '[2026-10-01, 2027-10-01)')
)
UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
FROM retired_figure r
WHERE p.jurisdiction_code = r.jurisdiction_code AND p.param_key = r.param_key AND p.dimension = r.dimension
  AND p.effective_period = r.effective_period::daterange AND upper_inf(p.recorded_period);
