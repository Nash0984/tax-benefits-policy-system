-- 052: Evaluate current_setting() once per statement in RLS policies (InitPlan)
-- and add secondary indexes on agency_id, case_id, owner_sub, and lookup predicates.
-- Safe to run repeatedly on clean or existing databases.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        IF to_regclass('public.calibration_profiles') IS NOT NULL THEN
            DROP POLICY IF EXISTS cal_profiles_agency_restrictive ON calibration_profiles;
            CREATE POLICY cal_profiles_agency_restrictive ON calibration_profiles
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (agency_id = (SELECT current_setting('app.agency_id', true)))
                WITH CHECK (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS cal_profiles_agency_select ON calibration_profiles;
            CREATE POLICY cal_profiles_agency_select ON calibration_profiles
                AS PERMISSIVE FOR SELECT TO policy_app_runtime
                USING (agency_id = (SELECT current_setting('app.agency_id', true)));
        END IF;

        IF to_regclass('public.document_submissions') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_doc_submissions ON document_submissions;
            CREATE POLICY rls_restrict_agency_doc_submissions ON document_submissions
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    OR (
                        (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                        AND (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                    )
                );

            DROP POLICY IF EXISTS rls_perm_doc_submissions_select ON document_submissions;
            CREATE POLICY rls_perm_doc_submissions_select ON document_submissions
                FOR SELECT TO policy_app_runtime
                USING (
                    (
                        (SELECT current_setting('app.role_code', true)) = 'applicant'
                        AND owner_sub = (SELECT current_setting('app.principal_sub', true))
                    )
                    OR (
                        (SELECT current_setting('app.role_code', true)) <> 'applicant'
                        AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                    )
                );

            DROP POLICY IF EXISTS rls_perm_doc_submissions_write ON document_submissions;
            CREATE POLICY rls_perm_doc_submissions_write ON document_submissions
                FOR INSERT TO policy_app_runtime
                WITH CHECK (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    AND (SELECT current_setting('app.role_code', true)) <> 'qc_reviewer'
                );

            DROP POLICY IF EXISTS rls_perm_doc_submissions_update ON document_submissions;
            CREATE POLICY rls_perm_doc_submissions_update ON document_submissions
                FOR UPDATE TO policy_app_runtime
                USING (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    AND (SELECT current_setting('app.role_code', true)) NOT IN ('applicant', 'qc_reviewer')
                    AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                );
        END IF;

        IF to_regclass('public.fti_tax_extractions') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_fti_agency_and_authority ON fti_tax_extractions;
            CREATE POLICY rls_restrict_fti_agency_and_authority ON fti_tax_extractions
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    (
                        agency_id = (SELECT current_setting('app.agency_id', true))
                        OR (
                            (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                            AND (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                        )
                    )
                    AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                    AND irc_authority_code = ANY(
                        string_to_array(coalesce((SELECT current_setting('app.irc_authority', true)), ''), ',')
                    )
                );

            DROP POLICY IF EXISTS rls_perm_fti_select ON fti_tax_extractions;
            CREATE POLICY rls_perm_fti_select ON fti_tax_extractions
                FOR SELECT TO policy_app_runtime
                USING ((SELECT current_setting('app.role_code', true)) <> 'applicant');

            DROP POLICY IF EXISTS rls_perm_fti_write ON fti_tax_extractions;
            CREATE POLICY rls_perm_fti_write ON fti_tax_extractions
                FOR INSERT TO policy_app_runtime
                WITH CHECK ((SELECT current_setting('app.role_code', true)) <> 'qc_reviewer');

            DROP POLICY IF EXISTS rls_perm_fti_update ON fti_tax_extractions;
            CREATE POLICY rls_perm_fti_update ON fti_tax_extractions
                FOR UPDATE TO policy_app_runtime
                USING ((SELECT current_setting('app.role_code', true)) NOT IN ('applicant', 'qc_reviewer'));
        END IF;

        IF to_regclass('public.document_verdicts') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_verdicts ON document_verdicts;
            CREATE POLICY rls_restrict_agency_verdicts ON document_verdicts
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS rls_perm_verdicts_all ON document_verdicts;
            CREATE POLICY rls_perm_verdicts_all ON document_verdicts
                FOR ALL TO policy_app_runtime
                USING (
                    (SELECT current_setting('app.role_code', true)) <> 'applicant'
                    OR owner_sub = (SELECT current_setting('app.principal_sub', true))
                );
        END IF;

        IF to_regclass('public.document_ingestion_jobs') IS NOT NULL THEN
            -- Preserves migration 020's AAL2/AAL3 rule for platform_admin cross-agency access.
            DROP POLICY IF EXISTS rls_restrict_agency_jobs ON document_ingestion_jobs;
            CREATE POLICY rls_restrict_agency_jobs ON document_ingestion_jobs
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    OR (
                        (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                        AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                    )
                )
                WITH CHECK (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    OR (
                        (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                        AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                    )
                );

            DROP POLICY IF EXISTS rls_perm_jobs_all ON document_ingestion_jobs;
            CREATE POLICY rls_perm_jobs_all ON document_ingestion_jobs
                FOR ALL TO policy_app_runtime
                USING (
                    (SELECT current_setting('app.role_code', true)) <> 'applicant'
                    OR owner_sub = (SELECT current_setting('app.principal_sub', true))
                );
        END IF;

        IF to_regclass('public.intake_sessions') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_intake_sessions ON intake_sessions;
            CREATE POLICY rls_restrict_agency_intake_sessions ON intake_sessions
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    OR (
                        (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                        AND (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                    )
                )
                WITH CHECK (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS rls_perm_intake_sessions_all ON intake_sessions;
            CREATE POLICY rls_perm_intake_sessions_all ON intake_sessions
                FOR ALL TO policy_app_runtime
                USING (
                    (SELECT current_setting('app.role_code', true)) <> 'applicant'
                    OR owner_sub = (SELECT current_setting('app.principal_sub', true))
                )
                WITH CHECK (agency_id = (SELECT current_setting('app.agency_id', true)));
        END IF;

        IF to_regclass('public.case_evaluations') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_evals ON case_evaluations;
            CREATE POLICY rls_restrict_agency_evals ON case_evaluations
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS rls_perm_evals_all ON case_evaluations;
            CREATE POLICY rls_perm_evals_all ON case_evaluations
                FOR ALL TO policy_app_runtime
                USING (
                    (SELECT current_setting('app.role_code', true)) <> 'applicant'
                    OR owner_sub = (SELECT current_setting('app.principal_sub', true))
                );
        END IF;

        IF to_regclass('public.hearing_appeals') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_appeals ON hearing_appeals;
            CREATE POLICY rls_restrict_agency_appeals ON hearing_appeals
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS rls_perm_appeals_all ON hearing_appeals;
            CREATE POLICY rls_perm_appeals_all ON hearing_appeals
                FOR ALL TO policy_app_runtime
                USING (
                    (SELECT current_setting('app.role_code', true)) IN ('hearing_officer', 'alj', 'supervisor', 'platform_admin')
                    OR appellant_sub = (SELECT current_setting('app.principal_sub', true))
                );
        END IF;

        IF to_regclass('public.audit_events') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_audit ON audit_events;
            CREATE POLICY rls_restrict_agency_audit ON audit_events
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    (
                        agency_id = (SELECT current_setting('app.agency_id', true))
                        OR (
                            (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                            AND (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                        )
                    )
                    AND (
                        contains_fti = FALSE
                        OR (
                            (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                            AND coalesce((SELECT current_setting('app.irc_authority', true)), '') <> ''
                        )
                    )
                );
        END IF;

        IF to_regclass('public.user_program_scopes') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_scopes ON user_program_scopes;
            CREATE POLICY rls_restrict_agency_scopes ON user_program_scopes
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS rls_perm_scopes_select ON user_program_scopes;
            CREATE POLICY rls_perm_scopes_select ON user_program_scopes
                FOR SELECT TO policy_app_runtime
                USING (
                    principal_sub = (SELECT current_setting('app.principal_sub', true))
                    OR (SELECT current_setting('app.role_code', true)) IN ('supervisor', 'program_admin', 'platform_admin')
                );
        END IF;

        IF to_regclass('public.agency_submissions') IS NOT NULL THEN
            DROP POLICY IF EXISTS rls_restrict_agency_submissions ON agency_submissions;
            CREATE POLICY rls_restrict_agency_submissions ON agency_submissions
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    OR (
                        (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                        AND (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                    )
                )
                WITH CHECK (agency_id = (SELECT current_setting('app.agency_id', true)));

            DROP POLICY IF EXISTS rls_perm_agency_submissions_all ON agency_submissions;
            CREATE POLICY rls_perm_agency_submissions_all ON agency_submissions
                FOR ALL TO policy_app_runtime
                USING (
                    (SELECT current_setting('app.role_code', true)) <> 'applicant'
                    OR owner_sub = (SELECT current_setting('app.principal_sub', true))
                )
                WITH CHECK (agency_id = (SELECT current_setting('app.agency_id', true)));
        END IF;

        IF to_regclass('public.partner_organizations') IS NOT NULL THEN
            DROP POLICY IF EXISTS partner_organizations_own ON partner_organizations;
            CREATE POLICY partner_organizations_own ON partner_organizations
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    CASE (SELECT current_setting('app.role_code', true))
                        WHEN 'partner' THEN partner_org_id = (SELECT current_setting('app.agency_id', true))
                        ELSE agency_org_id = (SELECT current_setting('app.agency_id', true))
                    END
                )
                WITH CHECK (
                    CASE (SELECT current_setting('app.role_code', true))
                        WHEN 'partner' THEN partner_org_id = (SELECT current_setting('app.agency_id', true))
                        ELSE agency_org_id = (SELECT current_setting('app.agency_id', true))
                    END
                );
        END IF;

        IF to_regclass('public.partner_certifications') IS NOT NULL THEN
            DROP POLICY IF EXISTS partner_certifications_own ON partner_certifications;
            CREATE POLICY partner_certifications_own ON partner_certifications
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    CASE (SELECT current_setting('app.role_code', true))
                        WHEN 'partner' THEN partner_org_id = (SELECT current_setting('app.agency_id', true))
                        WHEN 'retention_job' THEN delete_after <= now() AND NOT legal_hold
                        ELSE agency_org_id = (SELECT current_setting('app.agency_id', true))
                    END
                )
                WITH CHECK (
                    CASE (SELECT current_setting('app.role_code', true))
                        WHEN 'partner' THEN partner_org_id = (SELECT current_setting('app.agency_id', true))
                        WHEN 'retention_job' THEN false
                        ELSE agency_org_id = (SELECT current_setting('app.agency_id', true))
                    END
                );
        END IF;

        IF to_regclass('public.staff_workspace_sessions') IS NOT NULL THEN
            DROP POLICY IF EXISTS staff_workspace_sessions_own ON staff_workspace_sessions;
            CREATE POLICY staff_workspace_sessions_own ON staff_workspace_sessions
                AS RESTRICTIVE FOR ALL TO policy_app_runtime
                USING (
                    CASE
                        WHEN organization_id IS NOT NULL
                            THEN organization_id = (SELECT current_setting('app.agency_id', true))
                        ELSE owner_subject = (SELECT current_setting('app.principal_sub', true))
                    END
                )
                WITH CHECK (
                    CASE
                        WHEN organization_id IS NOT NULL
                            THEN organization_id = (SELECT current_setting('app.agency_id', true))
                        ELSE owner_subject = (SELECT current_setting('app.principal_sub', true))
                    END
                );
        END IF;
    END IF;

    IF to_regclass('public.qc_case_reviews') IS NOT NULL THEN
        DROP POLICY IF EXISTS pol_qc_case_reviews_agency_restrictive ON qc_case_reviews;
        CREATE POLICY pol_qc_case_reviews_agency_restrictive ON qc_case_reviews
            AS RESTRICTIVE FOR ALL TO PUBLIC
            USING (
                (
                    agency_id = (SELECT current_setting('app.agency_id', true))
                    OR (
                        (SELECT current_setting('app.role_code', true)) = 'platform_admin'
                        AND (SELECT current_setting('app.aal_level', true)) = 'AAL3'
                    )
                )
                AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                AND (SELECT current_setting('app.role_code', true)) IN (
                    'qc_reviewer', 'supervisor', 'program_admin', 'platform_admin', 'agency_director'
                )
            );
    END IF;

    IF to_regclass('public.regulatory_staleness_runs') IS NOT NULL THEN
        DROP POLICY IF EXISTS pol_regulatory_staleness_runs_restrictive ON regulatory_staleness_runs;
        CREATE POLICY pol_regulatory_staleness_runs_restrictive ON regulatory_staleness_runs
            AS RESTRICTIVE FOR ALL TO PUBLIC
            USING (
                agency_id = (SELECT current_setting('app.agency_id', true))
                AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
            );
    END IF;

    IF to_regclass('public.resident_upload_invitations') IS NOT NULL THEN
        DROP POLICY IF EXISTS resident_upload_invitations_access ON resident_upload_invitations;
        CREATE POLICY resident_upload_invitations_access
            ON resident_upload_invitations
            AS RESTRICTIVE FOR ALL TO PUBLIC
            USING (
                (
                    (SELECT current_setting('app.role_code', true)) IN ('supervisor', 'platform_admin')
                    AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                    AND agency_id = (SELECT current_setting('app.agency_id', true))
                )
                OR (
                    (SELECT current_setting('app.role_code', true)) = 'applicant'
                    AND token_sha256 = (SELECT current_setting('app.invitation_token_sha256', true))
                    AND recipient_email_hmac = (SELECT current_setting('app.invitation_email_hmac', true))
                    AND revoked_at IS NULL
                    AND expires_at > now()
                )
            )
            WITH CHECK (
                (
                    (SELECT current_setting('app.role_code', true)) IN ('supervisor', 'platform_admin')
                    AND (SELECT current_setting('app.aal_level', true)) IN ('AAL2', 'AAL3')
                    AND agency_id = (SELECT current_setting('app.agency_id', true))
                )
            );
    END IF;
END $$;

-- Secondary indexes on RLS filter and common lookup predicates.
DO $$
BEGIN
    IF to_regclass('public.document_submissions') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_document_submissions_agency_case
            ON document_submissions (agency_id, case_id);
        CREATE INDEX IF NOT EXISTS idx_document_submissions_agency_owner
            ON document_submissions (agency_id, owner_sub);
        CREATE INDEX IF NOT EXISTS idx_document_submissions_review_queue
            ON document_submissions (agency_id, review_decision, created_at DESC)
            WHERE review_decision IS NOT NULL;
    END IF;

    IF to_regclass('public.fti_tax_extractions') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_fti_tax_extractions_agency_case
            ON fti_tax_extractions (agency_id, case_id);
        CREATE INDEX IF NOT EXISTS idx_fti_tax_extractions_agency_owner
            ON fti_tax_extractions (agency_id, owner_sub);
    END IF;

    IF to_regclass('public.document_verdicts') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_document_verdicts_agency_target
            ON document_verdicts (agency_id, target_record_id);
        CREATE INDEX IF NOT EXISTS idx_document_verdicts_agency_owner
            ON document_verdicts (agency_id, owner_sub);
    END IF;

    IF to_regclass('public.document_ingestion_jobs') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_doc_ingestion_jobs_agency_created
            ON document_ingestion_jobs (agency_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_doc_ingestion_jobs_agency_owner
            ON document_ingestion_jobs (agency_id, owner_sub);
        CREATE INDEX IF NOT EXISTS idx_doc_ingestion_jobs_agency_case
            ON document_ingestion_jobs (agency_id, case_id);
    END IF;

    IF to_regclass('public.case_evaluations') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_case_evaluations_agency_case
            ON case_evaluations (agency_id, case_id);
        CREATE INDEX IF NOT EXISTS idx_case_evaluations_agency_owner
            ON case_evaluations (agency_id, owner_sub);
    END IF;

    IF to_regclass('public.hearing_appeals') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_hearing_appeals_agency_case
            ON hearing_appeals (agency_id, case_id);
        CREATE INDEX IF NOT EXISTS idx_hearing_appeals_agency_appellant
            ON hearing_appeals (agency_id, appellant_sub);
    END IF;

    IF to_regclass('public.regulatory_staleness_runs') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_regulatory_staleness_runs_agency_created
            ON regulatory_staleness_runs (agency_id, created_at DESC);
    END IF;

    IF to_regclass('public.calibration_profiles') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_calibration_profiles_agency_jur
            ON calibration_profiles (agency_id, jurisdiction_code);
    END IF;

    IF to_regclass('public.staff_workspace_sessions') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_staff_workspace_sessions_owner_no_org
            ON staff_workspace_sessions (owner_subject)
            WHERE organization_id IS NULL;
    END IF;

    IF to_regclass('public.partner_organizations') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_partner_organizations_partner_id
            ON partner_organizations (partner_org_id);
    END IF;
END $$;

COMMIT;
