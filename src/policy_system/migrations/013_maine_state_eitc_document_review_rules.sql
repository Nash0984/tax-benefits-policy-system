-- Maine state earned income credit scanner rule, sourced from the Maine statute.
-- Candidates remain review prompts; uploads and extracted facts are never stored.

BEGIN;

INSERT INTO document_verification_rules (
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
) VALUES
(
    '80000000-0000-4000-8000-000000000101',
    'me-state-eitc-federal-credit-basis',
    'State Earned Income Tax Credit', 'me', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"Maine measures its earned income credit from the filer''s federal earned income credit for the same tax year, so the federal return and its W-2 and 1099 records are the review starting point. A scan cannot verify income, residency or eligibility for either credit.","no_match_summary":"No tax document was recognized. This does not establish that income records are unavailable or that the Maine credit may not be claimed.","source_scope":"Statute only. Maine Revenue Services forms and instructions may require further attachments that are not encoded here."}',
    '36 M.R.S. § 5219-S(1-A)',
    'For tax years beginning on or after January 1, 2022, a resident individual who is an eligible individual is allowed a credit against the tax otherwise due under this Part in the amount of 50% of the federal earned income credit for the same taxable year for a resident eligible individual who does not have a qualifying child and 25% of the federal earned income credit for the same taxable year for all other resident eligible individuals.',
    'https://legislature.maine.gov/statutes/36/title36sec5219-S.html',
    '2026-12-05'
)
ON CONFLICT (rule_id) DO NOTHING;

COMMIT;
