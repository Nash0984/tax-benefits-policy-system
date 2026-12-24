BEGIN;

CREATE TABLE IF NOT EXISTS resident_upload_invitations (
    invitation_id UUID PRIMARY KEY,
    token_sha256 TEXT UNIQUE
        CHECK (token_sha256 IS NULL OR token_sha256 ~ '^[0-9a-f]{64}$'),
    recipient_email_hmac TEXT
        CHECK (recipient_email_hmac IS NULL OR recipient_email_hmac ~ '^[0-9a-f]{64}$'),
    agency_id TEXT NOT NULL
        CHECK (agency_id ~ '^[A-Za-z0-9.:_-]{1,128}$'),
    created_by_subject TEXT NOT NULL
        CHECK (length(created_by_subject) BETWEEN 1 AND 255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    redeemed_at TIMESTAMPTZ,
    redeemed_by_subject TEXT,
    revoked_at TIMESTAMPTZ,
    CHECK (expires_at > created_at),
    CHECK ((redeemed_at IS NULL) = (redeemed_by_subject IS NULL)),
    CHECK (redeemed_at IS NULL OR revoked_at IS NULL),
    CHECK ((token_sha256 IS NULL) = (recipient_email_hmac IS NULL))
);

CREATE INDEX IF NOT EXISTS resident_upload_invitations_agency_created_idx
    ON resident_upload_invitations (agency_id, created_at DESC);

CREATE INDEX IF NOT EXISTS resident_upload_invitations_active_expiry_idx
    ON resident_upload_invitations (agency_id, expires_at)
    WHERE redeemed_at IS NULL AND revoked_at IS NULL;

ALTER TABLE resident_upload_invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE resident_upload_invitations FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS resident_upload_invitations_permissive
    ON resident_upload_invitations;
CREATE POLICY resident_upload_invitations_permissive
    ON resident_upload_invitations
    AS PERMISSIVE FOR ALL TO PUBLIC
    USING (TRUE)
    WITH CHECK (TRUE);

DROP POLICY IF EXISTS resident_upload_invitations_access
    ON resident_upload_invitations;
CREATE POLICY resident_upload_invitations_access
    ON resident_upload_invitations
    AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (
        (
            current_setting('app.role_code', true) IN ('supervisor', 'platform_admin')
            AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
            AND agency_id = current_setting('app.agency_id', true)
        )
        OR (
            current_setting('app.role_code', true) = 'applicant'
            AND token_sha256 = current_setting('app.invitation_token_sha256', true)
            AND recipient_email_hmac = current_setting('app.invitation_email_hmac', true)
        )
    )
    WITH CHECK (
        (
            current_setting('app.role_code', true) IN ('supervisor', 'platform_admin')
            AND current_setting('app.aal_level', true) IN ('AAL2', 'AAL3')
            AND agency_id = current_setting('app.agency_id', true)
        )
        OR (
            current_setting('app.role_code', true) = 'applicant'
            AND token_sha256 = current_setting('app.invitation_token_sha256', true)
            AND recipient_email_hmac = current_setting('app.invitation_email_hmac', true)
        )
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON resident_upload_invitations TO policy_app_runtime;
    END IF;
END
$$;

COMMIT;
