-- Apply explicitly to existing databases; this migration does not enable audit logging.
BEGIN;
ALTER TABLE audit_events DROP CONSTRAINT audit_events_workflow_role_check;
ALTER TABLE audit_events ADD CONSTRAINT audit_events_workflow_role_check
    CHECK (workflow_role IN (
        'caseworker', 'navigator', 'vita_preparer', 'public', 'mcp_client', 'policy_editor'
    ));
COMMIT;
