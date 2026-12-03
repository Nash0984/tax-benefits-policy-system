-- Source-backed document review rules for active health, tax, energy, and local programs.
-- This stores policy text and effective dates only; documents and case facts remain transient.
BEGIN;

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
    '42 CFR § 435.952(c)',
    'An individual must not be required to provide additional information or documentation unless information needed by the agency in accordance with § 435.948, § 435.949, or § 435.956 cannot be obtained electronically or information obtained electronically is not reasonably compatible, as provided in the verification plan described in § 435.945(j) with information provided by or on behalf of the individual.',
    'https://www.ecfr.gov/current/title-42/section-435.952',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000002',
    'medicaid-citizenship-verification',
    'Medicaid', 'us', 'health_coverage_citizenship', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"The rule prioritizes electronic verification and resolution of mismatches. A scanned document is only a review candidate if the agency process requires an alternate path; this scan does not establish citizenship.","no_match_summary":"No common citizenship document was recognized. The agency must use the applicable verification process; this scan does not determine status.","source_scope":"Federal baseline only. The rule does not make this scanner an electronic citizenship-verification service."}',
    '42 CFR § 435.956(a)(1)',
    'The agency must— (A) Verify citizenship status through the electronic service established in accordance with § 435.949 or alternative mechanism authorized in accordance with § 435.945(k), if available; and (B) Promptly attempt to resolve any inconsistencies, including typographical or other clerical errors, between information provided by the individual and information from an electronic data source, and resubmit corrected information through such electronic service or alternative mechanism.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000003',
    'medicaid-immigration-verification',
    'Medicaid', 'us', 'health_coverage_immigration', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"The agency verifies immigration status through the designated electronic service or an authorized alternative. A document scan is only a review candidate when the agency process calls for it; it does not establish status or authorize a request.","no_match_summary":"No common immigration document was recognized. The agency must follow its verification process and applicable protections.","source_scope":"Federal baseline only; this scanner does not connect to SAVE or another government verification service."}',
    '42 CFR § 435.956(a)(2)',
    'The agency must— (i) Verify immigration status through the electronic service established in accordance with § 435.949, or alternative mechanism authorized in accordance with § 435.945(k); (ii) Promptly attempt to resolve any inconsistencies, including typographical or other clerical errors, between information provided by the individual and information from an electronic data source, and resubmit corrected information through such electronic service or alternative mechanism.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000004',
    'medicaid-residency-verification',
    'Medicaid', 'us', 'health_coverage_residency', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["utility_bill","lease_or_rent_receipt","identity_document","tax_document","paystub"],"candidate_fields":[],"review_summary":"A recognized document may help a state apply its reasonable residency-verification procedures. Federal rules do not prescribe this document list; the state procedure controls and no document is automatically sufficient.","no_match_summary":"No common residency document was recognized. State procedures may accept other information; this scan does not establish that residency is unverified.","source_scope":"Document types are software review categories, not an official federal list of acceptable documents."}',
    '42 CFR § 435.956(c)(1)',
    'The agency may verify State residency in accordance with § 435.945(a) of this subpart or through other reasonable verification procedures consistent with the requirements in § 435.952.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000005',
    'medicaid-age-household-verification',
    'Medicaid', 'us', 'health_coverage_household', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["age_record","relationship_document","identity_document"],"candidate_fields":[],"review_summary":"A recognized document may help the state verify date of birth or household composition under its reasonable procedures. The federal rule does not make any one document mandatory or sufficient.","no_match_summary":"No common age or household document was recognized. The state may use other reasonable procedures; this scan does not establish that a fact is unverified.","source_scope":"Federal baseline only; state procedures and the relevant Medicaid eligibility group control."}',
    '42 CFR § 435.956(f)',
    'The agency may verify date of birth and the individuals that comprise an individual''s household, as defined in § 435.603(f) of this part, in accordance with § 435.945(a) of this subpart or through other reasonable verification procedures consistent with the requirements in § 435.952.',
    'https://www.ecfr.gov/current/title-42/section-435.956',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000006',
    'medicaid-community-engagement-2027',
    'Medicaid', 'us', 'community_engagement', 'any',
    '[2027-01-01, 2028-01-01)',
    '{"candidate_document_types":["paystub","employer_work_location_record","community_engagement_record","school_enrollment_record","disability_record"],"candidate_fields":[],"review_summary":"For an applicable individual, a document may be relevant when state data are unavailable or not reasonably compatible. Before January 1, 2028, the agency may require documentation or accept other information. Applicability, qualifying activity, exemptions, and state implementation must be checked by a qualified reviewer.","no_match_summary":"No common activity or exception document was recognized. The state must check reliable information available to it; this scan does not decide whether the person is subject to the requirement or has met it.","source_scope":"Federal baseline from the 2026 interim final rule. States may implement earlier; only applicable Medicaid individuals are covered. State procedures and verification plans are not encoded."}',
    '42 CFR § 435.557(b)(1)-(2)(i)',
    'Before January 1, 2028, the agency may require documentation or accept other information as provided in § 435.952(c) when there is no reliable information available to the State or the reliable information is not reasonably compatible with the information provided by or on behalf of the individual.',
    'https://www.ecfr.gov/current/title-42/section-435.557',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000007',
    'medicaid-community-engagement-2028',
    'Medicaid', 'us', 'community_engagement', 'any',
    '[2028-01-01,)',
    '{"candidate_document_types":["paystub","employer_work_location_record","community_engagement_record","school_enrollment_record","disability_record"],"candidate_fields":[],"review_summary":"Beginning January 1, 2028, documentation is required when reasonably available if the state lacks reliable information or the information is not reasonably compatible. Other information must be accepted when documentation is not reasonably available; eligibility may not be denied or ended solely because unavailable documentation cannot be produced. Applicability, qualifying activity, exemptions, and state procedures require human review.","no_match_summary":"No common activity or exception document was recognized. This scan cannot determine whether documentation exists, is reasonably available, or is required for this person.","source_scope":"Federal baseline from the 2026 interim final rule. State implementation and the individual''s covered status are not encoded."}',
    '42 CFR § 435.557(b)(2)(ii)-(iii)',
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
    '42 CFR § 457.380(a), (d)',
    'Except where law requires other procedures, the State may accept attestation of information needed to determine the eligibility of an individual for CHIP without requiring further information (including documentation) from the individual. If the State does not accept self-attestation of income, the State must verify the income of an individual by using the data sources and following standards and procedures for verification of financial eligibility consistent with § 435.945(a), § 435.948 and § 435.952 of this chapter.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000009',
    'chip-citizenship-immigration',
    'CHIP', 'us', 'health_coverage_citizenship', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"CHIP follows the specified Medicaid citizenship and immigration verification process, including a reasonable opportunity period. A scanned document is only a review candidate and does not establish status.","no_match_summary":"No common citizenship or immigration document was recognized. Follow the applicable electronic verification and reasonable-opportunity process.","source_scope":"Federal baseline only; this scanner is not a government status-verification service."}',
    '42 CFR § 457.380(b)(1)',
    'Except for newborns identified in § 435.406(a)(1)(iii)(E) of this chapter, who are exempt from any requirement to verify citizenship, the agency must verify citizenship or immigration status in accordance with § 435.956(a) of this chapter and provide a reasonable opportunity period to verify such status.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000010',
    'chip-residency',
    'CHIP', 'us', 'health_coverage_residency', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["utility_bill","lease_or_rent_receipt","identity_document","tax_document","paystub"],"candidate_fields":[],"review_summary":"If the state does not accept residency self-attestation, it uses Medicaid-consistent state residency procedures. These document types are review aids only; the state procedure decides what may be used.","no_match_summary":"No common residency document was recognized. The state may accept attestation or other evidence under its procedure.","source_scope":"Federal baseline only; no particular federal document list is specified."}',
    '42 CFR § 457.380(c)',
    'If the State does not accept self-attestation of residency, the State must verify residency in accordance with § 435.956(c) of this chapter.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000011',
    'chip-age-household',
    'CHIP', 'us', 'health_coverage_household', 'any',
    '[2024-06-03,)',
    '{"candidate_document_types":["age_record","relationship_document","identity_document"],"candidate_fields":[],"review_summary":"States may use reasonable procedures for other CHIP eligibility factors, subject to the federal rules. A recognized document is only a candidate; the state plan and applicable age definition control.","no_match_summary":"No common age or household document was recognized. This scan does not decide whether a child or household member meets CHIP rules.","source_scope":"Federal baseline only; state eligibility procedures and child definitions are not encoded."}',
    '42 CFR § 457.380(e)',
    'For eligibility requirements not described in paragraphs (c) or (d) of this section, a State may adopt reasonable verification procedures, consistent with the requirements in § 435.952 of this chapter.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000025',
    'chip-immigration-verification',
    'CHIP', 'us', 'health_coverage_immigration', 'any',
    '[2017-01-01,)',
    '{"candidate_document_types":["citizenship_immigration_document"],"candidate_fields":[],"review_summary":"CHIP follows the specified Medicaid immigration-status verification process and provides a reasonable opportunity period. A scanned document is only a review candidate; it does not establish status or replace the state process.","no_match_summary":"No common immigration document was recognized. Follow the applicable electronic verification and reasonable-opportunity process.","source_scope":"Federal baseline only; this scanner is not a government status-verification service."}',
    '42 CFR § 457.380(b)(1)',
    'The agency must verify citizenship or immigration status in accordance with § 435.956(a) of this chapter and provide a reasonable opportunity period to verify such status.',
    'https://www.ecfr.gov/current/title-42/section-457.380',
    '2026-12-03'
),
(
    '70000000-0000-4000-8000-000000000012',
    'liheap-state-plan-controls-document-review',
    'LIHEAP', 'us', 'liheap_state_plan', 'any',
    '[2026-12-03,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"The federal statute permits state-specific income-verification procedures; it does not establish a universal document list. The current application has a federal LIHEAP scope only. Add and verify the applicable state or territory plan before using document scans for LIHEAP.","no_match_summary":"No LIHEAP document types are treated as verified here. The applicable state or territory plan is required before this service can assess a document.","source_scope":"Federal statute only. No state LIHEAP plan or manual has been encoded."}',
    '42 U.S.C. § 8624(j)',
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
    'IRS Form 13614-C (Rev. 10-2026), “You will need”',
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
    '26 CFR § 1.6695-2(b)(3)(i)',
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
    '26 CFR § 1.6695-2(b)(3)(i)',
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
    '26 CFR § 1.6695-2(b)(3)(i)',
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
    'Pennsylvania PTRR Proof Document Checklist, “Acceptable Proof of Age”',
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
    'Pennsylvania PTRR Proof Document Checklist, “Acceptable Proof of Permanent Disability”',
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
    'Pennsylvania PTRR Proof Document Checklist, “Acceptable Proof of Rent Paid”',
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
    'Pennsylvania PTRR Proof Document Checklist, “Acceptable Proof of Taxes Paid”',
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
    'Philadelphia LOOP, “LOOP income limits”',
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

COMMIT;
