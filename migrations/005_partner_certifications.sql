-- Partner organizations, their monthly activity certifications, and the jurisdictions open
-- to partner certification. Partner records are separate from policy content and live only
-- in PostgreSQL. Ported from GitHub main migrations 004, 014 (jurisdiction list only) and 016,
-- with the jurisdiction list created under its final, program-neutral name.
-- Running it again changes nothing.
BEGIN;

CREATE TABLE IF NOT EXISTS partner_certification_jurisdictions (
    jurisdiction_code TEXT PRIMARY KEY REFERENCES jurisdictions(code)
);

INSERT INTO partner_certification_jurisdictions (jurisdiction_code) VALUES
    ('pa'),
    ('phl'),
    ('ny'),
    ('nyc'),
    ('ca'),
    ('va'),
    ('dc'),
    ('nm'),
    ('tx'),
    ('me')
ON CONFLICT (jurisdiction_code) DO NOTHING;

CREATE TABLE IF NOT EXISTS partner_organizations (
    agency_org_id TEXT NOT NULL,
    partner_org_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    jurisdiction TEXT NOT NULL REFERENCES jurisdictions(code),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'suspended')),
    retention_months INTEGER NOT NULL CHECK (retention_months BETWEEN 36 AND 1200),
    retention_basis TEXT NOT NULL CHECK (length(retention_basis) BETWEEN 1 AND 2000),
    verification_basis TEXT,
    approved_by TEXT,
    PRIMARY KEY (agency_org_id, partner_org_id)
);

CREATE TABLE IF NOT EXISTS partner_certifications (
    certification_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agency_org_id TEXT NOT NULL,
    partner_org_id TEXT NOT NULL,
    request_id UUID NOT NULL,
    created_by TEXT NOT NULL,
    submitted_by TEXT NOT NULL,
    facts JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'needs_correction')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    review_history JSONB NOT NULL DEFAULT '[]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delete_after TIMESTAMPTZ NOT NULL,
    legal_hold BOOLEAN NOT NULL DEFAULT false,
    UNIQUE (agency_org_id, partner_org_id, request_id),
    FOREIGN KEY (agency_org_id, partner_org_id)
        REFERENCES partner_organizations(agency_org_id, partner_org_id)
);
CREATE INDEX IF NOT EXISTS partner_certifications_agency
    ON partner_certifications (agency_org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS partner_certifications_partner
    ON partner_certifications (partner_org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS partner_certifications_expiry
    ON partner_certifications (delete_after) WHERE NOT legal_hold;

COMMIT;
