-- Lets the hash-chained audit ledger record evaluations made in the benefits navigator view.
-- 001_schema.sql allows caseworker, vita_preparer, public, mcp_client and policy_editor;
-- this adds navigator. It changes no policy rules or seeds and does not turn on audit logging.
-- Safe to run more than once.
BEGIN;
ALTER TABLE audit_events DROP CONSTRAINT IF EXISTS audit_events_workflow_role_check;
ALTER TABLE audit_events ADD CONSTRAINT audit_events_workflow_role_check
    CHECK (workflow_role IN (
        'caseworker', 'navigator', 'vita_preparer', 'public', 'mcp_client', 'policy_editor'
    ));
COMMIT;
