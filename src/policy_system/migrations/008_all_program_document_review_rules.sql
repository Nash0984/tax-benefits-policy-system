-- Source-backed scanner rules for active programs absent from migration 007.
-- Candidates remain review prompts; uploads and extracted facts are never stored.

BEGIN;

INSERT INTO document_verification_rules (
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
) VALUES
(
    '80000000-0000-4000-8000-000000000001',
    'dc-state-eitc-return-record',
    'State Earned Income Tax Credit', 'dc', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"The District directs filers to claim this credit on Form D-40 and follow that return''s instructions. A recognized tax document is only a review prompt; this scan cannot verify federal-credit eligibility, earned income, or the amount claimed.","no_match_summary":"No tax document was recognized. This does not establish that a required filing record is missing or that the taxpayer is ineligible.","source_scope":"The cited page gives the return path, not a separate attachment checklist. Use current D-40 instructions and retain underlying records."}',
    'D.C. EITC official filing guidance',
    'To claim the DC EITC, file a DC Individual Income Tax Return (Form D-40) and follow the instructions for the credit.',
    'https://otr.cfo.dc.gov/page/dc-eitc',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000002',
    'nm-state-eitc-income-record',
    'State Earned Income Tax Credit', 'nm', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"New Mexico guidance identifies income-source records such as W-2 and 1099 forms and directs filers to Form PIT-1 instructions for credit-specific attachments. A scan cannot verify income or decide which supporting schedule is required.","no_match_summary":"No tax document was recognized. This does not establish that income records are unavailable or that a credit may not be claimed.","source_scope":"General New Mexico income-tax guidance; any additional schedules or attachments depend on the current return and credit instructions."}',
    'New Mexico personal income tax filing guidance',
    'You will need the financial documents sent to you from your income sources, for example W-2’s, 1099’s etc. to support your income and any withholding.',
    'https://www.tax.newmexico.gov/individuals/personal-income-tax-information-overview/',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000003',
    'ny-state-eitc-self-employment-records',
    'State Earned Income Tax Credit', 'ny', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["business_income_record","tax_document"],"candidate_fields":[],"review_summary":"For self-employed New York EITC claimants, state guidance says to maintain daily business income and expense records and supporting documents. A recognized record is only a review prompt; the reviewer must compare it with the original and the current return instructions.","no_match_summary":"No business or tax record was recognized. This does not show that records are missing; the published requirement applies to self-employed claimants and records must be produced when requested.","source_scope":"This rule reflects the state page''s self-employment recordkeeping guidance. It does not establish that any scanned record proves earned income or credit eligibility."}',
    'N.Y. Tax Law § 606(d); New York State EITC recordkeeping guidance',
    'Be sure to maintain business records throughout the year for which you plan to claim the credit. This is because a taxpayer must prove earned income to claim the credit. You''ll need the following information if you''re self-employed: books and records showing business income earned and business expenses paid each day (the records should contain enough information to correctly determine the tax year''s gross receipts, business expenses, and the purchase price of assets and inventory), and documents that support entries in the books and records, including cash register receipts, bank statements, deposit slips, canceled checks, invoices, credit card sales slips, 1099-MISC, and so on. We will not pay the credit if you don''t produce the records when requested.',
    'https://www.tax.ny.gov/pit/credits/earned_income_credit.htm',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000004',
    'nyc-state-eitc-return-record',
    'State Earned Income Tax Credit', 'nyc', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"New York instructions direct filers to complete Form IT-215 using the federal return and worksheets, file it with the New York return, and complete Worksheet C for the New York City credit. A tax document is only a review prompt; the scan cannot verify the claim.","no_match_summary":"No tax document was recognized. This does not establish that a required filing record is missing or that the taxpayer is ineligible.","source_scope":"The cited instructions describe return preparation and filing, not a universal city attachment checklist. Follow the current tax-year form and instructions."}',
    'New York City EIC instructions, Form IT-215 and Worksheet C',
    'To claim the New York State or New York City EIC, you must: complete Form IT-215 using the information from your federal return, worksheets, and income tax credit line instructions, and file it with your New York State income tax return. To claim the New York City EIC, you must also complete Worksheet C, New York City earned income credit.',
    'https://www.tax.ny.gov/forms/current-forms/it/it215i.htm',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000005',
    'pa-state-eitc-federal-return-copy',
    'State Earned Income Tax Credit', 'pa', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"Pennsylvania instructions require a copy of federal Form 1040 in the stated filing paths: when the federal return was filed elsewhere or when filing by mail with PA-40. A recognized tax document is only a review prompt; confirm the filer''s path and current state instructions.","no_match_summary":"No tax document was recognized. This does not show that the federal return copy is missing in every filing path; the requirement depends on how the returns are filed.","source_scope":"The source identifies conditional attachment requirements for the Working Pennsylvanians Tax Credit, not an unconditional upload requirement for every claimant."}',
    'Pennsylvania Working Pennsylvanians Tax Credit official filing guidance',
    'If you filed your federal return elsewhere, you’ll be prompted to enter your federal EITC amount and upload a copy of your Form 1040. If you file by mail, include a copy of your federal Form 1040 with your PA-40 so the Department of Revenue can verify your eligibility.',
    'https://www.pa.gov/agencies/revenue/resources/tax-types-and-information/personal-income-tax/working-pennsylvanians-tax-credit',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000006',
    'va-state-eitc-retained-records',
    'State Earned Income Tax Credit', 'va', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"Virginia guidance says to retain tax returns and supporting records, including wage and income statements, to support amounts reported. A scan can flag a possible record but cannot verify the credit or satisfy a tax-agency review.","no_match_summary":"No tax record was recognized. This does not establish that documentation is unavailable or that a return is incorrect.","source_scope":"Virginia''s source describes tax-record retention generally; it does not provide an EITC-specific upload checklist."}',
    'Virginia individual income-tax recordkeeping guidance',
    'You should keep copies of your tax returns, and all supporting documentation. Income: Keep forms W-2 (wage statements), Forms 1099, financial statements, bank statements, contracts, and other documents to verify income reported on your returns.',
    'https://www.tax.virginia.gov/recordkeeping-individual-income-tax-purposes',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000007',
    'philly-homestead-application-record',
    'Philadelphia Homestead Exemption', 'phl', 'homestead_application_support',
    'initial_application', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["property_tax_record"],"candidate_fields":[],"review_summary":"The 2026 application asks for owner names, the property address, and the OPA account number, and eligibility requires owning and living in the property as a primary residence. A property-tax record may help locate the account number; the city source does not say it proves ownership or occupancy.","no_match_summary":"No property-tax record was recognized. The application can be completed using the city''s official process; this scan cannot determine ownership, primary residence, deed status, or eligibility.","source_scope":"The regular application source does not list supporting documents as a requirement. Conditional title situations have separate instructions and are not determined by this scan."}',
    'Philadelphia Homestead Exemption 2026 application',
    'To be eligible you must own the property and live in it as your primary residence.',
    'https://www.phila.gov/media/20251107115558/Philadelphia-Homestead-Exemption-2026-application-English-updated.pdf',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000008',
    'us-federal-tax-refund-exclusion',
    'Cross Program', 'us', 'tax_refund_exclusion', 'any',
    '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"A federal tax-return or refund record may help a reviewer identify a possible federal refund. Federal law excludes a qualifying refund from income and, for 12 months after receipt, resources when determining benefits under federal programs and federally funded state or local programs. The scan cannot verify receipt, amount, date, or program-specific application.","no_match_summary":"No tax document was recognized. Do not request a tax document solely to establish a fact that is excluded by the cited rule; verify the applicable benefit rule and any relevant receipt details through the appropriate process.","source_scope":"This exclusion is limited to the programs described by 26 U.S.C. § 6409; it is not a blanket rule for unfunded state or local programs and does not decide eligibility."}',
    '26 U.S.C. § 6409',
    'Notwithstanding any other provision of law, any refund (or advance payment with respect to a refundable credit) made to any individual under this title shall not be taken into account as income, and shall not be taken into account as resources for a period of 12 months from receipt, for purposes of determining the eligibility of such individual (or any other individual) for benefits or assistance (or the amount or extent of benefits or assistance) under any Federal program or under any State or local program financed in whole or in part with Federal funds.',
    'https://uscode.house.gov/us/usc/t26/s6409/',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000009',
    'pr-federal-tax-refund-exclusion',
    'Cross Program', 'pr', 'tax_refund_exclusion', 'any',
    '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"A federal tax-return or refund record may help a reviewer identify a possible federal refund. Federal law excludes a qualifying refund from income and, for 12 months after receipt, resources when determining benefits under federal programs and federally funded state or local programs. The scan cannot verify receipt, amount, date, or program-specific application.","no_match_summary":"No tax document was recognized. Do not request a tax document solely to establish a fact that is excluded by the cited rule; verify the applicable benefit rule and any relevant receipt details through the appropriate process.","source_scope":"This exclusion is limited to the programs described by 26 U.S.C. § 6409; it is not a blanket rule for unfunded programs and does not describe Puerto Rico NAP verification procedures."}',
    '26 U.S.C. § 6409',
    'Notwithstanding any other provision of law, any refund (or advance payment with respect to a refundable credit) made to any individual under this title shall not be taken into account as income, and shall not be taken into account as resources for a period of 12 months from receipt, for purposes of determining the eligibility of such individual (or any other individual) for benefits or assistance (or the amount or extent of benefits or assistance) under any Federal program or under any State or local program financed in whole or in part with Federal funds.',
    'https://uscode.house.gov/us/usc/t26/s6409/',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000010',
    'pr-nap-no-snap-document-inheritance',
    'Cross Program', 'pr', 'nap_program_scope', 'any',
    '[2026-10-01, 2027-10-01)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"Puerto Rico''s Nutrition Assistance Program is funded under a distinct federal block-grant provision. This source does not provide a household document checklist, so the scanner must not apply SNAP document rules to NAP.","no_match_summary":"No NAP-specific document checklist is encoded. Do not apply SNAP document rules to Puerto Rico NAP; this result does not mean that a document is missing. Consult the current NAP program instructions.","source_scope":"This is a program-scope warning only, not a NAP eligibility or verification rule."}',
    '7 U.S.C. § 2028',
    'For fiscal year 2003 and each fiscal year thereafter, the Secretary shall use 99.6 percent of the funds made available under subparagraph (A) for payment to the Commonwealth of Puerto Rico to pay—',
    'https://uscode.house.gov/us/usc/t7/s2028/',
    '2026-12-03'
)
ON CONFLICT (rule_id) DO NOTHING;

COMMIT;
