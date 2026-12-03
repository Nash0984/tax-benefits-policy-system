-- Source-backed document verification rules. This table contains policy data only;
-- uploaded documents, extracted household facts, and assessments are never stored here.

CREATE TABLE IF NOT EXISTS document_verification_rules (
    rule_id UUID PRIMARY KEY,
    rule_key TEXT NOT NULL,
    program TEXT NOT NULL CHECK (program IN (
        'SNAP',
        'Medicaid',
        'CHIP',
        'LIHEAP',
        'EITC',
        'Child Tax Credit',
        'Additional Child Tax Credit',
        'VITA',
        'State Earned Income Tax Credit',
        'Pennsylvania Property Tax Rent Rebate Program',
        'Philadelphia Homestead Exemption',
        'Philadelphia Longtime Owner Occupants Program',
        'Philadelphia Wage Tax Refund',
        'Cross Program'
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
    '7 CFR § 273.2(f)(1)(i)',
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
    '7 CFR § 273.2(f)(1)(vi)',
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
    '7 CFR § 273.2(f)(1)(vii)',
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
    '7 CFR § 273.2(f)(1)(iii)',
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
    '7 CFR § 273.2(f)(1)(iv)',
    'The amount of any medical expenses (including the amount of reimbursements) deductible under § 273.9(d)(3) shall be verified prior to initial certification.',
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
    '7 CFR § 273.2(f)(1)(viii)(A)(1)',
    'For individuals to be considered disabled under paragraphs (2), (3) and (4) of the definition, the household shall provide proof that the disabled individual is receiving benefits under titles I, II, X, XIV or XVI of the Social Security Act.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(1)(viii)',
    '2026-12-03'
)
ON CONFLICT (rule_id) DO NOTHING;
