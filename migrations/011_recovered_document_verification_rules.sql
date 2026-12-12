-- Reuse reviewed policy records from qc_platform, retaining source periods and references.
-- Brought from GitHub main migration 009. Apply after 010_document_verification_rules.sql.
-- The review-period start is not a claim about when the underlying law first took effect.
-- Source "effective.to" dates are inclusive; database daterange upper bounds are exclusive.
BEGIN;

-- Keep comparison and insertion atomic with respect to other policy writers.
LOCK TABLE document_verification_rules IN SHARE ROW EXCLUSIVE MODE;

CREATE TEMP TABLE recovered_document_verification_rules (
    LIKE document_verification_rules INCLUDING DEFAULTS INCLUDING GENERATED
) ON COMMIT DROP;

INSERT INTO recovered_document_verification_rules (
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
) VALUES
(
    '90000000-0000-4000-8000-000000000001',
    'snap-recertification-income-change',
    'SNAP', 'us', 'gross_nonexempt_income', 'recertification',
    '[2016-12-22,)',
    '{"candidate_document_types":["paystub","award_notice","tax_document","business_income_record"],"candidate_fields":[],"review_summary":"An income record may be relevant at recertification when the source changed or the amount changed by more than $50. Income with the same source and a change of $50 or less is not reverified unless incomplete, inaccurate, inconsistent or outdated. The scan cannot establish the prior amount, change, or exception.","no_match_summary":"No supported income record was recognized. Do not infer that verification is missing: unchanged-source income changed by $50 or less is not reverified unless the information is incomplete, inaccurate, inconsistent or outdated.","source_scope":"Federal recertification rule, not an unconditional request for new income documents. State options and the individual case remain for review. The stored start date is the source-backed period recorded in the existing rule pack.","policy_parameters":{"income_change_threshold_cents":5000},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-procedure.json","rule_id":"snap.verif.income_change_threshold_cents"}}',
    '7 CFR sec. 273.2(f)(8)(i)(A)',
    'At recertification the State agency shall verify a change in income if the source has changed or the amount has changed by more than $50.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(8)(i)(A)',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000002',
    'snap-recertification-medical-expense-change',
    'SNAP', 'us', 'medical_expense', 'recertification',
    '[2016-12-22,)',
    '{"candidate_document_types":["medical_expense"],"candidate_fields":[],"review_summary":"A medical-expense record may be relevant to previously unreported expenses or recurring medical expenses changed by more than $25 at recertification. Unchanged expenses or changes of $25 or less are not reverified unless incomplete, inaccurate, inconsistent or outdated. Review the original and the prior case information.","no_match_summary":"No medical-expense record was recognized. This is not proof that a required record is missing; previously reported expenses unchanged or changed by $25 or less are not reverified unless incomplete, inaccurate, inconsistent or outdated.","source_scope":"Federal recertification baseline. The scan cannot determine the prior expense, whether it was reported, or whether an exception applies. The start date follows the recorded rule-pack period.","policy_parameters":{"expense_change_threshold_cents":2500},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-procedure.json","rule_id":"snap.verif.expense_change_threshold_cents"}}',
    '7 CFR sec. 273.2(f)(8)(i)(A)',
    'Previously unreported medical expenses, actual utility expenses and total recurring medical expenses which have changed by more than $25 shall also be verified at recertification.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(8)(i)(A)',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000003',
    'snap-recertification-actual-utility-expense',
    'SNAP', 'us', 'utility_expense', 'recertification',
    '[2016-12-22,)',
    '{"candidate_document_types":["utility_bill"],"candidate_fields":[],"review_summary":"An actual-utility-expense record may be relevant at recertification. The scan cannot decide whether actual expenses rather than a standard allowance apply, or whether information is incomplete, inaccurate, inconsistent or outdated. Compare the claimed expense with prior information and the cited rule.","no_match_summary":"No utility bill was recognized. This does not establish that verification is missing. Unchanged actual utility expenses or changes of $25 or less are not reverified unless incomplete, inaccurate, inconsistent or outdated; a standard allowance may apply.","source_scope":"Federal rule for actual utility expenses at recertification; do not turn it into a requirement for a utility bill from every household. The start date follows the recorded rule-pack period.","policy_parameters":{"expense_change_threshold_cents":2500},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-procedure.json","rule_id":"snap.verif.expense_change_threshold_cents"}}',
    '7 CFR sec. 273.2(f)(8)(i)(A)',
    'Previously unreported medical expenses, actual utility expenses and total recurring medical expenses which have changed by more than $25 shall also be verified at recertification.',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)(8)(i)(A)',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000004',
    'snap-verification-response-period',
    'SNAP', 'us', 'verification_response_period', 'any',
    '[2016-12-22,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"Federal SNAP procedures give households at least 10 days to provide required verification.","no_match_summary":"A document scan cannot establish whether the household received the required verification period. Federal SNAP procedures give households at least 10 days. Check the request and dates; do not treat the lack of a recognized document as noncooperation.","source_scope":"A procedural protection, not a household document requirement. Expedited-service procedures require separate review. The start date is the earliest source-backed period recorded in the existing rule pack.","policy_parameters":{"minimum_response_days":10},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-procedure.json","rule_id":"snap.verif.min_days_to_provide"}}',
    '7 CFR sec. 273.2(f)',
    'The State agency must give households at least 10 days to provide required verification',
    'https://www.ecfr.gov/current/title-7/section-273.2#p-273.2(f)',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000005',
    'ny-snap-initial-verification-response-period',
    'SNAP', 'ny', 'verification_response_period', 'initial_application',
    '[2018-05-16,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"The recorded New York rule allows at least 10 calendar days after the application interview and notification of outstanding documentation.","no_match_summary":"Review the application interview date and notification of outstanding documents. The recorded New York rule allows at least 10 calendar days after those events to provide required verification; the scan cannot determine whether the period was provided.","source_scope":"Owner-approved NYCRR text recorded from Cornell LII. Comparison with the official NYCRR publisher remains unresolved in the source record because access was blocked. This is a response-period rule, not a checklist or an eligibility decision.","policy_parameters":{"minimum_response_days":10},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-state-regs-ny.json","rule_id":"snap.state.ny.verification_days_initial"}}',
    '18 NYCRR sec. 387.8',
    'at least 10 calendar days following the date of the application interview and notification of outstanding documentation to provide required verification',
    'https://www.law.cornell.edu/regulations/new-york/title-18/chapter-II/subchapter-B/article-4/part-387',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000006',
    'pa-snap-recertification-verification-response-period',
    'SNAP', 'pa', 'verification_response_period', 'recertification',
    '[1994-12-10,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"Pennsylvania allows 30 calendar days from the county assistance office''s initial request for the verification at recertification.","no_match_summary":"Check the county assistance office''s initial request date. The recorded Pennsylvania rule allows 30 calendar days from that request for recertification verification. A scan cannot establish the request date or that the response period expired.","source_scope":"Pennsylvania recertification procedure, not the federal minimum substituted for the state period. The stored quotation is an excerpt; the full context and counting event are retained in the referenced approved rule record.","policy_parameters":{"response_days":30},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-state-regs-pa.json","rule_id":"snap.state.pa.recert_verification_days"}}',
    '55 Pa. Code sec. 501.9(i)',
    'within 30 calendar days from the date of the CAO',
    'https://www.pacodeandbulletin.gov/Display/pacode?file=/secure/pacode/data/055/chapter501/chap501toc.html',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000007',
    'medicaid-renewal-available-information',
    'Medicaid', 'us', 'renewal_available_information', 'recertification',
    '[2024-11-26,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"Renew Medicaid without requesting information when reliable available data are sufficient to support continued eligibility.","no_match_summary":"Before requesting renewal documents, determine whether reliable available information is sufficient to renew Medicaid without contacting the beneficiary. A data-source response alone is not sufficient. This scan cannot determine data sufficiency.","source_scope":"Recovered federal renewal protection. The review version begins on the CMS guidance date, not the first date of the underlying obligation. State verification plans and individual coverage categories are not completely encoded.","project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/medicaid-chip-renewal.json","rule_id":"medicaid.qc.renewal.ex_parte"},"supporting_source_url":"https://www.medicaid.gov/federal-policy-guidance/downloads/cib11262024.pdf"}',
    '42 CFR sec. 435.916(a)(2), (b); CMS CIB, November 26, 2024',
    'The agency must make a redetermination of eligibility without requiring information from the individual if able to do so based on reliable information contained in the individual''s account or other more current information available to the agency',
    'https://www.ecfr.gov/current/title-42/section-435.916',
    '2026-11-29'
),
(
    '90000000-0000-4000-8000-000000000008',
    'chip-renewal-available-information',
    'CHIP', 'us', 'renewal_available_information', 'recertification',
    '[2024-11-26,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"Separate CHIP incorporates the available-information renewal procedure while retaining CHIP''s verification rules.","no_match_summary":"Before requesting renewal documents, review whether reliable available information supports renewal without beneficiary contact. Separate CHIP incorporates the renewal procedure but retains its own verification requirements. This scan cannot determine data sufficiency or eligibility.","source_scope":"Separate CHIP only; do not substitute this for CHIP-funded Medicaid procedures. The review version begins on the CMS guidance date, not the first date of the underlying obligation. State-specific verification choices remain unresolved where not encoded.","project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/medicaid-chip-renewal.json","rule_id":"chip.qc.renewal.ex_parte"},"supporting_source_url":"https://www.medicaid.gov/federal-policy-guidance/downloads/cib11262024.pdf"}',
    '42 CFR secs. 457.343, 435.916(a)(2); CMS CIB, November 26, 2024',
    U&'The renewal procedures described in \00A7 435.916 of this chapter apply equally to the State in administering a separate CHIP',
    'https://www.ecfr.gov/current/title-42/section-457.343',
    '2026-11-29'
),
(
    '90000000-0000-4000-8000-000000000009',
    'medicaid-magi-renewal-verification-response-period',
    'Medicaid', 'us', 'verification_response_period', 'recertification',
    '[2024-12-20,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"If a MAGI Medicaid renewal cannot be completed from available information, provide the prepopulated renewal form and at least 30 days to respond.","no_match_summary":"For a MAGI renewal that cannot be completed from available information, check that a prepopulated form and at least 30 days from the renewal form were provided to respond with necessary information. The scan does not establish the form date, delivery, or expiration of the response period.","source_scope":"MAGI Medicaid only. This does not encode non-MAGI implementation, reconsideration, or notice after expiration. The review version begins on the recorded CMS guidance date; it does not establish the first legal effective date.","policy_parameters":{"minimum_response_days":30},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/medicaid-chip-renewal.json","rule_id":"medicaid.qc.renewal.form.magi"},"supporting_source_url":"https://www.medicaid.gov/federal-policy-guidance/downloads/cib-12202024.pdf"}',
    '42 CFR sec. 435.916(a)(3)(i); CMS CIB, December 20, 2024',
    'At least 30 days from the date of the renewal form to respond and provide any necessary information',
    'https://www.ecfr.gov/current/title-42/section-435.916',
    '2026-11-29'
),
(
    '90000000-0000-4000-8000-000000000010',
    'chip-renewal-verification-response-period',
    'CHIP', 'us', 'verification_response_period', 'recertification',
    '[2024-12-20,)',
    '{"candidate_document_types":[],"candidate_fields":[],"review_summary":"When renewal cannot be completed from available information, separate CHIP incorporates the prepopulated renewal form and at least 30-day response procedure.","no_match_summary":"When available information is insufficient for renewal, check the prepopulated form and at least 30 days from the form to respond with necessary information. Apply separate CHIP verification, notice, and screening rules; a scan cannot determine whether the deadline was met.","source_scope":"Separate CHIP renewal procedure incorporated through 42 CFR sec. 457.343. Separate CHIP is not CHIP-funded Medicaid. State-specific choices, notice, and screening require separate review. The version starts with the recorded CMS guidance date.","policy_parameters":{"minimum_response_days":30},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/medicaid-chip-renewal.json","rule_id":"chip.qc.renewal.form"},"supporting_source_url":"https://www.ecfr.gov/current/title-42/section-457.343"}',
    '42 CFR secs. 457.343, 435.916(a)(3)(i); CMS CIB, December 20, 2024',
    'At least 30 days from the date of the renewal form to respond and provide any necessary information',
    'https://www.ecfr.gov/current/title-42/section-435.916',
    '2026-11-29'
),
(
    '90000000-0000-4000-8000-000000000011',
    'ca-snap-standard-medical-expense-evidence-2024',
    'SNAP', 'ca', 'medical_expense', 'any',
    '[2024-10-01, 2025-10-01)',
    '{"candidate_document_types":["medical_expense"],"candidate_fields":[],"review_summary":"For an eligible household with an elderly or disabled member, the recorded California demonstration uses a $150 standard medical deduction for verified monthly expenses of $35.01 to $185. Above $185, the household may verify and claim actual expenses over $35. The scan does not establish the amounts or applicability.","no_match_summary":"No medical-expense record was recognized. California''s recorded standard medical deduction depends on verified expenses and an eligible elderly or disabled member; this scan cannot decide whether evidence is unavailable or a deduction is disallowed.","source_scope":"California demonstration period October 1, 2024 through September 30, 2025 inclusive. This is a conditional expense-verification rule, not a universal document list or a federal deduction value.","policy_parameters":{"minimum_verified_expense_cents":3501,"maximum_standard_expense_cents":18500,"standard_medical_deduction_cents":15000},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-state-regs-ca.json","rule_id":"snap.state.ca.medical_standard_deduction","source_effective_to_inclusive":"2025-09-30"}}',
    'CDSS ACL 24-59, Standard Medical Deduction',
    'The SMD amount will increase to $150;',
    'https://cdss.ca.gov/Portals/9/Additional-Resources/Letters-and-Notices/ACLs/2024/24-59.pdf',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000012',
    'ca-snap-standard-medical-expense-evidence-2025',
    'SNAP', 'ca', 'medical_expense', 'any',
    '[2025-10-01, 2029-10-01)',
    '{"candidate_document_types":["medical_expense"],"candidate_fields":[],"review_summary":"For an eligible California household with an elderly or disabled member, verified monthly medical expenses of $35.01 to $185 support the $150 standard medical deduction. Above $185, the household may verify and claim actual expenses over $35. Compare the original records; document recognition does not establish the amount or eligibility.","no_match_summary":"No medical-expense record was recognized. Do not infer that required evidence is missing or a deduction is disallowed. The California demonstration depends on verified expense amounts and an eligible elderly or disabled household member.","source_scope":"Recorded extension runs October 1, 2025 through September 30, 2029 inclusive, although ACL 26-04 was issued January 15, 2026. Do not substitute the publication date for the recorded applicable period. The scan cannot establish the expense range or household status.","policy_parameters":{"minimum_verified_expense_cents":3501,"maximum_standard_expense_cents":18500,"standard_medical_deduction_cents":15000},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-state-regs-ca.json","rule_id":"snap.state.ca.medical_standard_deduction","source_effective_to_inclusive":"2029-09-30"}}',
    'CDSS ACL 26-04 (January 15, 2026), Standard Medical Deduction Demonstration Project Extension Approval',
    'households who verify medical expenses within the range of $35.01 to $185.00 per month will receive a standard medical deduction of $150',
    'https://www.cdss.ca.gov/Portals/9/Additional-Resources/Letters-and-Notices/ACLs/2026/26-04.pdf',
    '2026-10-12'
),
(
    '90000000-0000-4000-8000-000000000013',
    'va-snap-medical-expense-standard-opt-out',
    'SNAP', 'va', 'medical_expense', 'any',
    '[2024-10-01,)',
    '{"candidate_document_types":["medical_expense"],"candidate_fields":[],"review_summary":"Virginia households with more than $235 in allowable monthly medical expenses may opt out of the standard medical deduction. A medical-expense record is only a review candidate; the scan does not establish allowable amounts or select the household''s option.","no_match_summary":"No medical-expense record was recognized. The recorded Virginia rule permits an opt-out above $235 in allowable monthly expenses; this scan cannot determine the expenses, choice, or whether verification is missing.","source_scope":"Virginia procedure recorded in Part X (October 2024) and repeated in the manual effective October 1, 2025. The $235 opt-out threshold is not itself the deduction amount or a universal minimum for proving medical expenses.","policy_parameters":{"opt_out_expense_threshold_cents":23500},"project_reference":{"repository":"Nash0984/qc_platform","revision":"ac9b975e07e9293f039276e93d41f3503158d44d","path":"settings/rules/snap-state-regs-va.json","rule_id":"snap.state.va.medical_opt_out_threshold"}}',
    'Virginia DSS SNAP Manual, Vol. V, Part X (October 2024), Medical Expenses',
    'Households that incur more than $235 in allowable medical expenses per month may opt out of using the medical standard deduction',
    'https://www.dss.virginia.gov/media/vdss/benefit-programs/documents/snap/snap-manual/Part_x.pdf',
    '2026-10-12'
);

DO $$
DECLARE
    conflicting_ids TEXT;
BEGIN
    SELECT string_agg(stored.rule_id::text, ', ' ORDER BY stored.rule_id)
    INTO conflicting_ids
    FROM document_verification_rules AS stored
    JOIN recovered_document_verification_rules AS packaged USING (rule_id)
    WHERE (to_jsonb(stored) - 'recorded_period')
        IS DISTINCT FROM (to_jsonb(packaged) - 'recorded_period');

    IF conflicting_ids IS NOT NULL THEN
        RAISE EXCEPTION USING
            ERRCODE = '23505',
            MESSAGE = 'Migration 011 stopped: existing verification rules differ from packaged records',
            DETAIL = 'Conflicting rule IDs: ' || conflicting_ids,
            HINT = 'Review the differences before retrying; existing records must not be overwritten.';
    END IF;
END
$$;

INSERT INTO document_verification_rules (
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
)
SELECT
    rule_id, rule_key, program, jurisdiction_code, verification_purpose, case_stage,
    effective_period, rule_definition, citation, source_quote, source_url, checked_date
FROM recovered_document_verification_rules
ON CONFLICT (rule_id) DO NOTHING;

COMMIT;
