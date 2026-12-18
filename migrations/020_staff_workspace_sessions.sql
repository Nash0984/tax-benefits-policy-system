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

COMMIT;
