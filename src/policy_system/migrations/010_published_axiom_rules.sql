-- Local operative axiom revisions only. No source imports or approval claims
-- are seeded as published policy. Apply through the normal migration process.
BEGIN;

CREATE TABLE IF NOT EXISTS published_axiom_rules (
    local_revision_id TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL,
    program_code TEXT NOT NULL,
    jurisdiction_code TEXT NOT NULL REFERENCES jurisdictions(code),
    version INTEGER NOT NULL CHECK (version > 0),
    effective_period DATERANGE NOT NULL CHECK (
        NOT isempty(effective_period) AND NOT lower_inf(effective_period)
    ),
    recorded_period TSTZRANGE NOT NULL CHECK (
        NOT isempty(recorded_period) AND NOT lower_inf(recorded_period)
        AND lower_inc(recorded_period) AND NOT upper_inc(recorded_period)
    ),
    rule_record JSONB NOT NULL CHECK (coalesce((
        jsonb_typeof(rule_record) = 'object'
        AND rule_record ?& ARRAY[
            'local_revision_id', 'rule_id', 'program_code', 'jurisdiction_code',
            'version', 'approved_by', 'publication_id', 'authority_evidence_digest',
            'effective_from', 'recorded_from', 'approved_at'
        ]
        AND rule_record->>'local_revision_id' = local_revision_id
        AND rule_record->>'rule_id' = rule_id
        AND rule_record->>'program_code' = program_code
        AND rule_record->>'jurisdiction_code' = jurisdiction_code
        AND (rule_record->>'version')::integer = version
        AND coalesce(length(rule_record->>'approved_by') > 0, false)
        AND coalesce(length(rule_record->>'publication_id') > 0, false)
        AND coalesce(
            rule_record->>'authority_evidence_digest' ~ '^sha256:[0-9a-f]{64}$', false
        )
        AND (rule_record->>'effective_from')::date = lower(effective_period)
        AND (rule_record->>'effective_to')::date IS NOT DISTINCT FROM upper(effective_period)
        AND (rule_record->>'recorded_from')::timestamptz = lower(recorded_period)
        AND (rule_record->>'recorded_to')::timestamptz
            IS NOT DISTINCT FROM upper(recorded_period)
        AND (rule_record->>'approved_at')::timestamptz <= lower(recorded_period)
    ), false)),
    EXCLUDE USING gist (
        jurisdiction_code WITH =,
        program_code WITH =,
        rule_id WITH =,
        effective_period WITH &&,
        recorded_period WITH &&
    )
);

REVOKE ALL ON published_axiom_rules FROM PUBLIC;

COMMIT;
