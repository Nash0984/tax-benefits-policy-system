-- Imported rules corpus records, stored once per pinned source revision.
-- Source-policy data only: no household or case content.
-- Ported from GitHub main migration 011 (table renamed in plain words).
BEGIN;

CREATE TABLE IF NOT EXISTS imported_rule_records (
    source_revision TEXT NOT NULL CHECK (source_revision ~ '^[0-9a-f]{40,64}$'),
    collection TEXT NOT NULL CHECK (collection IN (
        'registered', 'alternate_rules', 'legacy_axioms', 'formal_adapter',
        'parameters', 'program_catalog', 'parameter_files', 'source_files'
    )),
    item_id TEXT NOT NULL,
    item_digest TEXT NOT NULL CHECK (item_digest ~ '^sha256:[0-9a-f]{64}$'),
    source_digest TEXT NOT NULL CHECK (source_digest ~ '^sha256:[0-9a-f]{64}$'),
    source_repository TEXT NOT NULL,
    archive_digest TEXT NOT NULL CHECK (archive_digest ~ '^sha256:[0-9a-f]{64}$'),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    source_record JSONB NOT NULL CHECK (coalesce(
        jsonb_typeof(source_record) = 'object'
        AND source_record->>'item_id' = item_id
        AND source_record->>'collection' = collection
        AND source_record->>'source_record_digest' = source_digest,
        false
    )),
    PRIMARY KEY (source_revision, collection, item_id)
);

REVOKE ALL ON imported_rule_records FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        GRANT SELECT, INSERT ON imported_rule_records TO policy_app_runtime;
    END IF;
END
$$;

COMMIT;
