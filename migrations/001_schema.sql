-- Bi-Temporal PostgreSQL 19 Schema for Tax and Benefits Policy Navigator v4.4.0
-- Single greenfield DDL baseline (no legacy incremental ALTER TABLE migration chain):
--   1. Bi-temporal GiST non-overlap across valid time (effective_period) and transaction time (recorded_period)
--   2. Strict BIGINT integer cents / basis points / parts-per-million with SHA-256 primary-source quote attestation
--   3. IRS Pub. 1075 / IRC secs. 6103 & 7216 FTI kernel isolation & hash-chained append-only audit_events
--   4. PercepLog spatial grounding, transactional outbox queue, closed-loop QC calibration, and FNS-380-1 reviews
--   5. PostgreSQL 19 ENABLE + FORCE ROW LEVEL SECURITY (AS RESTRICTIVE on app.agency_id) across all 12 protected tables

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS btree_gist;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        CREATE ROLE policy_app_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT;
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS jurisdictions (
    code        TEXT PRIMARY KEY,
    parent_code TEXT REFERENCES jurisdictions(code),
    name        TEXT NOT NULL,
    level       TEXT NOT NULL CHECK (level IN ('federal', 'state', 'municipal', 'territory'))
);

CREATE TABLE IF NOT EXISTS policy_chapters (
    chapter_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug               TEXT NOT NULL,
    program            TEXT NOT NULL CHECK (program IN (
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
    jurisdiction_code  TEXT NOT NULL REFERENCES jurisdictions(code),
    citation           TEXT NOT NULL,
    title              TEXT NOT NULL,
    effective_period   DATERANGE NOT NULL CHECK (NOT isempty(effective_period)),
    recorded_period    TSTZRANGE NOT NULL DEFAULT tstzrange(now(), NULL, '[)'),
    public_summary     TEXT NOT NULL,
    practitioner_guide TEXT NOT NULL,
    verbatim_authority TEXT NOT NULL,
    source_url         TEXT NOT NULL,
    content_sha256     TEXT GENERATED ALWAYS AS (encode(digest(verbatim_authority, 'sha256'), 'hex')) STORED,
    fts_doc            TSVECTOR GENERATED ALWAYS AS (
        to_tsvector(
            'english',
            coalesce(program, '') || ' ' ||
            coalesce(citation, '') || ' ' ||
            coalesce(title, '') || ' ' ||
            coalesce(public_summary, '') || ' ' ||
            coalesce(practitioner_guide, '') || ' ' ||
            coalesce(verbatim_authority, '')
        )
    ) STORED,
    EXCLUDE USING gist (
        jurisdiction_code WITH =,
        slug WITH =,
        effective_period WITH &&,
        recorded_period WITH &&
    )
);

CREATE INDEX IF NOT EXISTS idx_policy_chapters_fts ON policy_chapters USING GIN (fts_doc);
CREATE INDEX IF NOT EXISTS idx_policy_chapters_lookup
    ON policy_chapters USING GIST (jurisdiction_code, effective_period, recorded_period);

CREATE TABLE IF NOT EXISTS parameters (
    param_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    chapter_id        UUID NOT NULL REFERENCES policy_chapters(chapter_id),
    jurisdiction_code TEXT NOT NULL REFERENCES jurisdictions(code),
    param_key         TEXT NOT NULL,
    dimension         TEXT NOT NULL DEFAULT 'default',
    value_int         BIGINT NOT NULL,
    unit              TEXT NOT NULL CHECK (unit IN ('cents', 'bps', 'ppm', 'count', 'boolean_int', 'months', 'years')),
    citation          TEXT NOT NULL,
    source_quote      TEXT NOT NULL,
    source_url        TEXT NOT NULL,
    checked_date      DATE NOT NULL,
    quote_sha256      TEXT NOT NULL CHECK (quote_sha256 = encode(digest(source_quote, 'sha256'), 'hex')),
    effective_period  DATERANGE NOT NULL CHECK (NOT isempty(effective_period)),
    recorded_period   TSTZRANGE NOT NULL DEFAULT tstzrange(now(), NULL, '[)'),
    status            TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'STAGED_FOR_DIFF', 'DEPRECATED')),
    agency_id         TEXT NOT NULL DEFAULT 'public_baseline',
    deprecated_after  DATE,
    EXCLUDE USING gist (
        jurisdiction_code WITH =,
        param_key WITH =,
        dimension WITH =,
        effective_period WITH &&,
        recorded_period WITH &&
    )
);

CREATE INDEX IF NOT EXISTS idx_parameters_lookup
    ON parameters USING GIST (jurisdiction_code, effective_period, recorded_period);

CREATE TABLE IF NOT EXISTS pending_agency_publications (
    publication_id          TEXT PRIMARY KEY,
    jurisdiction_code       TEXT NOT NULL REFERENCES jurisdictions(code),
    param_key               TEXT NOT NULL,
    dimension               TEXT NOT NULL DEFAULT 'default',
    pending_from            DATE NOT NULL,
    expected_release_window TEXT NOT NULL,
    governing_citation      TEXT NOT NULL,
    agency_source_url       TEXT NOT NULL,
    fail_closed_behavior    TEXT NOT NULL DEFAULT 'NO_VERIFIED_AUTHORITY'
);

CREATE TABLE IF NOT EXISTS calibration_profiles (
    profile_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id               TEXT NOT NULL,
    jurisdiction_code       TEXT NOT NULL CHECK (jurisdiction_code ~ '^[a-z]{2,4}$'),
    calibration_version     TEXT NOT NULL,
    fns_element_code        TEXT NOT NULL,
    rule_id                 TEXT NOT NULL,
    field_name              TEXT NOT NULL,
    required_subfields      TEXT[] NOT NULL DEFAULT '{}',
    sample_count            INTEGER NOT NULL CHECK (sample_count >= 0),
    error_count_over_tol    INTEGER NOT NULL CHECK (error_count_over_tol >= 0 AND error_count_over_tol <= sample_count),
    tolerance_cents         BIGINT NOT NULL DEFAULT 5900 CHECK (tolerance_cents >= 0),
    wilson_lcb_bps          INTEGER NOT NULL CHECK (wilson_lcb_bps BETWEEN 0 AND 10000),
    source_qc_window_start  DATE NOT NULL,
    source_qc_window_end    DATE NOT NULL,
    source_qc_digest_sha256 TEXT NOT NULL CHECK (length(source_qc_digest_sha256) = 64),
    doc010_floor_bps        INTEGER NOT NULL DEFAULT 4000 CHECK (doc010_floor_bps = 4000),
    doc011_threshold_bps    INTEGER NOT NULL CHECK (doc011_threshold_bps BETWEEN 7000 AND 9500),
    cliff_buffer_bps        INTEGER NOT NULL DEFAULT 500 CHECK (cliff_buffer_bps BETWEEN 0 AND 1500),
    effective_period        DATERANGE NOT NULL,
    recorded_period         TSTZRANGE NOT NULL DEFAULT tstzrange(CURRENT_TIMESTAMP, NULL, '[)'),
    created_by_sub          TEXT NOT NULL,
    CONSTRAINT cal_profiles_no_overlap EXCLUDE USING gist (
        agency_id WITH =,
        jurisdiction_code WITH =,
        rule_id WITH =,
        field_name WITH =,
        effective_period WITH &&,
        recorded_period WITH &&
    )
);

CREATE TABLE IF NOT EXISTS document_requirement_templates (
    template_id              TEXT PRIMARY KEY,
    proof_type               TEXT NOT NULL,
    jurisdiction_code        TEXT NOT NULL REFERENCES jurisdictions(code),
    applicable_programs      TEXT[] NOT NULL,
    plain_language_title     TEXT NOT NULL,
    explanation_template     TEXT NOT NULL,
    accepted_examples        TEXT[] NOT NULL,
    where_to_get             TEXT NOT NULL,
    common_mistakes          TEXT[] NOT NULL,
    citation                 TEXT NOT NULL,
    source_url               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_submissions (
    submission_id            TEXT PRIMARY KEY DEFAULT ('doc-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
    agency_id                TEXT NOT NULL DEFAULT 'pa_dhs',
    owner_sub                TEXT NOT NULL DEFAULT 'anonymous_applicant',
    confirmed_by_sub         TEXT,
    case_id                  TEXT NOT NULL,
    person_id                TEXT NOT NULL,
    jurisdiction_code        TEXT NOT NULL REFERENCES jurisdictions(code),
    document_type            TEXT NOT NULL,
    proof_type               TEXT NOT NULL,
    sha256_digest            TEXT NOT NULL CHECK (length(sha256_digest) = 64),
    mime_type                TEXT NOT NULL CHECK (mime_type IN (
        'application/pdf', 'image/png', 'image/jpeg', 'image/webp', 'application/json'
    )),
    extraction_mode          TEXT NOT NULL CHECK (extraction_mode IN (
        'multimodal_zero_ocr', 'pre_classified'
    )),
    quality_passed           BOOLEAN NOT NULL DEFAULT TRUE,
    quality_issues           TEXT[] NOT NULL DEFAULT '{}',
    confidence_bps           INTEGER NOT NULL CHECK (confidence_bps BETWEEN 0 AND 10000),
    document_effective_date  DATE,
    expiration_date          DATE,
    extracted_fields         JSONB NOT NULL DEFAULT '{}'::jsonb,
    grounded_fields          JSONB NOT NULL DEFAULT '[]'::jsonb,
    abductive_recourse       JSONB NOT NULL DEFAULT '[]'::jsonb,
    storage_bucket           TEXT,
    storage_object_key       TEXT,
    worm_retain_until        TIMESTAMPTZ,
    override_rationale_code  TEXT CHECK (
        override_rationale_code IS NULL OR override_rationale_code IN (
            'IMAGE_ARTIFACT_MISREAD',
            'EMPLOYER_COLLATERAL_CONTACT',
            'GOOD_CAUSE_42_CFR_435_952_C_3',
            'QUESTIONABLE_RESOLVED_PA_578_3',
            'VITA_SOURCE_DOC_VERIFIED'
        )
    ),
    override_hmac_sha256     TEXT,
    human_confirmed          BOOLEAN NOT NULL DEFAULT FALSE,
    confirmed_by_role        TEXT,
    review_decision          TEXT CHECK (review_decision IN ('pending', 'approve', 'reject', 'request_reupload')),
    record_payload           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fti_tax_extractions (
    fti_extraction_id          TEXT PRIMARY KEY DEFAULT ('fti-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
    agency_id                  TEXT NOT NULL DEFAULT 'pa_dhs',
    owner_sub                  TEXT NOT NULL DEFAULT 'anonymous_applicant',
    case_id                    TEXT NOT NULL,
    person_id                  TEXT NOT NULL,
    jurisdiction_code          TEXT NOT NULL REFERENCES jurisdictions(code),
    form_type                  TEXT NOT NULL CHECK (form_type IN (
        'W-2', '1099-NEC', '1099-MISC', '1099-G', 'SSA-1099', '1095-A', '1098-T', '13614-C', 'Schedule_C', 'Schedule_SE', 'ssn_card'
    )),
    tax_year                   INTEGER NOT NULL CHECK (tax_year BETWEEN 2020 AND 2035),
    masked_tin_last4           TEXT NOT NULL CHECK (masked_tin_last4 ~ '^[0-9]{4}$'),
    irc_authority_code         TEXT NOT NULL CHECK (irc_authority_code IN (
        '6103_l_7', '6103_l_21', '7216_vita'
    )),
    irc_7216_consent_signed    BOOLEAN NOT NULL DEFAULT FALSE,
    confidence_bps             INTEGER NOT NULL CHECK (confidence_bps BETWEEN 0 AND 10000),
    w2_box1_wages_cents        BIGINT NOT NULL DEFAULT 0,
    w2_box2_fed_withheld_cents BIGINT NOT NULL DEFAULT 0,
    w2_box16_state_wages_cents BIGINT NOT NULL DEFAULT 0,
    w2_box17_state_tax_cents   BIGINT NOT NULL DEFAULT 0,
    w2_box18_local_wages_cents BIGINT NOT NULL DEFAULT 0,
    w2_box19_local_tax_cents   BIGINT NOT NULL DEFAULT 0,
    w2_box20_locality          TEXT NOT NULL DEFAULT '',
    nonemployee_comp_cents     BIGINT NOT NULL DEFAULT 0,
    unemployment_or_ssa_cents  BIGINT NOT NULL DEFAULT 0,
    schedule_c_net_cents       BIGINT NOT NULL DEFAULT 0,
    schedule_c_expenses_cents  BIGINT NOT NULL DEFAULT 0,
    f1095a_slcsp_annual_cents  BIGINT NOT NULL DEFAULT 0,
    f1095a_aptc_annual_cents   BIGINT NOT NULL DEFAULT 0,
    grounded_fields            JSONB NOT NULL DEFAULT '[]'::jsonb,
    storage_bucket             TEXT,
    storage_object_key         TEXT,
    worm_retain_until          TIMESTAMPTZ,
    vita_preparer_sub          TEXT,
    vita_quality_reviewer_sub  TEXT,
    override_rationale_code    TEXT,
    override_hmac_sha256       TEXT,
    human_confirmed            BOOLEAN NOT NULL DEFAULT FALSE,
    confirmed_by_role          TEXT,
    audit_event_id             TEXT,
    record_payload             JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_vita_preparer_reviewer_sod CHECK (
        vita_preparer_sub IS NULL
        OR vita_quality_reviewer_sub IS NULL
        OR vita_preparer_sub <> vita_quality_reviewer_sub
    )
);

CREATE TABLE IF NOT EXISTS document_verdicts (
    verdict_id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id                TEXT NOT NULL DEFAULT 'pa_dhs',
    owner_sub                TEXT NOT NULL DEFAULT 'anonymous_applicant',
    target_record_id         TEXT NOT NULL,
    is_fti_record            BOOLEAN NOT NULL DEFAULT FALSE,
    jurisdiction_code        TEXT NOT NULL REFERENCES jurisdictions(code),
    as_of_date               DATE NOT NULL,
    overall_verdict          TEXT NOT NULL CHECK (overall_verdict IN ('SAT', 'UNSAT', 'NEEDS_REVIEW')),
    solver_backend           TEXT NOT NULL,
    per_program_verdicts     JSONB NOT NULL,
    accepted_citations       TEXT[] NOT NULL DEFAULT '{}',
    deficiency_traces        TEXT[] NOT NULL DEFAULT '{}',
    unsat_core               TEXT[] NOT NULL DEFAULT '{}',
    abductive_recourse       JSONB NOT NULL DEFAULT '[]'::jsonb,
    first_pass_sufficient    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agency_submissions (
    submission_id            TEXT PRIMARY KEY DEFAULT ('sub-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)),
    agency_id                TEXT NOT NULL DEFAULT 'pa_dhs',
    owner_sub                TEXT NOT NULL DEFAULT 'anonymous_applicant',
    case_id                  TEXT NOT NULL,
    jurisdiction_code        TEXT NOT NULL REFERENCES jurisdictions(code),
    portal_id                TEXT NOT NULL,
    adapter_protocol         TEXT NOT NULL CHECK (adapter_protocol IN (
        'signed_webhook_v1',
        'compass_partner_v1',
        'calsaws_api_v1',
        'tiers_partner_v1',
        'nyc_access_v1',
        'ny_mybenefits_v1',
        'abe_partner_v1',
        'mymdthink_api_v1'
    )),
    idempotency_key          TEXT NOT NULL,
    payload_sha256           TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    signature_kid            TEXT NOT NULL,
    hmac_signature_sha256    TEXT,
    ed25519_sig_b64u         TEXT NOT NULL,
    target_endpoint_url      TEXT NOT NULL,
    status                   TEXT NOT NULL CHECK (status IN (
        'PREVIEW_ONLY', 'QUEUED', 'ACCEPTED', 'REJECTED', 'FAILED'
    )),
    http_status              INTEGER,
    agency_receipt_id        TEXT,
    contains_fti             BOOLEAN NOT NULL DEFAULT FALSE,
    attempt_count            INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    last_error               TEXT,
    record_payload           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (agency_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_agency_submissions_agency_created
    ON agency_submissions (agency_id, created_at DESC);

CREATE TABLE IF NOT EXISTS user_program_scopes (
    scope_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id             TEXT NOT NULL,
    principal_sub         TEXT NOT NULL,
    program_code          TEXT NOT NULL,
    access_level          TEXT NOT NULL CHECK (access_level IN ('view', 'process', 'approve', 'admin')),
    eligibility_certified BOOLEAN NOT NULL DEFAULT FALSE,
    qc_certified          BOOLEAN NOT NULL DEFAULT FALSE,
    granted_by_sub        TEXT NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (agency_id, principal_sub, program_code)
);

CREATE TABLE IF NOT EXISTS intake_sessions (
    session_id          TEXT PRIMARY KEY CHECK (length(session_id) BETWEEN 3 AND 128),
    agency_id           TEXT NOT NULL,
    owner_sub           TEXT NOT NULL DEFAULT 'anonymous_applicant',
    jurisdiction_code   TEXT NOT NULL REFERENCES jurisdictions(code),
    as_of_date          DATE NOT NULL,
    turn_count          INTEGER NOT NULL DEFAULT 0 CHECK (turn_count >= 0),
    contains_fti        BOOLEAN NOT NULL DEFAULT FALSE,
    session_state_json  JSONB NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_intake_sessions_agency_updated
    ON intake_sessions (agency_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS case_evaluations (
    evaluation_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id             TEXT NOT NULL,
    case_id               TEXT NOT NULL,
    owner_sub             TEXT NOT NULL,
    determined_by_sub     TEXT NOT NULL,
    determined_by_role    TEXT NOT NULL,
    jurisdiction_code     TEXT NOT NULL REFERENCES jurisdictions(code),
    as_of_date            DATE NOT NULL,
    results_json          JSONB NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS hearing_appeals (
    appeal_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id             TEXT NOT NULL,
    case_id               TEXT NOT NULL,
    appellant_sub         TEXT NOT NULL,
    assigned_officer_sub  TEXT NOT NULL,
    assigned_role         TEXT NOT NULL CHECK (assigned_role IN ('hearing_officer', 'alj')),
    prior_worker_subs     TEXT[] NOT NULL DEFAULT '{}',
    status                TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'DECIDED', 'RECUSED')),
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_goldberg_v_kelly_impartial_adjudicator CHECK (
        NOT (assigned_officer_sub = ANY(prior_worker_subs))
    )
);

CREATE TABLE IF NOT EXISTS document_ingestion_jobs (
    job_id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id                  TEXT NOT NULL,
    case_id                    TEXT NOT NULL,
    person_id                  TEXT NOT NULL,
    owner_sub                  TEXT NOT NULL,
    jurisdiction_code          TEXT NOT NULL REFERENCES jurisdictions(code),
    as_of_date                 DATE,
    document_type              TEXT NOT NULL,
    is_fti                     BOOLEAN NOT NULL DEFAULT FALSE,
    irc_authority_code         TEXT CHECK (
        irc_authority_code IS NULL OR irc_authority_code IN ('6103_l_7', '6103_l_21', '7216_vita')
    ),
    irc_7216_consent_signed    BOOLEAN NOT NULL DEFAULT FALSE,
    state_history              JSONB NOT NULL DEFAULT '[]'::jsonb,
    document_metadata          JSONB,
    storage_bucket             TEXT NOT NULL,
    storage_object_key         TEXT NOT NULL UNIQUE,
    expected_mime_type         TEXT NOT NULL CHECK (expected_mime_type IN (
        'application/pdf', 'image/png', 'image/jpeg', 'image/webp'
    )),
    expected_sha256            TEXT NOT NULL CHECK (length(expected_sha256) = 64),
    max_bytes                  BIGINT NOT NULL DEFAULT 15728640 CHECK (max_bytes BETWEEN 1 AND 15728640),
    kms_key_arn                TEXT NOT NULL,
    kms_encryption_context     JSONB NOT NULL DEFAULT '{}'::jsonb,
    worm_retain_until          TIMESTAMPTZ NOT NULL,
    status                     TEXT NOT NULL CHECK (status IN (
        'AWAITING_UPLOAD',
        'QUEUED',
        'EXTRACTING_VLM',
        'VERIFYING_CPSAT',
        'COMPLETED',
        'HOLD_HITL',
        'QUARANTINED_CORRUPT',
        'DEAD_LETTER_NEEDS_REVIEW'
    )),
    priority                   INTEGER NOT NULL DEFAULT 100,
    attempt_count              INTEGER NOT NULL DEFAULT 0,
    max_attempts               INTEGER NOT NULL DEFAULT 3,
    next_attempt_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_by_worker           TEXT,
    visibility_expires_at      TIMESTAMPTZ,
    target_fields              TEXT[] NOT NULL DEFAULT '{}',
    result_record_id           TEXT,
    last_error                 TEXT,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_doc_ingestion_jobs_skip_locked
    ON document_ingestion_jobs (status, next_attempt_at, priority ASC, created_at ASC)
    WHERE status = 'QUEUED';

CREATE TABLE IF NOT EXISTS qc_case_reviews (
    review_id                     TEXT PRIMARY KEY,
    agency_id                     TEXT NOT NULL DEFAULT 'pa_dhs',
    review_number                 TEXT NOT NULL CHECK (review_number ~ '^[0-9]{6}$'),
    sample_month                  TEXT NOT NULL CHECK (sample_month ~ '^[0-9]{2}/[0-9]{4}$'),
    federal_fiscal_year           INTEGER NOT NULL CHECK (federal_fiscal_year BETWEEN 2000 AND 2100),
    jurisdiction_code             TEXT NOT NULL REFERENCES jurisdictions(code),
    state_postal_code             TEXT NOT NULL CHECK (state_postal_code IN ('PA', 'NY', 'CA', 'VA', 'DC', 'NM', 'TX')),
    state_fips_code               TEXT NOT NULL CHECK (state_fips_code IN ('42', '36', '06', '51', '11', '35', '48')),
    project_area_code             TEXT NOT NULL DEFAULT '001',
    report_type                   TEXT NOT NULL DEFAULT 'QC_ACTIVE' CHECK (report_type IN ('QC_ACTIVE', 'QC_NEGATIVE')),
    case_id                       INTEGER NOT NULL,
    hoh_name                      TEXT,
    household_size                INTEGER NOT NULL CHECK (household_size >= 1),
    contact_email                 TEXT,
    original_caseworker_sub       TEXT NOT NULL,
    qc_reviewer_sub               TEXT NOT NULL,
    agency_gross_income_cents     BIGINT NOT NULL DEFAULT 0,
    corrected_gross_income_cents  BIGINT NOT NULL DEFAULT 0,
    agency_net_income_cents       BIGINT NOT NULL DEFAULT 0,
    corrected_net_income_cents    BIGINT NOT NULL DEFAULT 0,
    agency_allotment_cents        BIGINT NOT NULL DEFAULT 0,
    correct_allotment_cents       BIGINT NOT NULL DEFAULT 0,
    variance_cents                BIGINT NOT NULL DEFAULT 0,
    tolerance_cents               BIGINT NOT NULL DEFAULT 5900,
    error_amount_cents            BIGINT NOT NULL DEFAULT 0,
    finding_type                  TEXT NOT NULL DEFAULT 'no_error' CHECK (
        finding_type IN ('overissuance', 'underissuance', 'no_error', 'not_participating', '')
    ),
    is_payment_error              BOOLEAN NOT NULL DEFAULT FALSE,
    disposition_deadline_date     DATE NOT NULL,
    completed_date                DATE,
    section_b_members             JSONB NOT NULL DEFAULT '[]'::jsonb,
    income_entries                JSONB NOT NULL DEFAULT '[]'::jsonb,
    data_questions                JSONB NOT NULL DEFAULT '[]'::jsonb,
    section_e_case_narrative      TEXT,
    section_f_worksheet_narrative TEXT,
    record_payload                JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_qc_reviewer_not_caseworker_sod CHECK (qc_reviewer_sub <> original_caseworker_sub)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_qc_case_reviews_unique_num
    ON qc_case_reviews (agency_id, federal_fiscal_year, review_number);

CREATE TABLE IF NOT EXISTS regulatory_staleness_runs (
    run_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id             TEXT NOT NULL DEFAULT 'pa_dhs',
    principal_sub         TEXT NOT NULL DEFAULT 'system_monitor',
    as_of_date            DATE NOT NULL,
    live_api_status       TEXT NOT NULL CHECK (live_api_status IN ('LIVE_VERIFIED', 'OFFLINE_SKIPPED')),
    active_param_count    INTEGER NOT NULL DEFAULT 0,
    expiring_soon_count   INTEGER NOT NULL DEFAULT 0,
    expired_count         INTEGER NOT NULL DEFAULT 0,
    stale_cfr_count       INTEGER NOT NULL DEFAULT 0,
    fr_review_count       INTEGER NOT NULL DEFAULT 0,
    report_payload        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_id           TEXT NOT NULL DEFAULT 'pa_dhs',
    principal_sub       TEXT NOT NULL DEFAULT 'system_seed',
    aal_level           TEXT NOT NULL DEFAULT 'AAL1' CHECK (aal_level IN ('AAL1', 'AAL2', 'AAL3')),
    sequence_id         BIGSERIAL UNIQUE NOT NULL,
    workflow_role       TEXT NOT NULL CHECK (workflow_role IN (
        'caseworker', 'vita_preparer', 'public', 'mcp_client', 'policy_editor'
    )),
    jurisdiction_code   TEXT NOT NULL,
    as_of_date          DATE NOT NULL,
    as_of_recorded      TIMESTAMPTZ NOT NULL,
    contains_fti        BOOLEAN NOT NULL DEFAULT FALSE,
    operational_payload JSONB NOT NULL,
    fti_payload         JSONB,
    decision_output     JSONB NOT NULL,
    citations_used      TEXT[] NOT NULL DEFAULT '{}',
    prev_event_sha256   TEXT NOT NULL,
    event_sha256        TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION compute_audit_event_chain()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    last_hash TEXT;
    canonical TEXT;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('audit_events_chain'));

    SELECT event_sha256 INTO last_hash
    FROM audit_events
    ORDER BY sequence_id DESC
    LIMIT 1;

    IF last_hash IS NULL THEN
        last_hash := repeat('0', 64);
    END IF;

    NEW.prev_event_sha256 := last_hash;
    canonical := NEW.sequence_id::text || '|' ||
                 NEW.prev_event_sha256 || '|' ||
                 NEW.workflow_role || '|' ||
                 NEW.jurisdiction_code || '|' ||
                 NEW.as_of_date::text || '|' ||
                 NEW.contains_fti::text || '|' ||
                 NEW.operational_payload::text || '|' ||
                 coalesce(NEW.fti_payload::text, '') || '|' ||
                 NEW.decision_output::text;
    NEW.event_sha256 := encode(digest(canonical, 'sha256'), 'hex');
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_events_chain ON audit_events;
CREATE TRIGGER trg_audit_events_chain
BEFORE INSERT ON audit_events
FOR EACH ROW EXECUTE FUNCTION compute_audit_event_chain();

CREATE OR REPLACE FUNCTION prevent_audit_events_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only; UPDATE and DELETE are prohibited.';
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit_events;
CREATE TRIGGER trg_audit_events_immutable
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION prevent_audit_events_mutation();

CREATE OR REPLACE VIEW v_operational_audit_events AS
SELECT
    event_id,
    agency_id,
    principal_sub,
    aal_level,
    sequence_id,
    workflow_role,
    jurisdiction_code,
    as_of_date,
    as_of_recorded,
    contains_fti,
    operational_payload,
    decision_output,
    citations_used,
    prev_event_sha256,
    event_sha256,
    created_at
FROM audit_events;

CREATE OR REPLACE VIEW v_fti_audit_events AS
SELECT *
FROM audit_events
WHERE contains_fti = TRUE;

-- ============================================================================
-- PostgreSQL 19 Row-Level Security (ENABLE + FORCE ROW LEVEL SECURITY)
-- ============================================================================

ALTER TABLE calibration_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE calibration_profiles FORCE ROW LEVEL SECURITY;

ALTER TABLE document_submissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_submissions FORCE ROW LEVEL SECURITY;

ALTER TABLE fti_tax_extractions ENABLE ROW LEVEL SECURITY;
ALTER TABLE fti_tax_extractions FORCE ROW LEVEL SECURITY;

ALTER TABLE document_verdicts ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_verdicts FORCE ROW LEVEL SECURITY;

ALTER TABLE document_ingestion_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_ingestion_jobs FORCE ROW LEVEL SECURITY;

ALTER TABLE intake_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE intake_sessions FORCE ROW LEVEL SECURITY;

ALTER TABLE case_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE case_evaluations FORCE ROW LEVEL SECURITY;

ALTER TABLE hearing_appeals ENABLE ROW LEVEL SECURITY;
ALTER TABLE hearing_appeals FORCE ROW LEVEL SECURITY;

ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;

ALTER TABLE user_program_scopes ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_program_scopes FORCE ROW LEVEL SECURITY;

ALTER TABLE qc_case_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE qc_case_reviews FORCE ROW LEVEL SECURITY;

ALTER TABLE regulatory_staleness_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulatory_staleness_runs FORCE ROW LEVEL SECURITY;

ALTER TABLE agency_submissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE agency_submissions FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS cal_profiles_agency_restrictive ON calibration_profiles;
CREATE POLICY cal_profiles_agency_restrictive ON calibration_profiles
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (agency_id = current_setting('app.agency_id', true))
    WITH CHECK (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS cal_profiles_agency_select ON calibration_profiles;
CREATE POLICY cal_profiles_agency_select ON calibration_profiles
    AS PERMISSIVE FOR SELECT TO policy_app_runtime
    USING (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_restrict_agency_doc_submissions ON document_submissions;
CREATE POLICY rls_restrict_agency_doc_submissions ON document_submissions
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (
        agency_id = current_setting('app.agency_id', true)
        OR (
            current_setting('app.role_code', true) = 'platform_admin'
            AND current_setting('app.aal_level', true) = 'AAL3'
        )
    );

DROP POLICY IF EXISTS rls_perm_doc_submissions_select ON document_submissions;
CREATE POLICY rls_perm_doc_submissions_select ON document_submissions
    FOR SELECT TO policy_app_runtime
    USING (
        (current_setting('app.role_code', true) = 'applicant' AND owner_sub = current_setting('app.principal_sub', true))
        OR (current_setting('app.role_code', true) <> 'applicant' AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3'))
    );

DROP POLICY IF EXISTS rls_perm_doc_submissions_write ON document_submissions;
CREATE POLICY rls_perm_doc_submissions_write ON document_submissions
    FOR INSERT TO policy_app_runtime
    WITH CHECK (
        agency_id = current_setting('app.agency_id', true)
        AND current_setting('app.role_code', true) <> 'qc_reviewer'
    );

DROP POLICY IF EXISTS rls_perm_doc_submissions_update ON document_submissions;
CREATE POLICY rls_perm_doc_submissions_update ON document_submissions
    FOR UPDATE TO policy_app_runtime
    USING (
        agency_id = current_setting('app.agency_id', true)
        AND current_setting('app.role_code', true) NOT IN ('applicant', 'qc_reviewer')
        AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
    );

DROP POLICY IF EXISTS rls_restrict_fti_agency_and_authority ON fti_tax_extractions;
CREATE POLICY rls_restrict_fti_agency_and_authority ON fti_tax_extractions
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (
        (
            agency_id = current_setting('app.agency_id', true)
            OR (
                current_setting('app.role_code', true) = 'platform_admin'
                AND current_setting('app.aal_level', true) = 'AAL3'
            )
        )
        AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
        AND irc_authority_code = ANY(string_to_array(coalesce(current_setting('app.irc_authority', true), ''), ','))
    );

DROP POLICY IF EXISTS rls_perm_fti_select ON fti_tax_extractions;
CREATE POLICY rls_perm_fti_select ON fti_tax_extractions
    FOR SELECT TO policy_app_runtime
    USING (current_setting('app.role_code', true) <> 'applicant');

DROP POLICY IF EXISTS rls_perm_fti_write ON fti_tax_extractions;
CREATE POLICY rls_perm_fti_write ON fti_tax_extractions
    FOR INSERT TO policy_app_runtime
    WITH CHECK (current_setting('app.role_code', true) <> 'qc_reviewer');

DROP POLICY IF EXISTS rls_perm_fti_update ON fti_tax_extractions;
CREATE POLICY rls_perm_fti_update ON fti_tax_extractions
    FOR UPDATE TO policy_app_runtime
    USING (current_setting('app.role_code', true) NOT IN ('applicant', 'qc_reviewer'));

DROP POLICY IF EXISTS rls_restrict_agency_verdicts ON document_verdicts;
CREATE POLICY rls_restrict_agency_verdicts ON document_verdicts
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_perm_verdicts_all ON document_verdicts;
CREATE POLICY rls_perm_verdicts_all ON document_verdicts
    FOR ALL TO policy_app_runtime
    USING (
        current_setting('app.role_code', true) <> 'applicant'
        OR owner_sub = current_setting('app.principal_sub', true)
    );

DROP POLICY IF EXISTS rls_restrict_agency_jobs ON document_ingestion_jobs;
CREATE POLICY rls_restrict_agency_jobs ON document_ingestion_jobs
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (
        agency_id = current_setting('app.agency_id', true)
        OR (
            current_setting('app.role_code', true) = 'platform_admin'
            AND current_setting('app.aal_level', true) = 'AAL3'
        )
    )
    WITH CHECK (
        agency_id = current_setting('app.agency_id', true)
        OR (
            current_setting('app.role_code', true) = 'platform_admin'
            AND current_setting('app.aal_level', true) = 'AAL3'
        )
    );

DROP POLICY IF EXISTS rls_perm_jobs_all ON document_ingestion_jobs;
CREATE POLICY rls_perm_jobs_all ON document_ingestion_jobs
    FOR ALL TO policy_app_runtime
    USING (
        current_setting('app.role_code', true) <> 'applicant'
        OR owner_sub = current_setting('app.principal_sub', true)
    );

DROP POLICY IF EXISTS rls_restrict_agency_intake_sessions ON intake_sessions;
CREATE POLICY rls_restrict_agency_intake_sessions ON intake_sessions
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (
        agency_id = current_setting('app.agency_id', true)
        OR (
            current_setting('app.role_code', true) = 'platform_admin'
            AND current_setting('app.aal_level', true) = 'AAL3'
        )
    )
    WITH CHECK (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_perm_intake_sessions_all ON intake_sessions;
CREATE POLICY rls_perm_intake_sessions_all ON intake_sessions
    FOR ALL TO policy_app_runtime
    USING (
        current_setting('app.role_code', true) <> 'applicant'
        OR owner_sub = current_setting('app.principal_sub', true)
    )
    WITH CHECK (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_restrict_agency_evals ON case_evaluations;
CREATE POLICY rls_restrict_agency_evals ON case_evaluations
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_perm_evals_all ON case_evaluations;
CREATE POLICY rls_perm_evals_all ON case_evaluations
    FOR ALL TO policy_app_runtime
    USING (
        current_setting('app.role_code', true) <> 'applicant'
        OR owner_sub = current_setting('app.principal_sub', true)
    );

DROP POLICY IF EXISTS rls_restrict_agency_appeals ON hearing_appeals;
CREATE POLICY rls_restrict_agency_appeals ON hearing_appeals
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_perm_appeals_all ON hearing_appeals;
CREATE POLICY rls_perm_appeals_all ON hearing_appeals
    FOR ALL TO policy_app_runtime
    USING (
        current_setting('app.role_code', true) IN ('hearing_officer', 'alj', 'supervisor', 'platform_admin')
        OR appellant_sub = current_setting('app.principal_sub', true)
    );

DROP POLICY IF EXISTS rls_restrict_agency_audit ON audit_events;
CREATE POLICY rls_restrict_agency_audit ON audit_events
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (
        (
            agency_id = current_setting('app.agency_id', true)
            OR (
                current_setting('app.role_code', true) = 'platform_admin'
                AND current_setting('app.aal_level', true) = 'AAL3'
            )
        )
        AND (
            contains_fti = FALSE
            OR (
                current_setting('app.aal_level', true) = 'AAL3'
                AND coalesce(current_setting('app.irc_authority', true), '') <> ''
            )
        )
    );

DROP POLICY IF EXISTS rls_perm_audit_select_insert ON audit_events;
CREATE POLICY rls_perm_audit_select_insert ON audit_events
    FOR ALL TO policy_app_runtime
    USING (TRUE)
    WITH CHECK (TRUE);

DROP POLICY IF EXISTS rls_restrict_agency_scopes ON user_program_scopes;
CREATE POLICY rls_restrict_agency_scopes ON user_program_scopes
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_perm_scopes_select ON user_program_scopes;
CREATE POLICY rls_perm_scopes_select ON user_program_scopes
    FOR SELECT TO policy_app_runtime
    USING (
        principal_sub = current_setting('app.principal_sub', true)
        OR current_setting('app.role_code', true) IN ('supervisor', 'program_admin', 'platform_admin')
    );

DROP POLICY IF EXISTS pol_qc_case_reviews_agency_restrictive ON qc_case_reviews;
CREATE POLICY pol_qc_case_reviews_agency_restrictive ON qc_case_reviews
    AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (
        (
            agency_id = current_setting('app.agency_id', true)
            OR (
                current_setting('app.role_code', true) = 'platform_admin'
                AND current_setting('app.aal_level', true) = 'AAL3'
            )
        )
        AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
        AND current_setting('app.role_code', true) IN (
            'qc_reviewer', 'supervisor', 'program_admin', 'platform_admin', 'agency_director'
        )
    );

DROP POLICY IF EXISTS pol_qc_case_reviews_permissive ON qc_case_reviews;
CREATE POLICY pol_qc_case_reviews_permissive ON qc_case_reviews
    AS PERMISSIVE FOR ALL TO PUBLIC
    USING (true)
    WITH CHECK (qc_reviewer_sub <> original_caseworker_sub);

DROP POLICY IF EXISTS pol_regulatory_staleness_runs_restrictive ON regulatory_staleness_runs;
CREATE POLICY pol_regulatory_staleness_runs_restrictive ON regulatory_staleness_runs
    AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (
        agency_id = current_setting('app.agency_id', true)
        AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
    );

DROP POLICY IF EXISTS pol_regulatory_staleness_runs_permissive ON regulatory_staleness_runs;
CREATE POLICY pol_regulatory_staleness_runs_permissive ON regulatory_staleness_runs
    AS PERMISSIVE FOR ALL TO PUBLIC
    USING (true);

DROP POLICY IF EXISTS rls_restrict_agency_submissions ON agency_submissions;
CREATE POLICY rls_restrict_agency_submissions ON agency_submissions
    AS RESTRICTIVE FOR ALL TO policy_app_runtime
    USING (
        agency_id = current_setting('app.agency_id', true)
        OR (
            current_setting('app.role_code', true) = 'platform_admin'
            AND current_setting('app.aal_level', true) = 'AAL3'
        )
    )
    WITH CHECK (agency_id = current_setting('app.agency_id', true));

DROP POLICY IF EXISTS rls_perm_agency_submissions_all ON agency_submissions;
CREATE POLICY rls_perm_agency_submissions_all ON agency_submissions
    FOR ALL TO policy_app_runtime
    USING (
        current_setting('app.role_code', true) <> 'applicant'
        OR owner_sub = current_setting('app.principal_sub', true)
    )
    WITH CHECK (agency_id = current_setting('app.agency_id', true));

GRANT SELECT, INSERT, UPDATE ON calibration_profiles, document_submissions, fti_tax_extractions,
    document_verdicts, document_ingestion_jobs, intake_sessions, case_evaluations, hearing_appeals,
    user_program_scopes, qc_case_reviews, regulatory_staleness_runs, agency_submissions TO policy_app_runtime;
GRANT SELECT, INSERT ON audit_events TO policy_app_runtime;
GRANT SELECT, INSERT, UPDATE ON jurisdictions, policy_chapters, parameters TO policy_app_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO policy_app_runtime;
