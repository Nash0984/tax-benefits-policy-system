-- 044: Philadelphia LOOP income limits for tax year 2025.
-- The 2025 rows for households of 1 to 8 held the tax year 2026 limits ($103,050 for one person). The
-- city's 2025 LOOP flyer (version 20250630) prints the 2025 limits ($100,300 for one person). Sizes 9
-- and 10 keep their rows: the 2025 flyer and application stop at a household of 8.

WITH replaced_figure (jurisdiction_code, param_key, dimension, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:1', '[2025-01-01, 2026-01-01)', 10030000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '1 person | $100,300', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', '064ed8046bf7065c2bfc00d3b7cc8f720111e938ef40b0a4487f39d043dc8cf9'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:2', '[2025-01-01, 2026-01-01)', 11460000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '2 people | $114,600', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', 'eb745e2fcadf6746b9b89d8cc4ba3685e8aeb5feb25772c2dc6d2461d61dd0ac'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:3', '[2025-01-01, 2026-01-01)', 12895000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '3 people | $128,950', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', 'efca2e735ac44ee8e2450aac2b42c2706f6d3de36b223174c8765fea38db9b79'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:4', '[2025-01-01, 2026-01-01)', 14325000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '4 people | $143,250', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', 'e12a15989ac2274e2211b3bf45ea0c45ea379681134507bc76223e79c7040405'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:5', '[2025-01-01, 2026-01-01)', 15475000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '5 people | $154,750', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', 'b5340a5f0b88e765e08dea0262c52c7a09f6b69d5652fc504ec611fe9ffa3831'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:6', '[2025-01-01, 2026-01-01)', 16620000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '6 people | $166,200', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', 'eaaf6bce1d64283cdebc1c3658324988967f92a91a4beadf7ead369713982700'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:7', '[2025-01-01, 2026-01-01)', 17765000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '7 people | $177,650', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', '61a4304fae05de2e77ccd6613a9116c93cdba7f344fcfbf592b5f26f8c5d1cc3'),
    ('phl', 'phl_loop_income_limit_cents', 'hh_size:8', '[2025-01-01, 2026-01-01)', 18910000, 'City of Philadelphia Dept. of Revenue, LOOP flyer 2025 (Version 20250630), Income Requirements table', '8 people | $189,100', 'https://www.phila.gov/media/20250630093532/UPDATED-Longtime-Owner-Occupants-Program-2025-LOOP-flyer.pdf', '2026-12-26', 'add36e0a0a1a59a7e1073766dec323ba291a97268e3abad95bf83a7e9f22abdc')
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
