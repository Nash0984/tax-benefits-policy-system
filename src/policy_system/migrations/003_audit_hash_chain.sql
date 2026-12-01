-- Add a tamper-evident sequence to the existing audit ledger.
-- This migration changes no policy rules or seeds. It hashes existing audit entries,
-- so review its effect on existing audit data before applying it explicitly.

BEGIN;

DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit_events;

ALTER TABLE audit_events
    ADD COLUMN IF NOT EXISTS sequence_id BIGINT,
    ADD COLUMN IF NOT EXISTS prev_event_sha256 TEXT,
    ADD COLUMN IF NOT EXISTS event_sha256 TEXT;

DO $$
DECLARE
    audit_row RECORD;
    next_sequence BIGINT := 0;
    previous_hash TEXT := repeat('0', 64);
    calculated_hash TEXT;
BEGIN
    FOR audit_row IN
        SELECT
            event_id, workflow_role, jurisdiction_code, as_of_date, as_of_recorded,
            input_payload, decision_output, citations_used
        FROM audit_events
        ORDER BY created_at ASC, event_id ASC
    LOOP
        next_sequence := next_sequence + 1;
        calculated_hash := encode(
            digest(
                next_sequence::text || '|' || previous_hash || '|' ||
                audit_row.workflow_role || '|' || audit_row.jurisdiction_code || '|' ||
                audit_row.as_of_date::text || '|' ||
                to_char(
                    audit_row.as_of_recorded AT TIME ZONE 'UTC',
                    'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                ) || '|' ||
                audit_row.input_payload::text || '|' ||
                audit_row.decision_output::text || '|' ||
                audit_row.citations_used::text,
                'sha256'
            ),
            'hex'
        );
        UPDATE audit_events
        SET sequence_id = next_sequence,
            prev_event_sha256 = previous_hash,
            event_sha256 = calculated_hash
        WHERE event_id = audit_row.event_id;
        previous_hash := calculated_hash;
    END LOOP;
END $$;

ALTER TABLE audit_events
    ALTER COLUMN sequence_id SET NOT NULL,
    ALTER COLUMN prev_event_sha256 SET NOT NULL,
    ALTER COLUMN event_sha256 SET NOT NULL,
    ADD CONSTRAINT audit_events_sequence_positive CHECK (sequence_id > 0),
    ADD CONSTRAINT audit_events_hash_length CHECK (
        length(prev_event_sha256) = 64 AND length(event_sha256) = 64
    );

CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_events_sequence
    ON audit_events (sequence_id);

CREATE TRIGGER trg_audit_events_immutable
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION prevent_audit_events_mutation();

COMMIT;
