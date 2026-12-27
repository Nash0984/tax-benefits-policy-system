-- 050: Pennsylvania SNAP uses the state manual's 4.0 weekly conversion factor.
-- Biweekly income is first reduced to a weekly amount, so its direct monthly factor is 2.0.
-- The federal 4.3 / 2.15 default applies when no state standard controls.

WITH source (
    chapter_id, slug, program, jurisdiction_code, citation, title, effective_period,
    public_summary, practitioner_guide, verbatim_authority, source_url
) AS (VALUES (
    '91787344-d913-509d-8aa5-eedf712fa18c'::uuid,
    'pa-snap-pay-conversion',
    'SNAP',
    'pa',
    'PA DHS SNAP Handbook secs. 567.2 & 567.22; 7 CFR sec. 273.10(c)(2)(i), (iii)',
    'Pennsylvania SNAP Pay Conversion (FY2027)',
    '[2026-10-01, 2027-10-01)',
    'Pennsylvania converts weekly SNAP income by 4.0 and biweekly income by first converting it to a weekly amount; semimonthly and monthly income are counted on a monthly basis.',
    'For weekly pay, multiply by 4.0. For biweekly pay, divide by two and multiply by 4.0 (monthly factor 2.0). Do not convert semimonthly pay to a weekly amount; count two scheduled checks per month. Count monthly pay once.',
    'The CAO must convert income and expenses to a monthly amount if the income is received or the expense is billed either weekly or biweekly and is expected to continue for the whole month. Use the 4.0 multiplier to compute the monthly amount. ... The CAO must reduce amounts received every two weeks (biweekly) to a weekly amount before making the 4.0 conversion. ... The CAO must not change income received or expenses billed twice each month (semimonthly) to a weekly amount.',
    'http://services.dpw.state.pa.us/oimpolicymanuals/snap/567_Prospective_Budgeting/567_2_At_Application.htm#567.22_Converting_Income_and_Expenses'
))
INSERT INTO policy_chapters (
    chapter_id, slug, program, jurisdiction_code, citation, title, effective_period,
    public_summary, practitioner_guide, verbatim_authority, source_url
)
SELECT
    s.chapter_id, s.slug, s.program, s.jurisdiction_code, s.citation, s.title,
    s.effective_period::daterange, s.public_summary, s.practitioner_guide,
    s.verbatim_authority, s.source_url
FROM source s
WHERE NOT EXISTS (
    SELECT 1
    FROM policy_chapters existing
    WHERE existing.chapter_id = s.chapter_id
      AND existing.slug = s.slug
      AND existing.program = s.program
      AND existing.jurisdiction_code = s.jurisdiction_code
      AND existing.citation = s.citation
      AND existing.title = s.title
      AND existing.effective_period = s.effective_period::daterange
      AND existing.public_summary = s.public_summary
      AND existing.practitioner_guide = s.practitioner_guide
      AND existing.verbatim_authority = s.verbatim_authority
      AND existing.source_url = s.source_url
      AND upper_inf(existing.recorded_period)
);

WITH factors (
    frequency, value_int, citation, source_quote, source_url,
    checked_date, quote_sha256, effective_period
) AS (VALUES
    (
        'weekly', 4000000,
        'PA DHS SNAP Handbook sec. 567.22; 7 CFR sec. 273.10(c)(2)(i)',
        'The CAO must convert income and expenses to a monthly amount if the income is received or the expense is billed either weekly or biweekly and is expected to continue for the whole month. Use the 4.0 multiplier to compute the monthly amount.',
        'http://services.dpw.state.pa.us/oimpolicymanuals/snap/567_Prospective_Budgeting/567_2_At_Application.htm#567.22_Converting_Income_and_Expenses',
        '2026-12-27', '72a0afcfaddf53a8468be666f11c3b4d248cb23eb868a520d4567f455197c3c9',
        '[2026-10-01, 2027-10-01)'
    ),
    (
        'biweekly', 2000000,
        'PA DHS SNAP Handbook sec. 567.22; 7 CFR sec. 273.10(c)(2)(i)',
        'The CAO must reduce amounts received every two weeks (biweekly) to a weekly amount before making the 4.0 conversion. [Derived monthly factor: 4.0 divided by 2 = 2.0.]',
        'http://services.dpw.state.pa.us/oimpolicymanuals/snap/567_Prospective_Budgeting/567_2_At_Application.htm#567.22_Converting_Income_and_Expenses',
        '2026-12-27', '9b7b3c536cb34660dbcd32e727f6fa9906e6fb1a3fad7982d4549fb0583f6b8f',
        '[2026-10-01, 2027-10-01)'
    ),
    (
        'semimonthly', 2000000,
        'PA DHS SNAP Handbook sec. 567.22; 7 CFR sec. 273.10(c)(2)(iii)',
        'The CAO must not change income received or expenses billed twice each month (semimonthly) to a weekly amount. [Two scheduled pay periods per month give a direct monthly factor of 2.0.]',
        'http://services.dpw.state.pa.us/oimpolicymanuals/snap/567_Prospective_Budgeting/567_2_At_Application.htm#567.22_Converting_Income_and_Expenses',
        '2026-12-27', '6c411f7084448c02128d2ab0dd51ed03cc1600fb107167d66c02c9feb77ce471',
        '[2026-10-01, 2027-10-01)'
    ),
    (
        'monthly', 1000000,
        'PA DHS SNAP Handbook sec. 567.2',
        'The CAO must count all payments, benefits, and income received monthly. [One scheduled pay period per month gives a direct monthly factor of 1.0.]',
        'http://services.dpw.state.pa.us/oimpolicymanuals/snap/567_Prospective_Budgeting/567_2_At_Application.htm',
        '2026-12-27', 'ef3715243ef06bd049d9d413cf540aace53dc9050eef4b79d473cfd8084ccbd3',
        '[2026-10-01, 2027-10-01)'
    )
)
INSERT INTO parameters (
    chapter_id, jurisdiction_code, param_key, dimension, value_int, unit,
    citation, source_quote, source_url, checked_date, quote_sha256, effective_period, agency_id
)
SELECT
    '91787344-d913-509d-8aa5-eedf712fa18c'::uuid,
    'pa',
    'snap_pay_conversion_ppm',
    f.frequency,
    f.value_int,
    'ppm',
    f.citation,
    f.source_quote,
    f.source_url,
    f.checked_date::date,
    f.quote_sha256,
    f.effective_period::daterange,
    'public_baseline'
FROM factors f
WHERE NOT EXISTS (
    SELECT 1
    FROM parameters existing
    WHERE existing.chapter_id = '91787344-d913-509d-8aa5-eedf712fa18c'::uuid
      AND existing.jurisdiction_code = 'pa'
      AND existing.param_key = 'snap_pay_conversion_ppm'
      AND existing.dimension = f.frequency
      AND existing.value_int = f.value_int
      AND existing.unit = 'ppm'
      AND existing.citation = f.citation
      AND existing.source_quote = f.source_quote
      AND existing.source_url = f.source_url
      AND existing.checked_date = f.checked_date::date
      AND existing.quote_sha256 = f.quote_sha256
      AND existing.effective_period = f.effective_period::daterange
      AND existing.agency_id = 'public_baseline'
      AND upper_inf(existing.recorded_period)
);
