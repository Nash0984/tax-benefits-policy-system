-- Serialize concurrent audit_events inserts and add missing secondary indexes
-- on hot foreign-key, agency_id, and lease-reclamation predicates.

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

CREATE INDEX IF NOT EXISTS idx_parameters_chapter_id
    ON parameters (chapter_id);

CREATE INDEX IF NOT EXISTS idx_document_submissions_agency_created
    ON document_submissions (agency_id, created_at);

CREATE INDEX IF NOT EXISTS idx_fti_tax_extractions_agency_created
    ON fti_tax_extractions (agency_id, created_at);

CREATE INDEX IF NOT EXISTS idx_qc_case_reviews_agency_created
    ON qc_case_reviews (agency_id, created_at);

CREATE INDEX IF NOT EXISTS idx_audit_events_agency_created
    ON audit_events (agency_id, created_at);

CREATE INDEX IF NOT EXISTS idx_doc_ingestion_jobs_lease_reclaim
    ON document_ingestion_jobs (status, visibility_expires_at)
    WHERE status IN ('EXTRACTING_VLM', 'VERIFYING_CPSAT');
