-- Staff case workspace records persisted in PostgreSQL so workflows survive restarts.
-- Running this migration again changes nothing.
BEGIN;

CREATE TABLE IF NOT EXISTS staff_workspace_sessions (
    workspace_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE,
    organization_id TEXT,
    owner_subject TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_activity TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_state JSONB NOT NULL DEFAULT '{"intakes": {}, "documents": {}, "corrective_actions": []}'::jsonb
);

CREATE INDEX IF NOT EXISTS staff_workspace_sessions_org_idx
    ON staff_workspace_sessions (organization_id)
    WHERE organization_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS staff_workspace_sessions_last_activity_idx
    ON staff_workspace_sessions (last_activity);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON staff_workspace_sessions TO policy_app_runtime;
    END IF;
END $$;

-- Align document_ingestion_jobs RLS with approved AAL2+ Owner cross-agency access.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime')
       AND to_regclass('public.document_ingestion_jobs') IS NOT NULL THEN
        DROP POLICY IF EXISTS rls_restrict_agency_jobs ON document_ingestion_jobs;
        CREATE POLICY rls_restrict_agency_jobs ON document_ingestion_jobs
            AS RESTRICTIVE FOR ALL TO policy_app_runtime
            USING (
                agency_id = current_setting('app.agency_id', true)
                OR (
                    current_setting('app.role_code', true) = 'platform_admin'
                    AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
                )
            )
            WITH CHECK (
                agency_id = current_setting('app.agency_id', true)
                OR (
                    current_setting('app.role_code', true) = 'platform_admin'
                    AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
                )
            );
    END IF;
END $$;

COMMIT;
