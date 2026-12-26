-- 047: Nevada Medicaid limit for pregnant individuals, by period, checked on 2026-12-26.
-- The Navigator held 165% of poverty for January 1, 2025 to September 30, 2028. That was Nevada's
-- limit before 2024. State plan amendment NV-23-0030 raised it to 185% from January 1, 2024, and
-- NV-25-0006 raised it to 200% from July 1, 2025. Like every limit in this series the figure includes
-- the 5-point MAGI disregard, so the rows hold 190% and 205%, the numbers on the agency's own chart.
-- Running the file twice changes nothing.

WITH yearly_figure (jurisdiction_code, param_key, dimension, old_period, effective_period, value_int, citation, source_quote, source_url, checked_date, quote_sha256) AS (VALUES
    ('nv', 'medicaid_pregnant_magi_bps', 'default', '[2025-01-01, 2028-10-01)', '[2025-01-01, 2025-07-01)', 19000, 'Nevada DWSS Medical Assistance Manual Appendix A (MTL 06/25), aid code CH; SPA NV-23-0030 set 185% FPL from January 1, 2024, and the chart adds the 5-point MAGI disregard', 'Pregnant Women < 190% FPL', 'https://dwss.nv.gov/uploadedFiles/dwssnvgov/content/Medical/Appendix%20A%20MAGI%20Income%20Charts.pdf', '2026-12-26', '50857d44ac0ca403f1ab3094d6ab802b132825344021c6b6bfd05ec2c9b063fd'),
    ('nv', 'medicaid_pregnant_magi_bps', 'default', '[2025-01-01, 2028-10-01)', '[2025-07-01, 2028-10-01)', 20500, 'Nevada DWSS Medical Assistance Manual Appendix A (MTL 06/25), aid code CH4; SPA NV-25-0006 set 200% FPL from July 1, 2025, and the chart adds the 5-point MAGI disregard', 'CH4 Expanded Pregnant Women Pregnant Women < 205% FPL', 'https://dwss.nv.gov/uploadedFiles/dwssnvgov/content/Medical/Appendix%20A%20MAGI%20Income%20Charts.pdf', '2026-12-26', 'e8db48d0d43b478266d6b0b4aeced04b8f2ce3cc246af60a6f3f31dabc5cd609')
),
closed AS (
    UPDATE parameters p SET recorded_period = tstzrange(lower(p.recorded_period), now(), '[)')
    FROM (SELECT DISTINCT jurisdiction_code, param_key, dimension, old_period FROM yearly_figure) y
    WHERE p.jurisdiction_code = y.jurisdiction_code AND p.param_key = y.param_key AND p.dimension = y.dimension
      AND p.effective_period = y.old_period::daterange AND upper_inf(p.recorded_period)
    RETURNING p.chapter_id, p.jurisdiction_code, p.param_key, p.dimension, p.unit, p.effective_period, p.agency_id
)
INSERT INTO parameters (chapter_id, jurisdiction_code, param_key, dimension, value_int, unit, citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id)
SELECT d.chapter_id, d.jurisdiction_code, d.param_key, d.dimension, f.value_int, d.unit, f.citation, f.source_quote, f.source_url, f.checked_date::date, f.quote_sha256, f.effective_period::daterange, d.agency_id
FROM closed d
JOIN yearly_figure f ON f.jurisdiction_code = d.jurisdiction_code AND f.param_key = d.param_key AND f.dimension = d.dimension
  AND f.old_period::daterange = d.effective_period;

UPDATE policy_chapters SET public_summary = 'Nevada Medicaid covers infants 0-1 up to 165% FPL, children 1-5 up to 165% FPL, children 6-18 up to 138% FPL, parents/caretakers up to 138% FPL, and expansion adults at 138% FPL. Pregnant individuals are covered up to 190% FPL through June 30, 2025 and up to 205% FPL from July 1, 2025.' WHERE chapter_id = '91e5873c-5bbb-5595-a251-a9d2eaf9aa92';

UPDATE policy_chapters SET verbatim_authority = 'CMS National Medicaid and CHIP Eligibility Levels (Nevada, incl. 5% FPL MAGI disregard): infants 0-1 = 165% FPL, children 1-5 = 165% FPL, children 6-18 = 138% FPL, parents/caretakers = 138% FPL, adult group = 138% FPL. Nevada DWSS Medical Assistance Manual Appendix A (MTL 06/25): "Pregnant Women < 190% FPL" (aid code CH); "CH4 Expanded Pregnant Women Pregnant Women < 205% FPL".' WHERE chapter_id = '91e5873c-5bbb-5595-a251-a9d2eaf9aa92';
