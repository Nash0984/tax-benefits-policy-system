-- 019: Preserve worker inputs while jobs are active, then remove them on terminal transitions.
ALTER TABLE document_ingestion_jobs
    ADD COLUMN IF NOT EXISTS as_of_date DATE,
    ADD COLUMN IF NOT EXISTS irc_7216_consent_signed BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS state_history JSONB,
    ADD COLUMN IF NOT EXISTS document_metadata JSONB;

UPDATE document_ingestion_jobs
SET state_history = '[]'::jsonb
WHERE state_history IS NULL;

ALTER TABLE document_ingestion_jobs
    ALTER COLUMN state_history SET DEFAULT '[]'::jsonb,
    ALTER COLUMN state_history SET NOT NULL;

-- Older active rows lack the original document facts, so they must not be processed using
-- reconstructed defaults. Route them to human review rather than silently changing decisions.
UPDATE document_ingestion_jobs
SET status = 'DEAD_LETTER_NEEDS_REVIEW',
    last_error = COALESCE(
        last_error,
        'This job predates complete metadata persistence, so manual review is required.'
    ),
    locked_by_worker = NULL,
    visibility_expires_at = NULL,
    state_history = state_history || '["DEAD_LETTER_NEEDS_REVIEW"]'::jsonb,
    updated_at = now()
WHERE status IN ('AWAITING_UPLOAD', 'QUEUED', 'EXTRACTING_VLM', 'VERIFYING_CPSAT')
  AND document_metadata IS NULL;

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
