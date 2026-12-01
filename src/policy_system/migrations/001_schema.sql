-- Bi-Temporal PostgreSQL Schema for tax-benefits-policy-system
-- Enforces GiST non-overlap across valid time (effective_period) and transaction time (recorded_period),
-- strict BIGINT integer cents / basis points / parts-per-million, per-parameter primary-source quote
-- SHA-256 verification, and an append-only audit_events trigger.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS btree_gist;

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
        'Medicaid',
        'CHIP',
        'LIHEAP',
        'EITC',
        'Child Tax Credit',
        'Additional Child Tax Credit',
        'VITA',
        'State Earned Income Tax Credit',
        'Pennsylvania Property Tax Rent Rebate Program',
        'Philadelphia Homestead Exemption',
        'Philadelphia Longtime Owner Occupants Program',
        'Philadelphia Wage Tax Refund',
        'Cross Program'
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

CREATE TABLE IF NOT EXISTS audit_events (
    event_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_role     TEXT NOT NULL CHECK (workflow_role IN (
        'caseworker', 'navigator', 'vita_preparer', 'public', 'mcp_client', 'policy_editor'
    )),
    jurisdiction_code TEXT NOT NULL,
    as_of_date        DATE NOT NULL,
    as_of_recorded    TIMESTAMPTZ NOT NULL,
    input_payload     JSONB NOT NULL,
    decision_output   JSONB NOT NULL,
    citations_used    TEXT[] NOT NULL DEFAULT '{}',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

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
