-- 031: District of Columbia Medicaid limit for parents and caretaker relatives from January 1, 2026, checked on 2026-12-25.
-- The Navigator held 221% of poverty for January 1, 2025 to September 30, 2028. DC DHCF Medicaid Director
-- Letter MDL 25-02 lowered the limit for parents and caretaker relatives, and for childless adults, to 138%
-- (133% plus the 5% disregard) on January 1, 2026; the adult figure already changed on that date. The row is
-- split: January 1, 2026 to September 30, 2028 takes 138% with the letter's words, and 2025 keeps 221% as it was.
-- The chapter text that still named 221% and 215% for every date now gives each limit with its dates.
-- Running the file twice changes nothing.

WITH split_period (jurisdiction_code, param_key, dimension, old_period, first_period, second_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('dc', 'medicaid_parent_caretaker_magi_bps', 'default', '[2025-01-01, 2028-10-01)', '[2026-01-01, 2028-10-01)', '[2025-01-01, 2026-01-01)', 13800, 'DC DHCF Medicaid Director Letter MDL 25-02, D.C. Medicaid Income Eligibility Changes Effective January 1, 2026', 'Effective January 1, 2026, the income limits for PCRs and Childless Adults will be reduced to 138% of the Federal Poverty Limit (FPL).', 'https://dhcf.dc.gov/sites/default/files/dc/sites/dhcf/publication/attachments/MDL_25-02-Medicaid_PCR_and_CA_Income_Change_Eff_01_01_26_1.pdf', '2026-12-25', '153136a1c63069c491aeed975f43b39054d616dc2eab5676e35b4249295c6fcb')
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

UPDATE policy_chapters SET public_summary = 'District of Columbia Medicaid covers infants under age 1, children ages 1 to 18 and pregnant individuals up to 324% FPL. Through December 31, 2025, it covered parents and caretaker relatives up to 221% FPL and other adults up to 215% FPL. From January 1, 2026, both groups are covered up to 138% FPL, and adults above that may qualify for the Healthy DC Plan.' WHERE chapter_id = '8b8f37e7-0697-512a-a167-02a22d3b6435';
