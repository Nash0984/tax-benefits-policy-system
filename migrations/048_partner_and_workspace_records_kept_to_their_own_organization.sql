-- 048: Row rules for the partner tables and the saved staff case workspaces.
-- Partner organizations and their certifications had no row rules and no grants for the
-- runtime role, so the database itself did not keep one agency's or partner's records from
-- another. Saved staff case workspaces had grants but no row rules. Each table now shows the
-- runtime role only the rows of the organization (or, with no organization, the user) that the
-- application names for the transaction. The retention job sees and deletes only certifications
-- past their delete date and not on legal hold. Removing idle workspaces and counting them all
-- go through two functions that do only that. Running the file twice changes nothing.
BEGIN;

ALTER TABLE partner_certification_jurisdictions ENABLE ROW LEVEL SECURITY;
ALTER TABLE partner_certification_jurisdictions FORCE ROW LEVEL SECURITY;
ALTER TABLE partner_organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE partner_organizations FORCE ROW LEVEL SECURITY;
ALTER TABLE partner_certifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE partner_certifications FORCE ROW LEVEL SECURITY;
ALTER TABLE staff_workspace_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_workspace_sessions FORCE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        -- The list of jurisdictions open to partner certification is read only.
        DROP POLICY IF EXISTS partner_jurisdictions_read ON partner_certification_jurisdictions;
        CREATE POLICY partner_jurisdictions_read ON partner_certification_jurisdictions
            FOR SELECT TO policy_app_runtime USING (true);
        GRANT SELECT ON partner_certification_jurisdictions TO policy_app_runtime;

        DROP POLICY IF EXISTS partner_organizations_own ON partner_organizations;
        CREATE POLICY partner_organizations_own ON partner_organizations
            AS RESTRICTIVE FOR ALL TO policy_app_runtime
            USING (
                CASE current_setting('app.role_code', true)
                    WHEN 'partner' THEN partner_org_id = current_setting('app.agency_id', true)
                    ELSE agency_org_id = current_setting('app.agency_id', true)
                END
            )
            WITH CHECK (
                CASE current_setting('app.role_code', true)
                    WHEN 'partner' THEN partner_org_id = current_setting('app.agency_id', true)
                    ELSE agency_org_id = current_setting('app.agency_id', true)
                END
            );
        DROP POLICY IF EXISTS partner_organizations_member ON partner_organizations;
        CREATE POLICY partner_organizations_member ON partner_organizations
            FOR ALL TO policy_app_runtime USING (true) WITH CHECK (true);
        GRANT SELECT, INSERT, UPDATE ON partner_organizations TO policy_app_runtime;

        DROP POLICY IF EXISTS partner_certifications_own ON partner_certifications;
        CREATE POLICY partner_certifications_own ON partner_certifications
            AS RESTRICTIVE FOR ALL TO policy_app_runtime
            USING (
                CASE current_setting('app.role_code', true)
                    WHEN 'partner' THEN partner_org_id = current_setting('app.agency_id', true)
                    WHEN 'retention_job' THEN delete_after <= now() AND NOT legal_hold
                    ELSE agency_org_id = current_setting('app.agency_id', true)
                END
            )
            WITH CHECK (
                CASE current_setting('app.role_code', true)
                    WHEN 'partner' THEN partner_org_id = current_setting('app.agency_id', true)
                    WHEN 'retention_job' THEN false
                    ELSE agency_org_id = current_setting('app.agency_id', true)
                END
            );
        DROP POLICY IF EXISTS partner_certifications_member ON partner_certifications;
        CREATE POLICY partner_certifications_member ON partner_certifications
            FOR ALL TO policy_app_runtime USING (true) WITH CHECK (true);
        GRANT SELECT, INSERT, UPDATE, DELETE ON partner_certifications TO policy_app_runtime;

        DROP POLICY IF EXISTS staff_workspace_sessions_own ON staff_workspace_sessions;
        CREATE POLICY staff_workspace_sessions_own ON staff_workspace_sessions
            AS RESTRICTIVE FOR ALL TO policy_app_runtime
            USING (
                CASE
                    WHEN organization_id IS NOT NULL
                        THEN organization_id = current_setting('app.agency_id', true)
                    ELSE owner_subject = current_setting('app.principal_sub', true)
                END
            )
            WITH CHECK (
                CASE
                    WHEN organization_id IS NOT NULL
                        THEN organization_id = current_setting('app.agency_id', true)
                    ELSE owner_subject = current_setting('app.principal_sub', true)
                END
            );
        DROP POLICY IF EXISTS staff_workspace_sessions_member ON staff_workspace_sessions;
        CREATE POLICY staff_workspace_sessions_member ON staff_workspace_sessions
            FOR ALL TO policy_app_runtime USING (true) WITH CHECK (true);
    END IF;
END $$;

-- These run as the table owner so that one statement can remove every idle workspace and
-- count them all for the site-wide session limit. They return no workspace contents.
CREATE OR REPLACE FUNCTION delete_idle_staff_workspace_sessions(idle_before timestamptz)
RETURNS integer LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    WITH removed AS (
        DELETE FROM staff_workspace_sessions WHERE last_activity < idle_before RETURNING 1
    )
    SELECT count(*)::integer FROM removed;
$$;

CREATE OR REPLACE FUNCTION count_staff_workspace_sessions()
RETURNS integer LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT count(*)::integer FROM staff_workspace_sessions;
$$;

REVOKE ALL ON FUNCTION delete_idle_staff_workspace_sessions(timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION count_staff_workspace_sessions() FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        GRANT EXECUTE ON FUNCTION delete_idle_staff_workspace_sessions(timestamptz) TO policy_app_runtime;
        GRANT EXECUTE ON FUNCTION count_staff_workspace_sessions() TO policy_app_runtime;
    END IF;
END $$;

COMMIT;
