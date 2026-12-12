-- Source-linked document verification rules: the policy text, dates and source links a
-- document check compares against. Policy data only: uploaded documents, extracted household
-- facts and assessments are never stored here.
-- Brought from GitHub main migrations 006, 007, 008 and 013 (document review rules part).
-- The program list matches policy_chapters so a rule can be added for any stored program.
BEGIN;

CREATE TABLE IF NOT EXISTS document_verification_rules (
    rule_id UUID PRIMARY KEY,
    rule_key TEXT NOT NULL,
    program TEXT NOT NULL CHECK (program IN (
        'SNAP',
        'Territory Nutrition Assistance (NAP/PAN)',
        'WIC',
        'National School Lunch Program',
        'Summer EBT',
        'Medicaid',
        'CHIP',
        'Basic Health Program',
        'ACA Marketplace and Premium Tax Credit',
        'Medicare Savings Programs',
        'Part D Low-Income Subsidy',
        'LIHEAP',
        'TANF',
        'SSI',
        'Section 8 Housing Choice Voucher',
        'Lifeline',
        'Unemployment Insurance',
        'Paid Family and Medical Leave',
        'Child Care Assistance (CCDF)',
        'EITC',
        'Child Tax Credit',
        'Additional Child Tax Credit',
        'Child and Dependent Care Tax Credit',
        'Savers Match',
        'Saver''s Credit and Saver''s Match',
        'VITA',
        'State Individual Income Tax',
        'State Earned Income Tax Credit',
        'State Child Tax Credit',
        'PA Schedule SP Tax Forgiveness',
        'Pennsylvania Property Tax Rent Rebate Program',
        'Philadelphia Homestead Exemption',
        'Philadelphia Longtime Owner Occupants Program',
        'Philadelphia Wage Tax Refund',
        'Philadelphia Tiered Assistance Program (TAP)',
        'Philadelphia Basic Systems Repair Program',
        'Philadelphia Utility Emergency Services Fund',
        'Chicago Utility Billing Relief',
        'Chicago Emergency Rental Assistance',
        'Cook County Property Tax Relief',
        'NYC Fair Fares',
        'NYC School Tax Credit',
        'NYC Rent Freeze (SCRIE/DRIE)',
        'Cross Program',
        'State Median Income'
    )),
    jurisdiction_code TEXT NOT NULL REFERENCES jurisdictions(code),
    verification_purpose TEXT NOT NULL,
    case_stage TEXT NOT NULL,
    effective_period DATERANGE NOT NULL CHECK (NOT isempty(effective_period)),
    recorded_period TSTZRANGE NOT NULL DEFAULT tstzrange(now(), NULL, '[)'),
    rule_definition JSONB NOT NULL CHECK (jsonb_typeof(rule_definition) = 'object'),
    citation TEXT NOT NULL,
    source_quote TEXT NOT NULL,
    source_url TEXT NOT NULL,
    checked_date DATE NOT NULL,
    quote_sha256 TEXT GENERATED ALWAYS AS (encode(digest(source_quote, 'sha256'), 'hex')) STORED,
    EXCLUDE USING gist (
        program WITH =,
        jurisdiction_code WITH =,
        rule_key WITH =,
        verification_purpose WITH =,
        case_stage WITH =,
        effective_period WITH &&,
        recorded_period WITH &&
    )
);

CREATE INDEX IF NOT EXISTS idx_document_verification_rules_lookup
    ON document_verification_rules USING GIST (
        program, jurisdiction_code, effective_period, recorded_period
    );

GRANT SELECT ON document_verification_rules TO policy_app_runtime;

-- Federal SNAP verification rules (GitHub main 006).
INSERT INTO document_verification_rules (
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
) VALUES (
    '60000000-0000-4000-8000-000000000001',
    'snap-gross-nonexempt-income-verification',
    'SNAP',
    'us',
    'gross_nonexempt_income',
    'initial_application',
    '[2020-07-14,)',
    '{
      "candidate_document_types": ["paystub"],
      "candidate_fields": ["gross_pay_cents"],
      "review_summary": "The scan found a gross-pay amount that may help a worker verify income. Compare it with the original. Federal SNAP rules require verification, but OCR does not establish that the agency has accepted this evidence.",
      "no_match_summary": "No gross-pay amount was extracted from this document. This does not show that income is unverified; other documents or third-party contacts may be used.",
      "source_boundary": "A paystub is a software-supported evidence example, not an exclusive document requirement."
    }',
    '7 CFR sec. 273.2(f)(1)(i)',
    'Gross nonexempt income shall be verified for all households prior to certification. However, where all attempts to verify the income have been unsuccessful because the person or organization providing the income has failed to cooperate with the household and the State agency, and all other sources of verification are unavailable, the eligibility worker shall determine an amount to be used for certification purposes based on the best available information.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(i)',
    '2026-12-03'
), (
    '60000000-0000-4000-8000-000000000002',
    'snap-residency-verification',
    'SNAP',
    'us',
    'residency',
    'initial_application',
    '[2020-07-14,)',
    '{
      "candidate_document_types": ["utility_bill", "lease_or_rent_receipt", "identity_document", "paystub"],
      "candidate_fields": [],
      "review_summary": "The scan recognized a document type that may help establish residency. Federal rules require the agency to accept any document or collateral contact that reasonably establishes residency; no particular document may be required.",
      "no_match_summary": "This scan did not recognize a common residency-related document type. Federal rules do not require one particular document, and other evidence or a collateral contact may be used.",
      "source_boundary": "Document-type recognition is a review aid, not a finding that residency is established."
    }',
    '7 CFR sec. 273.2(f)(1)(vi)',
    'Any documents or collateral contact which reasonably establish the applicant''s residency must be accepted and no requirement for a specific type of verification may be imposed.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(vi)',
    '2026-12-03'
), (
    '60000000-0000-4000-8000-000000000003',
    'snap-identity-verification',
    'SNAP',
    'us',
    'identity',
    'initial_application',
    '[2020-07-14,)',
    '{
      "candidate_document_types": ["identity_document", "relationship_document", "paystub"],
      "candidate_fields": [],
      "review_summary": "The scan recognized a document type that may help verify identity. Federal rules require acceptance of any document that reasonably establishes identity; no specific document may be required.",
      "no_match_summary": "This scan did not recognize a common identity document type. Federal rules allow other documentary evidence or a collateral contact when documentary evidence is unavailable.",
      "source_boundary": "The scan does not identify a person or determine that identity is established."
    }',
    '7 CFR sec. 273.2(f)(1)(vii)',
    'Any documents which reasonably establish the applicant''s identity must be accepted, and no requirement for a specific type of document, such as a birth certificate, may be imposed.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(vii)',
    '2026-12-03'
), (
    '60000000-0000-4000-8000-000000000004',
    'snap-utility-expense-verification',
    'SNAP',
    'us',
    'utility_expense',
    'initial_application',
    '[2020-07-14,)',
    '{
      "candidate_document_types": ["utility_bill"],
      "candidate_fields": [],
      "review_summary": "The scan recognized a possible utility bill. This rule applies when the household claims actual expenses above the agency utility standard and the expense would change the deduction, or when verifying actual costs for an unoccupied home. A worker must review the amount and condition.",
      "no_match_summary": "This scan did not recognize a utility bill. The rule only requires actual utility-expense verification in specified circumstances; a standard allowance may apply.",
      "source_boundary": "A recognized utility bill does not establish the amount, applicability, or deduction."
    }',
    '7 CFR sec. 273.2(f)(1)(iii)',
    'The State agency shall verify a household''s utility expenses if the household wishes to claim expenses in excess of the State agency''s utility standard and the expense would actually result in a deduction.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(iii)',
    '2026-12-03'
), (
    '60000000-0000-4000-8000-000000000005',
    'snap-medical-expense-verification',
    'SNAP',
    'us',
    'medical_expense',
    'initial_application',
    '[2020-07-14,)',
    '{
      "candidate_document_types": ["medical_expense"],
      "candidate_fields": [],
      "review_summary": "The scan recognized a possible medical-expense record. A worker must determine whether the expense is deductible and verify its amount and reimbursements before initial certification.",
      "no_match_summary": "This scan did not recognize a medical-expense record. It does not decide whether a medical expense is deductible or whether another verification method is available.",
      "source_boundary": "Document-type recognition does not establish the amount, deductibility, or unreimbursed portion."
    }',
    '7 CFR sec. 273.2(f)(1)(iv)',
    U&'The amount of any medical expenses (including the amount of reimbursements) deductible under \00A7 273.9(d)(3) shall be verified prior to initial certification.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(iv)',
    '2026-12-03'
), (
    '60000000-0000-4000-8000-000000000006',
    'snap-disability-evidence-review',
    'SNAP',
    'us',
    'disability',
    'initial_application',
    '[2020-07-14,)',
    '{
      "candidate_document_types": ["award_notice"],
      "candidate_fields": [],
      "review_summary": "The scan recognized a possible benefit award notice. Some SNAP disability categories require proof of specified benefits; the exact category and source must be checked by a worker.",
      "no_match_summary": "This scan did not recognize a benefit award notice. SNAP disability definitions use different evidence rules, so a worker must review the applicable category and other acceptable proof.",
      "source_boundary": "An award notice alone does not establish the applicable disability category or SNAP status."
    }',
    '7 CFR sec. 273.2(f)(1)(viii)(A)(1)',
    'For individuals to be considered disabled under paragraphs (2), (3) and (4) of the definition, the household shall provide proof that the disabled individual is receiving benefits under titles I, II, X, XIV or XVI of the Social Security Act.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(viii)',
    '2026-12-03'
)
ON CONFLICT (rule_id) DO NOTHING;

-- Health coverage, tax, energy and local program rules (GitHub main 007).
INSERT INTO document_verification_rules (
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
) VALUES
(
    '70000000-0000-4000-8000-000000000001',
    'medicaid-income-verification',
    'Medicaid', 'us', 'health_coverage_income', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["paystub","tax_document","award_notice"],"candidate_fields":[],"review_summary":"This document may be relevant only when required electronic information is unavailable or is not reasonably compatible with the information provided. The state verification plan controls; the scan cannot decide that a document is required or sufficient.","no_match_summary":"No common income document was recognized. Medicaid may use electronic information or attestation; this result does not show that income is unverified.","source_scope":"Federal baseline only. State verification plans and eligibility categories may add procedures not encoded here."}',
    '42 CFR sec. 435.952(c)',
    U&'An individual must not be required to provide additional information or documentation unless information needed by the agency in accordance with \00A7 435.948, \00A7 435.949, or \00A7 435.956 cannot be obtained electronically or information obtained electronically is not reasonably compatible, as provided in the verification plan described in \00A7 435.945(j) with information provided by or on behalf of the individual.',
    'https://www.ecfr.gov/current/title-42/section-435.952',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000002',
    'medicaid-citizenship-verification',
    'Medicaid', 'us', 'health_coverage_citizenship', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"The rule prioritizes electronic verification and resolution of mismatches. A scanned document is only a review candidate if the agency process requires an alternate path; this scan does not establish citizenship.","no_match_summary":"No common citizenship document was recognized. The agency must use the applicable verification process; this scan does not determine status.","source_scope":"Federal baseline only. The rule does not make this scanner an electronic citizenship-verification service."}',
    '42 CFR sec. 435.956(a)(1)',
    U&'The agency must\2014 (A) Verify citizenship status through the electronic service established in accordance with \00A7 435.949 or alternative mechanism authorized in accordance with \00A7 435.945(k), if available; and (B) Promptly attempt to resolve any inconsistencies, including typographical or other clerical errors, between information provided by the individual and information from an electronic data source, and resubmit corrected information through such electronic service or alternative mechanism.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000003',
    'medicaid-immigration-verification',
    'Medicaid', 'us', 'health_coverage_immigration', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"The agency verifies immigration status through the designated electronic service or an authorized alternative. A document scan is only a review candidate when the agency process calls for it; it does not establish status or authorize a request.","no_match_summary":"No common immigration document was recognized. The agency must follow its verification process and applicable protections.","source_scope":"Federal baseline only; this scanner does not connect to SAVE or another government verification service."}',
    '42 CFR sec. 435.956(a)(2)',
    U&'The agency must\2014 (i) Verify immigration status through the electronic service established in accordance with \00A7 435.949, or alternative mechanism authorized in accordance with \00A7 435.945(k); (ii) Promptly attempt to resolve any inconsistencies, including typographical or other clerical errors, between information provided by the individual and information from an electronic data source, and resubmit corrected information through such electronic service or alternative mechanism.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000004',
    'medicaid-residency-verification',
    'Medicaid', 'us', 'health_coverage_residency', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["utility_bill","lease_or_rent_receipt","identity_document","tax_document","paystub"],"candidate_fields":[],"review_summary":"A recognized document may help a state apply its reasonable residency-verification procedures. Federal rules do not prescribe this document list; the state procedure controls and no document is automatically sufficient.","no_match_summary":"No common residency document was recognized. State procedures may accept other information; this scan does not establish that residency is unverified.","source_scope":"Document types are software review categories, not an official federal list of acceptable documents."}',
    '42 CFR sec. 435.956(c)(1)',
    U&'The agency may verify State residency in accordance with \00A7 435.945(a) of this subpart or through other reasonable verification procedures consistent with the requirements in \00A7 435.952.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000005',
    'medicaid-age-household-verification',
    'Medicaid', 'us', 'health_coverage_household', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["age_record","relationship_document","identity_document"],"candidate_fields":[],"review_summary":"A recognized document may help the state verify date of birth or household composition under its reasonable procedures. The federal rule does not make any one document mandatory or sufficient.","no_match_summary":"No common age or household document was recognized. The state may use other reasonable procedures; this scan does not establish that a fact is unverified.","source_scope":"Federal baseline only; state procedures and the relevant Medicaid eligibility group control."}',
    '42 CFR sec. 435.956(f)',
    U&'The agency may verify date of birth and the individuals that comprise an individual''s household, as defined in \00A7 435.603(f) of this part, in accordance with \00A7 435.945(a) of this subpart or through other reasonable verification procedures consistent with the requirements in \00A7 435.952.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000006',
    'medicaid-community-engagement-2027',
    'Medicaid', 'us', 'community_engagement', 'any',
    '[2027-01-01, 2028-01-01)',
    '{"candidate_document_types":["paystub","employer_work_location_record","community_engagement_record","school_enrollment_record","disability_record"],"candidate_fields":[],"review_summary":"For an applicable individual, a document may be relevant when state data are unavailable or not reasonably compatible. Before January 1, 2028, the agency may require documentation or accept other information. Applicability, qualifying activity, exemptions, and state implementation must be checked by a qualified reviewer.","no_match_summary":"No common activity or exception document was recognized. The state must check reliable information available to it; this scan does not decide whether the person is subject to the requirement or has met it.","source_scope":"Federal baseline from the 2026 interim final rule. States may implement earlier; only applicable Medicaid individuals are covered. State procedures and verification plans are not encoded."}',
    '42 CFR sec. 435.557(b)(1)-(2)(i)',
    U&'Before January 1, 2028, the agency may require documentation or accept other information as provided in \00A7 435.952(c) when there is no reliable information available to the State or the reliable information is not reasonably compatible with the information provided by or on behalf of the individual.',
    'https://www.ecfr.gov/current/title-42/section-435.557',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000007',
    'medicaid-community-engagement-2028',
    'Medicaid', 'us', 'community_engagement', 'any',
    '[2028-01-01,)',
    '{"candidate_document_types":["paystub","employer_work_location_record","community_engagement_record","school_enrollment_record","disability_record"],"candidate_fields":[],"review_summary":"Beginning January 1, 2028, documentation is required when reasonably available if the state lacks reliable information or the information is not reasonably compatible. Other information must be accepted when documentation is not reasonably available; eligibility may not be denied or ended solely because unavailable documentation cannot be produced. Applicability, qualifying activity, exemptions, and state procedures require human review.","no_match_summary":"No common activity or exception document was recognized. This scan cannot determine whether documentation exists, is reasonably available, or is required for this person.","source_scope":"Federal baseline from the 2026 interim final rule. State implementation and the individual''s covered status are not encoded."}',
    '42 CFR sec. 435.557(b)(2)(ii)-(iii)',
    'Beginning on January 1, 2028, when there is no reliable information available to the State or the reliable information is not reasonably compatible with the information provided by or on behalf of the individual, the agency must require documentation whenever documentation is reasonably available. The agency must accept information other than documentation to verify an individual''s eligibility when there is no reasonably available documentation, and may not deny or terminate eligibility solely because the individual is unable to produce documentation where none exists or is reasonably available.',
    'https://www.ecfr.gov/current/title-42/section-435.557',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000008',
    'chip-attestation',
    'CHIP', 'us', 'health_coverage_income', 'any',
    '[2017-01-01,)',
    '{"candidate_document_types":["paystub","tax_document","award_notice"],"candidate_fields":[],"review_summary":"CHIP may accept an attestation without additional documentation except where law requires another process. If the state does not accept income self-attestation, it must use the referenced verification sources and standards; the state procedure controls.","no_match_summary":"No common income document was recognized. CHIP may accept attestation; this scan does not show that income is unverified.","source_scope":"Federal baseline only. State plan and income-verification choices are not encoded."}',
    '42 CFR sec. 457.380(a), (d)',
    U&'Except where law requires other procedures, the State may accept attestation of information needed to determine the eligibility of an individual for CHIP without requiring further information (including documentation) from the individual. If the State does not accept self-attestation of income, the State must verify the income of an individual by using the data sources and following standards and procedures for verification of financial eligibility consistent with \00A7 435.945(a), \00A7 435.948 and \00A7 435.952 of this chapter.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000009',
    'chip-citizenship-immigration',
    'CHIP', 'us', 'health_coverage_citizenship', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"CHIP follows the specified Medicaid citizenship and immigration verification process, including a reasonable opportunity period. A scanned document is only a review candidate and does not establish status.","no_match_summary":"No common citizenship or immigration document was recognized. Follow the applicable electronic verification and reasonable-opportunity process.","source_scope":"Federal baseline only; this scanner is not a government status-verification service."}',
    '42 CFR sec. 457.380(b)(1)',
    U&'Except for newborns identified in \00A7 435.406(a)(1)(iii)(E) of this chapter, who are exempt from any requirement to verify citizenship, the agency must verify citizenship or immigration status in accordance with \00A7 435.956(a) of this chapter and provide a reasonable opportunity period to verify such status.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000010',
    'chip-residency',
    'CHIP', 'us', 'health_coverage_residency', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["utility_bill","lease_or_rent_receipt","identity_document","tax_document","paystub"],"candidate_fields":[],"review_summary":"If the state does not accept residency self-attestation, it uses Medicaid-consistent state residency procedures. These document types are review aids only; the state procedure decides what may be used.","no_match_summary":"No common residency document was recognized. The state may accept attestation or other evidence under its procedure.","source_scope":"Federal baseline only; no particular federal document list is specified."}',
    '42 CFR sec. 457.380(c)',
    U&'If the State does not accept self-attestation of residency, the State must verify residency in accordance with \00A7 435.956(c) of this chapter.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000011',
    'chip-age-household',
    'CHIP', 'us', 'health_coverage_household', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["age_record","relationship_document","identity_document"],"candidate_fields":[],"review_summary":"States may use reasonable procedures for other CHIP eligibility factors, subject to the federal rules. A recognized document is only a candidate; the state plan and applicable age definition control.","no_match_summary":"No common age or household document was recognized. This scan does not decide whether a child or household member meets CHIP rules.","source_scope":"Federal baseline only; state eligibility procedures and child definitions are not encoded."}',
    '42 CFR sec. 457.380(e)',
    U&'For eligibility requirements not described in paragraphs (c) or (d) of this section, a State may adopt reasonable verification procedures, consistent with the requirements in \00A7 435.952 of this chapter.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000025',
    'chip-immigration-verification',
    'CHIP', 'us', 'health_coverage_immigration', 'any',
    '[2017-01-01,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"CHIP follows the specified Medicaid immigration-status verification process and provides a reasonable opportunity period. A scanned document is only a review candidate; it does not establish status or replace the state process.","no_match_summary":"No common immigration document was recognized. Follow the applicable electronic verification and reasonable-opportunity process.","source_scope":"Federal baseline only; this scanner is not a government status-verification service."}',
    '42 CFR sec. 457.380(b)(1)',
    U&'The agency must verify citizenship or immigration status in accordance with \00A7 435.956(a) of this chapter and provide a reasonable opportunity period to verify such status.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000012',
    'liheap-state-plan-controls-document-review',
    'LIHEAP', 'us', 'liheap_state_plan', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"The federal statute permits state-specific income-verification procedures; it does not establish a universal document list. The current application has a federal LIHEAP scope only. Add and verify the applicable state or territory plan before using document scans for LIHEAP.","no_match_summary":"No LIHEAP document types are treated as verified here. The applicable state or territory plan is required before this service can assess a document.","source_scope":"Federal statute only. No state LIHEAP plan or manual has been encoded."}',
    '42 U.S.C. sec. 8624(j)',
    'In verifying income eligibility for purposes of subsection (b)(2)(B), the State may apply procedures and policies consistent with procedures and policies used by the State agency administering programs under part A of title IV of the Social Security Act',
    'https://uscode.house.gov/us/usc/t42/s8624/',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000013',
    'vita-tax-return-document-review',
    'VITA', 'us', 'tax_preparation_documents', 'tax_return_preparation',
    '[2026-10-01,)',
    '{"candidate_document_types":["tax_document","identity_document","relationship_document","age_record"],"candidate_fields":[],"review_summary":"The current IRS intake sheet identifies tax records, Social Security cards or ITIN letters, and picture identification as items to bring. The scan only helps organize review; follow the current IRS form and site procedures, and do not treat a missing document as an automatic failure.","no_match_summary":"No common VITA intake document category was recognized. The taxpayer and certified volunteer must review the current IRS intake sheet and the taxpayer''s answers.","source_scope":"IRS Form 13614-C (Rev. 10-2026), for VITA/TCE intake; not a general benefit-program document rule."}',
    'IRS Form 13614-C (Rev. 10-2026), "You will need"',
    'You will need: Tax Information such as Forms W-2, 1099, 1098, 1095. Social Security cards or ITIN letters for all persons on your tax return. Picture ID (such as valid driver''s license) for you and your spouse.',
    'https://www.irs.gov/pub/irs-pdf/f13614c.pdf',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000014',
    'eitc-preparer-due-diligence',
    'EITC', 'us', 'federal_tax_credit_due_diligence', 'tax_return_preparation',
    '[2016-12-05,)',
    '{"candidate_document_types":["tax_document","relationship_document","paystub"],"candidate_fields":[],"review_summary":"The rule requires reasonable inquiries when information used for a covered federal credit appears incorrect, inconsistent, or incomplete, with contemporaneous documentation of inquiries and responses. A scan can surface a document candidate; it cannot complete Form 8867 or replace the preparer''s judgment.","no_match_summary":"No common tax or relationship document was recognized. This does not establish whether due diligence was completed; the preparer must review the return, source information, and required records.","source_scope":"Federal paid-preparer due-diligence rule only. It does not establish state earned-income-credit requirements."}',
    '26 CFR sec. 1.6695-2(b)(3)(i)',
    'The tax return preparer must not know, or have reason to know, that any information used by the tax return preparer in determining the taxpayer''s eligibility for, or the amount of, any credit described in paragraph (a) of this section and claimed on the return or claim for refund is incorrect. The tax return preparer may not ignore the implications of information furnished to, or known by, the tax return preparer, and must make reasonable inquiries if a reasonable and well-informed tax return preparer knowledgeable in the law would conclude that the information furnished to the tax return preparer appears to be incorrect, inconsistent, or incomplete. The tax return preparer must also contemporaneously document in the preparer''s paper or electronic files any inquiries made and the responses to those inquiries.',
    'https://www.ecfr.gov/current/title-26/section-1.6695-2',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000015',
    'ctc-preparer-due-diligence',
    'Child Tax Credit', 'us', 'federal_tax_credit_due_diligence', 'tax_return_preparation',
    '[2016-12-05,)',
    '{"candidate_document_types":["tax_document","relationship_document","paystub"],"candidate_fields":[],"review_summary":"The rule requires reasonable inquiries when information used for a covered federal credit appears incorrect, inconsistent, or incomplete, with contemporaneous documentation of inquiries and responses. A scan can surface a document candidate; it cannot complete Form 8867 or replace the preparer''s judgment.","no_match_summary":"No common tax or relationship document was recognized. This does not establish whether due diligence was completed; the preparer must review the return, source information, and required records.","source_scope":"Federal paid-preparer due-diligence rule only. State tax-credit rules are not included."}',
    '26 CFR sec. 1.6695-2(b)(3)(i)',
    'The tax return preparer must not know, or have reason to know, that any information used by the tax return preparer in determining the taxpayer''s eligibility for, or the amount of, any credit described in paragraph (a) of this section and claimed on the return or claim for refund is incorrect. The tax return preparer may not ignore the implications of information furnished to, or known by, the tax return preparer, and must make reasonable inquiries if a reasonable and well-informed tax return preparer knowledgeable in the law would conclude that the information furnished to the tax return preparer appears to be incorrect, inconsistent, or incomplete. The tax return preparer must also contemporaneously document in the preparer''s paper or electronic files any inquiries made and the responses to those inquiries.',
    'https://www.ecfr.gov/current/title-26/section-1.6695-2',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000016',
    'actc-preparer-due-diligence',
    'Additional Child Tax Credit', 'us', 'federal_tax_credit_due_diligence', 'tax_return_preparation',
    '[2016-12-05,)',
    '{"candidate_document_types":["tax_document","relationship_document","paystub"],"candidate_fields":[],"review_summary":"The rule requires reasonable inquiries when information used for a covered federal credit appears incorrect, inconsistent, or incomplete, with contemporaneous documentation of inquiries and responses. A scan can surface a document candidate; it cannot complete Form 8867 or replace the preparer''s judgment.","no_match_summary":"No common tax or relationship document was recognized. This does not establish whether due diligence was completed; the preparer must review the return, source information, and required records.","source_scope":"Federal paid-preparer due-diligence rule only. State tax-credit rules are not included."}',
    '26 CFR sec. 1.6695-2(b)(3)(i)',
    'The tax return preparer must not know, or have reason to know, that any information used by the tax return preparer in determining the taxpayer''s eligibility for, or the amount of, any credit described in paragraph (a) of this section and claimed on the return or claim for refund is incorrect. The tax return preparer may not ignore the implications of information furnished to, or known by, the tax return preparer, and must make reasonable inquiries if a reasonable and well-informed tax return preparer knowledgeable in the law would conclude that the information furnished to the tax return preparer appears to be incorrect, inconsistent, or incomplete. The tax return preparer must also contemporaneously document in the preparer''s paper or electronic files any inquiries made and the responses to those inquiries.',
    'https://www.ecfr.gov/current/title-26/section-1.6695-2',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000017',
    'pa-ptrr-age-proof',
    'Pennsylvania Property Tax Rent Rebate Program', 'pa', 'ptrr_age', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["age_record"],"candidate_fields":[],"review_summary":"The current Pennsylvania checklist lists acceptable age evidence, including birth records, identification, Medicare and passport records. Check the applicant category and application-year rules; a recognized type is not a finding of eligibility.","no_match_summary":"No common age document was recognized. The Pennsylvania checklist lists multiple acceptable forms; this scan does not determine eligibility.","source_scope":"Current Pennsylvania checklist verified on 2026-12-03; earlier application-year coverage was not inferred."}',
    'Pennsylvania PTRR Proof Document Checklist, "Acceptable Proof of Age"',
    'Acceptable Proof of Age: Birth Certificate; Blue Cross or Blue Shield 65 Special Card; Church Baptismal Record; Driver''s License of PA Identification Card; Hospital Birth Record; Naturalization/Immigration Paper (if age shown); Military Discharge Paper (if age shown); Medicare Card; PACE/PACENET Card; Passport.',
    'https://www.pa.gov/content/dam/copapwp-pagov/en/revenue/documents/getassistance/legislativeaffairs/documents/ptrr_proof_doc_checklist.pdf',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000018',
    'pa-ptrr-disability-proof',
    'Pennsylvania Property Tax Rent Rebate Program', 'pa', 'ptrr_disability', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["disability_record","award_notice"],"candidate_fields":[],"review_summary":"The Pennsylvania checklist names benefit award letters and a signed physician statement for specified disability categories. The exact qualifying category, age, application-year rules, and required form must be checked by a reviewer.","no_match_summary":"No common disability record was recognized. The checklist permits different proof depending on the disability category; this scan does not determine eligibility.","source_scope":"Current Pennsylvania checklist verified on 2026-12-03; the exact statutory category and application-year rules control."}',
    'Pennsylvania PTRR Proof Document Checklist, "Acceptable Proof of Permanent Disability"',
    'For Social Security disability, SSI permanent and total disability, Railroad Retirement permanent and total disability, or Black Lung disability, provide a copy of your award letter. If you do not qualify under any of the disability programs mentioned above, did not apply for Social Security benefits, or do not have a letter from the Veterans Administration or Civil Service Administration, you must submit a Physician''s Statement of Permanent Disability (PA-1000 PS).',
    'https://www.pa.gov/content/dam/copapwp-pagov/en/revenue/documents/getassistance/legislativeaffairs/documents/ptrr_proof_doc_checklist.pdf',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000019',
    'pa-ptrr-rent-paid',
    'Pennsylvania Property Tax Rent Rebate Program', 'pa', 'ptrr_rent_paid', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["rent_certificate","lease_or_rent_receipt"],"candidate_fields":[],"review_summary":"The checklist requires a completed rent certificate with the landlord''s oath. Rent receipts may supplement a certificate when the landlord cannot complete the oath, and receipts alone are not accepted. Review each rental period and the current application form.","no_match_summary":"No rent certificate or receipt was recognized. The checklist requires a completed rent certificate; receipts alone are not accepted.","source_scope":"Current Pennsylvania checklist verified on 2026-12-03; application-year instructions control."}',
    'Pennsylvania PTRR Proof Document Checklist, "Acceptable Proof of Rent Paid"',
    'A renter must submit a fully completed PA-1000 RC, Rent Certificate, filled out by the landlord(s), for each place they rented during the year. If the renter cannot get their landlord complete the Landlord''s Oath, a completed PA Rent Certificate along with copies of their rent receipts for each period in which they paid the rent. However, the receipts must include the landlord or agent''s signature, the full amount of rent paid, the applicant''s name, and receipts will not be accepted on their own.',
    'https://www.pa.gov/content/dam/copapwp-pagov/en/revenue/documents/getassistance/legislativeaffairs/documents/ptrr_proof_doc_checklist.pdf',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000020',
    'pa-ptrr-real-estate-taxes-paid',
    'Pennsylvania Property Tax Rent Rebate Program', 'pa', 'ptrr_real_estate_tax_paid', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["property_tax_record"],"candidate_fields":[],"review_summary":"The checklist accepts a receipted property-tax bill; if unavailable, it describes a tax bill plus both sides of the canceled payment check. Ownership proof may also be required when the applicant is not named on the bill.","no_match_summary":"No property-tax payment record was recognized. Other checklist conditions, including ownership, address, and application-year rules, still require review.","source_scope":"Current Pennsylvania checklist verified on 2026-12-03; it does not establish that a tax bill was paid or that the applicant qualifies."}',
    'Pennsylvania PTRR Proof Document Checklist, "Acceptable Proof of Taxes Paid"',
    'If you cannot provide a receipted copy of your property tax bill, the department will accept a copy of the tax bill, along with a copy of both sides of the cancelled check used to pay your taxes.',
    'https://www.pa.gov/content/dam/copapwp-pagov/en/revenue/documents/getassistance/legislativeaffairs/documents/ptrr_proof_doc_checklist.pdf',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000021',
    'pa-ptrr-income-documents',
    'Pennsylvania Property Tax Rent Rebate Program', 'pa', 'ptrr_income', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["tax_document","paystub","award_notice"],"candidate_fields":[],"review_summary":"The checklist gives income-specific proof instructions, such as W-2 or PA-40 records for wages, and different records for other income. This scan covers only common wage, tax, and benefit document categories; follow the full checklist for each income source.","no_match_summary":"No common wage, tax, or benefit document was recognized. The checklist has separate proof rules for different income sources and exceptions.","source_scope":"Current Pennsylvania checklist verified on 2026-12-03; this is a partial document-category aid, not a complete income decision."}',
    'Pennsylvania PTRR Proof Document Checklist, income documentation table',
    'Wages, salaries, bonuses, and/or commissions: If yes, you must submit a copy of your W-2 or a copy of your PA-40.',
    'https://www.pa.gov/content/dam/copapwp-pagov/en/revenue/documents/getassistance/legislativeaffairs/documents/ptrr_proof_doc_checklist.pdf',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000022',
    'phila-loop-income-proof',
    'Philadelphia Longtime Owner Occupants Program', 'phl', 'loop_income', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["tax_document","paystub","award_notice"],"candidate_fields":[],"review_summary":"The current city page requires proof of income but does not enumerate accepted documents. These categories are scan suggestions only; use the current LOOP application or contact the city to determine what is acceptable.","no_match_summary":"No common income document was recognized. The current city application and review process control.","source_scope":"Current Philadelphia LOOP information, including 2027 applications, verified on 2026-12-03; accepted document types are not enumerated on this page."}',
    'Philadelphia LOOP, "LOOP income limits"',
    'You must submit proof of income with your application.',
    'https://www.phila.gov/services/payments-assistance-taxes/payment-plans-and-assistance-programs/income-based-programs-for-residents/apply-for-the-longtime-owner-occupants-program-loop',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000023',
    'phila-wage-tax-outside-work-documentation',
    'Philadelphia Wage Tax Refund', 'phl', 'wage_tax_refund_documentation', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["employer_work_location_record","tax_document"],"candidate_fields":[],"review_summary":"For salaried or commissioned employees seeking a refund for work outside Philadelphia, the city requires signed employer documentation and a date-and-location worksheet; the information must match. Resident employees follow different rules. This scan does not determine residence or refund eligibility.","no_match_summary":"No employer statement or work-location worksheet was recognized. The city requires specific signed documentation for these claims; other refund types have different requirements.","source_scope":"Current Philadelphia instructions verified on 2026-12-03; the applicable refund type and residency status control."}',
    'Philadelphia Wage Tax Refund instructions, salaried or commissioned employees',
    'All applicants must submit signed documentation from their employer and the date and location worksheet to verify any time worked outside of Philadelphia. The information in these two documents must match.',
    'https://www.phila.gov/services/payments-assistance-taxes/taxes/refunds/request-a-wage-tax-refund',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000024',
    'phila-wage-tax-income-based-documents',
    'Philadelphia Wage Tax Refund', 'phl', 'philly_wage_tax_income_based', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":["tax_document","paystub"],"candidate_fields":[],"review_summary":"The city page ties this refund type to approved Pennsylvania Schedule SP tax forgiveness and wage-tax information. Check the current petition and state approval; a scan cannot establish approval or refund eligibility.","no_match_summary":"No common tax or wage document was recognized. Use the current city petition and state tax-forgiveness decision to determine required records.","source_scope":"Current Philadelphia instructions verified on 2026-12-03; no state Schedule SP rules are encoded here."}',
    'Philadelphia Wage Tax Refund instructions, income-based refunds',
    'If you file for Pennsylvania tax forgiveness through PA Schedule SP and are approved, you may also be entitled to receive a refund of City Wage Tax withheld by your employer.',
    'https://www.phila.gov/services/payments-assistance-taxes/taxes/refunds/request-a-wage-tax-refund',
    '2026-12-03'
)
ON CONFLICT (rule_id) DO NOTHING;

-- Rules for the remaining active programs (GitHub main 008).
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
    U&'You will need the financial documents sent to you from your income sources, for example W-2\2019s, 1099\2019s etc. to support your income and any withholding.',
    'https://www.tax.newmexico.gov/individuals/personal-income-tax-information-overview/',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000003',
    'ny-state-eitc-self-employment-records',
    'State Earned Income Tax Credit', 'ny', 'state_tax_credit_documentation',
    'tax_return_preparation', '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["business_income_record","tax_document"],"candidate_fields":[],"review_summary":"For self-employed New York EITC claimants, state guidance says to maintain daily business income and expense records and supporting documents. A recognized record is only a review prompt; the reviewer must compare it with the original and the current return instructions.","no_match_summary":"No business or tax record was recognized. This does not show that records are missing; the published requirement applies to self-employed claimants and records must be produced when requested.","source_scope":"This rule reflects the state page''s self-employment recordkeeping guidance. It does not establish that any scanned record proves earned income or credit eligibility."}',
    'N.Y. Tax Law sec. 606(d); New York State EITC recordkeeping guidance',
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
    U&'If you filed your federal return elsewhere, you\2019ll be prompted to enter your federal EITC amount and upload a copy of your Form 1040. If you file by mail, include a copy of your federal Form 1040 with your PA-40 so the Department of Revenue can verify your eligibility.',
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
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"A federal tax-return or refund record may help a reviewer identify a possible federal refund. Federal law excludes a qualifying refund from income and, for 12 months after receipt, resources when determining benefits under federal programs and federally funded state or local programs. The scan cannot verify receipt, amount, date, or program-specific application.","no_match_summary":"No tax document was recognized. Do not request a tax document solely to establish a fact that is excluded by the cited rule; verify the applicable benefit rule and any relevant receipt details through the appropriate process.","source_scope":"This exclusion is limited to the programs described by 26 U.S.C. sec. 6409; it is not a blanket rule for unfunded state or local programs and does not decide eligibility."}',
    '26 U.S.C. sec. 6409',
    'Notwithstanding any other provision of law, any refund (or advance payment with respect to a refundable credit) made to any individual under this title shall not be taken into account as income, and shall not be taken into account as resources for a period of 12 months from receipt, for purposes of determining the eligibility of such individual (or any other individual) for benefits or assistance (or the amount or extent of benefits or assistance) under any Federal program or under any State or local program financed in whole or in part with Federal funds.',
    'https://uscode.house.gov/us/usc/t26/s6409/',
    '2026-12-03'
),
(
    '80000000-0000-4000-8000-000000000009',
    'pr-federal-tax-refund-exclusion',
    'Cross Program', 'pr', 'tax_refund_exclusion', 'any',
    '[2026-01-01, 2027-01-01)',
    '{"candidate_document_types":["tax_document"],"candidate_fields":[],"review_summary":"A federal tax-return or refund record may help a reviewer identify a possible federal refund. Federal law excludes a qualifying refund from income and, for 12 months after receipt, resources when determining benefits under federal programs and federally funded state or local programs. The scan cannot verify receipt, amount, date, or program-specific application.","no_match_summary":"No tax document was recognized. Do not request a tax document solely to establish a fact that is excluded by the cited rule; verify the applicable benefit rule and any relevant receipt details through the appropriate process.","source_scope":"This exclusion is limited to the programs described by 26 U.S.C. sec. 6409; it is not a blanket rule for unfunded programs and does not describe Puerto Rico NAP verification procedures."}',
    '26 U.S.C. sec. 6409',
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
    '7 U.S.C. sec. 2028',
    U&'For fiscal year 2003 and each fiscal year thereafter, the Secretary shall use 99.6 percent of the funds made available under subparagraph (A) for payment to the Commonwealth of Puerto Rico to pay\2014',
    'https://uscode.house.gov/us/usc/t7/s2028/',
    '2026-12-03'
)
ON CONFLICT (rule_id) DO NOTHING;

-- Maine state earned income credit rule, from the Maine statute (GitHub main 013).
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
    '36 M.R.S. sec. 5219-S(1-A)',
    'For tax years beginning on or after January 1, 2022, a resident individual who is an eligible individual is allowed a credit against the tax otherwise due under this Part in the amount of 50% of the federal earned income credit for the same taxable year for a resident eligible individual who does not have a qualifying child and 25% of the federal earned income credit for the same taxable year for all other resident eligible individuals.',
    'https://legislature.maine.gov/statutes/36/title36sec5219-S.html',
    '2026-12-05'
)
ON CONFLICT (rule_id) DO NOTHING;

COMMIT;
