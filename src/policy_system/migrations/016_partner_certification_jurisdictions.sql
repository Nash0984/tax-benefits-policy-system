-- Partner certification covers SNAP and Medicaid, so the list of jurisdictions open to it
-- takes a program-neutral name. Apply after 014. Running it again changes nothing.
BEGIN;

DO $$
BEGIN
    IF to_regclass('partner_snap_jurisdictions') IS NOT NULL
       AND to_regclass('partner_certification_jurisdictions') IS NULL THEN
        ALTER TABLE partner_snap_jurisdictions RENAME TO partner_certification_jurisdictions;
        ALTER TABLE partner_certification_jurisdictions
            RENAME CONSTRAINT partner_snap_jurisdictions_pkey
            TO partner_certification_jurisdictions_pkey;
        ALTER TABLE partner_certification_jurisdictions
            RENAME CONSTRAINT partner_snap_jurisdictions_jurisdiction_code_fkey
            TO partner_certification_jurisdictions_jurisdiction_code_fkey;
    END IF;
END $$;

COMMIT;
