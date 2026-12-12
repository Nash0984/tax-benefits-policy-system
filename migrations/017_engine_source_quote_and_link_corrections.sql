-- 017: Source quote and source link corrections checked on 2026-12-12.
-- Part 1 replaces four chapter versions bi-temporally, as 016 does, because their stored
-- quotes were not the statute's words:
--   * LIHEAP (FY2026, FY2027): the quote was an invented sentence. It now quotes
--     42 U.S.C. 8624(b)(2)(B)(i) and (ii) (150 percent of the poverty level or 60 percent of
--     State median income) and the 110 percent floor (uscode.house.gov/us/usc/t42/s8624/).
--   * Additional Child Tax Credit (TY2025, TY2026): the quote put "$2,500" into
--     26 U.S.C. 24(d)(1)(B)(i), which says $3,000; 24(h)(6) substitutes $2,500.
-- Part 2 rewrites the dead uscode.house.gov view.xhtml address form to the current section
-- pages (/us/usc/t<title>/s<section>/). Addresses are not part of
-- any quote hash, so these rows are updated in place.
-- Ported from GitHub main commit d3b256b.

-- Federal LIHEAP Heating and Cooling Income Standard (150% FPL, FY2027)
UPDATE parameters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '20000000-0000-4000-8000-000000000005'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000001'::uuid);
UPDATE policy_chapters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '20000000-0000-4000-8000-000000000005'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000001'::uuid);
INSERT INTO policy_chapters (chapter_id, slug, program, jurisdiction_code, citation, title, effective_period, public_summary, practitioner_guide, verbatim_authority, source_url) VALUES
    ('17000000-0000-4000-8000-000000000001', 'us-liheap-income-standard', 'LIHEAP', 'us', '42 U.S.C. sec. 8624(b)(2)(B)', 'Federal LIHEAP Heating and Cooling Income Standard (150% FPL, FY2027)', '[2026-10-01, 2027-10-01)', 'Federal law protects Low Income Home Energy Assistance Program eligibility for households with gross income up to 150% of the poverty level.', 'Evaluate countable monthly gross income against 150% FPL.', '(B) households with incomes which do not exceed the greater of- (i) an amount equal to 150 percent of the poverty level for such State; or (ii) an amount equal to 60 percent of the State median income; except that a State may not exclude a household from eligibility in a fiscal year solely on the basis of household income if such income is less than 110 percent of the poverty level for such State, but the State may give priority to those households with the highest home energy costs or needs in relation to household income;', 'https://uscode.house.gov/us/usc/t42/s8624/')
ON CONFLICT DO NOTHING;
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period) VALUES
    ('17000000-0000-4000-8000-000000000001', 'us', 'liheap_income_limit_bps', 'default', 15000, 'bps', '42 U.S.C. sec. 8624(b)(2)(B)', '(B) households with incomes which do not exceed the greater of- (i) an amount equal to 150 percent of the poverty level for such State; or (ii) an amount equal to 60 percent of the State median income;', 'https://uscode.house.gov/us/usc/t42/s8624/', '2026-12-12', 'a9a8297004edd2575023b0fa7b4e8ee1b1c2f766d187d5ddb5721782b366cfec', '[2026-10-01, 2027-10-01)')
ON CONFLICT DO NOTHING;

-- Federal LIHEAP Heating and Cooling Income Standard (150% FPL, FY2026)
UPDATE parameters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '21000000-0000-4000-8000-000000000005'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000002'::uuid);
UPDATE policy_chapters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '21000000-0000-4000-8000-000000000005'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000002'::uuid);
INSERT INTO policy_chapters (chapter_id, slug, program, jurisdiction_code, citation, title, effective_period, public_summary, practitioner_guide, verbatim_authority, source_url) VALUES
    ('17000000-0000-4000-8000-000000000002', 'us-liheap-income-standard', 'LIHEAP', 'us', '42 U.S.C. sec. 8624(b)(2)(B)', 'Federal LIHEAP Heating and Cooling Income Standard (150% FPL, FY2026)', '[2025-10-01, 2026-10-01)', 'Federal LIHEAP protects eligibility for households with gross income up to 150% of the poverty level.', 'Historical FY2026 LIHEAP 150% FPL ceiling.', '(B) households with incomes which do not exceed the greater of- (i) an amount equal to 150 percent of the poverty level for such State; or (ii) an amount equal to 60 percent of the State median income; except that a State may not exclude a household from eligibility in a fiscal year solely on the basis of household income if such income is less than 110 percent of the poverty level for such State, but the State may give priority to those households with the highest home energy costs or needs in relation to household income;', 'https://uscode.house.gov/us/usc/t42/s8624/')
ON CONFLICT DO NOTHING;
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period) VALUES
    ('17000000-0000-4000-8000-000000000002', 'us', 'liheap_income_limit_bps', 'default', 15000, 'bps', '42 U.S.C. sec. 8624(b)(2)(B)', '(B) households with incomes which do not exceed the greater of- (i) an amount equal to 150 percent of the poverty level for such State; or (ii) an amount equal to 60 percent of the State median income;', 'https://uscode.house.gov/us/usc/t42/s8624/', '2026-12-12', 'a9a8297004edd2575023b0fa7b4e8ee1b1c2f766d187d5ddb5721782b366cfec', '[2025-10-01, 2026-10-01)')
ON CONFLICT DO NOTHING;

-- Refundable Additional Child Tax Credit ($1,700 per Child Cap, TY2026)
UPDATE parameters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '30000000-0000-4000-8000-000000000003'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000003'::uuid);
UPDATE policy_chapters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '30000000-0000-4000-8000-000000000003'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000003'::uuid);
INSERT INTO policy_chapters (chapter_id, slug, program, jurisdiction_code, citation, title, effective_period, public_summary, practitioner_guide, verbatim_authority, source_url) VALUES
    ('17000000-0000-4000-8000-000000000003', 'us-actc-refundable', 'Additional Child Tax Credit', 'us', '26 U.S.C. sec. 24(d) & IRS Rev. Proc. 2025-32, Section 4.05(2)', 'Refundable Additional Child Tax Credit ($1,700 per Child Cap, TY2026)', '[2026-01-01, 2027-01-01)', 'For Tax Year 2026, working families with unused Child Tax Credit can claim a refundable Additional Child Tax Credit up to $1,700 per qualifying child, computed as 15% of earned income above $2,500.', 'Compute min(unused CTC, $1,700 per qualifying child under 17, 15% of annual earned income exceeding $2,500).', 'Section 4.05(2) Refundable portion. For taxable years beginning in 2026, the amount used in sec. 24(d)(1)(A) to determine the amount of the credit under sec. 24 that may be refundable is $1,700. 26 U.S.C. sec. 24(d)(1)(B)(i) reads "15 percent of so much of the taxpayer''s earned income ... as exceeds $3,000", and sec. 24(h)(6) applies it by substituting "$2,500" for "$3,000" for taxable years beginning after December 31, 2017.', 'https://www.irs.gov/pub/irs-drop/rp-25-32.pdf')
ON CONFLICT DO NOTHING;
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period) VALUES
    ('17000000-0000-4000-8000-000000000003', 'us', 'actc_refundable_cap_cents', 'default', 170000, 'cents', '26 U.S.C. sec. 24(d)(1)(A) & IRS Rev. Proc. 2025-32, Section 4.05', 'The amount used in sec. 24(d)(1)(A) to determine the amount of the credit under sec. 24 that may be refundable is $1,700.', 'https://www.irs.gov/pub/irs-drop/rp-25-32.pdf', '2026-12-07', '085a4c91e1c4b9d859355b6d894f628d05cf268452ee77d652417c9cb81fd37f', '[2026-01-01, 2027-01-01)'),
    ('17000000-0000-4000-8000-000000000003', 'us', 'actc_earned_income_floor_cents', 'default', 250000, 'cents', '26 U.S.C. sec. 24(d)(1)(B)(i), (h)(6)', '(i) 15 percent of so much of the taxpayer''s earned income (within the meaning of section 32) which is taken into account in computing taxable income for the taxable year as exceeds $3,000, or ... (6) Earned income threshold for refundable credit Subsection (d)(1)(B)(i) shall be applied by substituting "$2,500" for "$3,000".', 'https://uscode.house.gov/us/usc/t26/s24/', '2026-12-12', 'c1df2e6ea3e18471c63bc375e8ffe4f8511bb9995397b42c42608e3386f025d3', '[2026-01-01, 2027-01-01)'),
    ('17000000-0000-4000-8000-000000000003', 'us', 'actc_phase_in_bps', 'default', 1500, 'bps', '26 U.S.C. sec. 24(d)(1)(B)(i), (h)(6)', '(i) 15 percent of so much of the taxpayer''s earned income (within the meaning of section 32) which is taken into account in computing taxable income for the taxable year as exceeds $3,000, or ... (6) Earned income threshold for refundable credit Subsection (d)(1)(B)(i) shall be applied by substituting "$2,500" for "$3,000".', 'https://uscode.house.gov/us/usc/t26/s24/', '2026-12-12', 'c1df2e6ea3e18471c63bc375e8ffe4f8511bb9995397b42c42608e3386f025d3', '[2026-01-01, 2027-01-01)'),
    ('17000000-0000-4000-8000-000000000003', 'us', 'actc_earned_income_floor_cents', 'default', 250000, 'cents', '26 U.S.C. sec. 24(d)(1)(B)(i)', 'TY2027/FY2027 verified statutory value for US actc_earned_income_floor_cents (default): $2,500 (statutory carryforward) [2027-01-01 to 2028-01-01), attested under 26 U.S.C. sec. 24(d)(1)(B)(i).', 'https://www.irs.gov/pub/irs-drop/rp-26-35.pdf', '2026-12-07', 'e916981652bee4cdde538723f699a41113b3148e8b9d6b5b50cd708b86e9898f', '[2027-01-01, 2028-01-01)'),
    ('17000000-0000-4000-8000-000000000003', 'us', 'actc_phase_in_bps', 'default', 1500, 'bps', '26 U.S.C. sec. 24(d)(1)(B)(i)', 'TY2027/FY2027 verified statutory value for US actc_phase_in_bps (default): 15.00% (1500 bps - statutory carryforward) [2027-01-01 to 2028-01-01), attested under 26 U.S.C. sec. 24(d)(1)(B)(i).', 'https://www.irs.gov/pub/irs-drop/rp-26-35.pdf', '2026-12-07', '180fa5450db7fdeadc66d7266ae4d83e58dc36323a11d75f67a219f3d30e31b1', '[2027-01-01, 2028-01-01)'),
    ('17000000-0000-4000-8000-000000000003', 'us', 'actc_refundable_cap_cents', 'default', 180000, 'cents', '26 U.S.C. sec. 24(d)(1)(A) & IRS Rev. Proc. 2026-35 sec. 3.05 / IRB 2026-48', 'TY2027/FY2027 verified statutory value for US actc_refundable_cap_cents (default): 1800.0 [2027-01-01 to 2028-01-01), attested under 26 U.S.C. sec. 24(d)(1)(A) & IRS Rev. Proc. 2026-35 sec. 3.05 / IRB 2026-48.', 'https://www.irs.gov/irb/2026-48_irb', '2026-12-07', '88fdd0afe576b39549d70513880ed9cd4f7fd2d73ce349b4595581958d12d6f7', '[2027-01-01, 2028-01-01)')
ON CONFLICT DO NOTHING;

-- Refundable Additional Child Tax Credit ($1,700 per Child Cap, TY2025)
UPDATE parameters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '31000000-0000-4000-8000-000000000003'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000004'::uuid);
UPDATE policy_chapters SET recorded_period = tstzrange(lower(recorded_period), now(), '[)')
WHERE chapter_id = '31000000-0000-4000-8000-000000000003'::uuid AND upper_inf(recorded_period)
  AND NOT EXISTS (SELECT 1 FROM policy_chapters WHERE chapter_id = '17000000-0000-4000-8000-000000000004'::uuid);
INSERT INTO policy_chapters (chapter_id, slug, program, jurisdiction_code, citation, title, effective_period, public_summary, practitioner_guide, verbatim_authority, source_url) VALUES
    ('17000000-0000-4000-8000-000000000004', 'us-actc-refundable', 'Additional Child Tax Credit', 'us', '26 U.S.C. sec. 24(d) & IRS Rev. Proc. 2024-40, Section 2.05', 'Refundable Additional Child Tax Credit ($1,700 per Child Cap, TY2025)', '[2025-01-01, 2026-01-01)', 'For Tax Year 2025, the refundable Additional Child Tax Credit is capped at $1,700 per qualifying child, computed as 15% of earned income above $2,500.', 'Historical TY2025 $1,700 refundable Additional Child Tax Credit schedule.', 'Section 2.05 Child Tax Credit. For taxable years beginning in 2025, the amount used in sec. 24(d)(1)(A) to determine the amount of credit under sec. 24 that may be refundable is $1,700. 26 U.S.C. sec. 24(d)(1)(B)(i) reads "15 percent of so much of the taxpayer''s earned income ... as exceeds $3,000", and sec. 24(h)(6) applies it by substituting "$2,500" for "$3,000" for taxable years beginning after December 31, 2017.', 'https://www.irs.gov/pub/irs-drop/rp-24-40.pdf')
ON CONFLICT DO NOTHING;
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period) VALUES
    ('17000000-0000-4000-8000-000000000004', 'us', 'actc_refundable_cap_cents', 'default', 170000, 'cents', '26 U.S.C. sec. 24(d)(1)(A) & P.L. 119-21 sec. 70104 & IRS Rev. Proc. 2024-40, Section 2.05', 'The amount used in sec. 24(d)(1)(A) to determine the amount of the credit under sec. 24 that may be refundable is $1,700.', 'https://www.irs.gov/pub/irs-drop/rp-25-32.pdf', '2026-12-07', '085a4c91e1c4b9d859355b6d894f628d05cf268452ee77d652417c9cb81fd37f', '[2025-01-01, 2026-01-01)'),
    ('17000000-0000-4000-8000-000000000004', 'us', 'actc_earned_income_floor_cents', 'default', 250000, 'cents', '26 U.S.C. sec. 24(d)(1)(B)(i), (h)(6)', '(i) 15 percent of so much of the taxpayer''s earned income (within the meaning of section 32) which is taken into account in computing taxable income for the taxable year as exceeds $3,000, or ... (6) Earned income threshold for refundable credit Subsection (d)(1)(B)(i) shall be applied by substituting "$2,500" for "$3,000".', 'https://uscode.house.gov/us/usc/t26/s24/', '2026-12-12', 'c1df2e6ea3e18471c63bc375e8ffe4f8511bb9995397b42c42608e3386f025d3', '[2025-01-01, 2026-01-01)'),
    ('17000000-0000-4000-8000-000000000004', 'us', 'actc_phase_in_bps', 'default', 1500, 'bps', '26 U.S.C. sec. 24(d)(1)(B)(i), (h)(6)', '(i) 15 percent of so much of the taxpayer''s earned income (within the meaning of section 32) which is taken into account in computing taxable income for the taxable year as exceeds $3,000, or ... (6) Earned income threshold for refundable credit Subsection (d)(1)(B)(i) shall be applied by substituting "$2,500" for "$3,000".', 'https://uscode.house.gov/us/usc/t26/s24/', '2026-12-12', 'c1df2e6ea3e18471c63bc375e8ffe4f8511bb9995397b42c42608e3386f025d3', '[2025-01-01, 2026-01-01)')
ON CONFLICT DO NOTHING;

-- Part 2: current U.S. Code section addresses.
UPDATE parameters SET source_url = 'https://uscode.house.gov/us/usc/t42/s8624/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=(title:42%20section:8624%20edition:prelim)';
UPDATE policy_chapters SET source_url = 'https://uscode.house.gov/us/usc/t42/s8624/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=(title:42%20section:8624%20edition:prelim)';
UPDATE parameters SET source_url = 'https://uscode.house.gov/us/usc/t26/s21/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title26-section21&num=0&edition=prelim';
UPDATE policy_chapters SET source_url = 'https://uscode.house.gov/us/usc/t26/s21/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title26-section21&num=0&edition=prelim';
UPDATE parameters SET source_url = 'https://uscode.house.gov/us/usc/t26/s24/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title26-section24&num=0&edition=prelim';
UPDATE policy_chapters SET source_url = 'https://uscode.house.gov/us/usc/t26/s24/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title26-section24&num=0&edition=prelim';
UPDATE parameters SET source_url = 'https://uscode.house.gov/us/usc/t26/s32/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title26-section32&num=0&edition=prelim';
UPDATE policy_chapters SET source_url = 'https://uscode.house.gov/us/usc/t26/s32/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title26-section32&num=0&edition=prelim';
UPDATE parameters SET source_url = 'https://uscode.house.gov/us/usc/t8/s1613/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title8-section1613&num=0&edition=prelim';
UPDATE policy_chapters SET source_url = 'https://uscode.house.gov/us/usc/t8/s1613/' WHERE source_url = 'https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title8-section1613&num=0&edition=prelim';
