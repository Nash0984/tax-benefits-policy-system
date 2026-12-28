-- Brand settings and the site's navigation, read from the database instead of source code.
-- Brand settings: one shared product setting saved by the platform Owner. No users,
-- organization IDs, case data or audit history.
-- Navigation: goal sections, staff task pages, tool cards and the "All tools" menu.
-- Source-policy and page data only: no household or case content.
-- Safe to run again: tables are created only when missing, navigation rows are refreshed in
-- place and saved brand settings are never overwritten.
BEGIN;

CREATE TABLE IF NOT EXISTS product_brand_settings (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    configuration JSONB NOT NULL CHECK (jsonb_typeof(configuration) = 'object'),
    revision BIGINT NOT NULL CHECK (revision > 0)
);

CREATE TABLE IF NOT EXISTS ui_goal_sections (
    path          TEXT PRIMARY KEY CHECK (path ~ '^/[a-z0-9-]+$'),
    title         TEXT NOT NULL UNIQUE,
    nav_label     TEXT NOT NULL,
    description   TEXT NOT NULL,
    related_paths JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_staff_pages (
    path  TEXT PRIMARY KEY CHECK (path ~ '^/staff/[a-z0-9-]+$'),
    title TEXT NOT NULL,
    view  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_capability_cards (
    href        TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    group_title TEXT NOT NULL,
    audience    TEXT NOT NULL,
    access      TEXT NOT NULL,
    access_type TEXT NOT NULL CHECK (access_type IN ('public', 'mixed', 'protected')),
    description TEXT NOT NULL,
    shared_into JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_workspace_nav (
    path       TEXT PRIMARY KEY,
    label      TEXT NOT NULL,
    sort_order INTEGER NOT NULL
);

INSERT INTO ui_goal_sections (path, title, nav_label, description, related_paths, sort_order) VALUES
('/benefits', 'Find benefits and tax help', 'Benefits and tax help', 'Check household programs, explore how income changes affect results, and find an official next step.', '["/documents-and-income","/understand-policy"]', 0),
('/documents-and-income', 'Check documents and income', 'Documents and income', 'Check documents against program proof requirements, correct the facts read from them and compare evidence that disagrees. Pay conversion is a separate, optional step.', '["/benefits","/case-review"]', 1),
('/understand-policy', 'Understand policy', 'Understand policy', 'Ask a source-linked question, read the manual, understand terms, and compare rules across dates.', '["/benefits","/maintain-policy"]', 2),
('/case-review', 'Review cases and quality', 'Review cases and quality', 'Inspect calculations, prepare review drafts, check cases, and complete authorized quality-control work.', '["/documents-and-income","/understand-policy"]', 3),
('/partner-certifications', 'Partner certifications', 'Partner certifications', 'Submit and track certifications, correct returned records, or review partner organizations and submissions.', '["/case-review","/understand-policy"]', 4),
('/maintain-policy', 'Maintain policy', 'Maintain policy', 'Draft and check policy revisions, verify source excerpts, publish authorized changes, and monitor policy dates.', '["/understand-policy","/case-review"]', 5)
ON CONFLICT (path) DO UPDATE SET title = EXCLUDED.title, nav_label = EXCLUDED.nav_label, description = EXCLUDED.description, related_paths = EXCLUDED.related_paths, sort_order = EXCLUDED.sort_order;

INSERT INTO ui_staff_pages (path, title, view) VALUES
('/staff/documents', 'Scan and review staff documents', 'documents'),
('/staff/case-reviews', 'Review sampled cases and corrections', 'reviews'),
('/staff/qc-exports', 'Prepare USDA SNAP quality-control exports', 'exports')
ON CONFLICT (path) DO UPDATE SET title = EXCLUDED.title, view = EXCLUDED.view;

INSERT INTO ui_capability_cards (href, title, group_title, audience, access, access_type, description, shared_into, sort_order) VALUES
('/screener', 'Check household program rules', 'Find benefits and tax help', 'Residents and professionals', 'No sign-in', 'public', 'Run the household rules and see calculations and source citations.', '["Check documents and income"]', 0),
('/tasks#referral-finder', 'Find official next steps', 'Find benefits and tax help', 'Residents and professionals', 'No sign-in', 'public', 'Find verified government links for a jurisdiction and program.', '[]', 1),
('/cliffs', 'Analyze an income change', 'Find benefits and tax help', 'Residents and professionals', 'No sign-in', 'public', 'Compare program results while changing one person''s monthly wages.', '[]', 2),
('/property-relief', 'Compare Philadelphia property relief', 'Find benefits and tax help', 'Philadelphia residents and professionals', 'No sign-in; Philadelphia facts required', 'public', 'Compare the existing Homestead and LOOP projections using property facts.', '[]', 3),
('/document-scan', 'Scan and review documents', 'Check documents and income', 'Residents and staff', 'Sign-in required to scan; pay conversion is public', 'mixed', 'Sign in to scan an authorized document. Review extracted facts, correct errors, and recheck the evidence. Pay conversion remains public and does not require an upload.', '[]', 4),
('/pay-conversion', 'Convert pay to monthly income', 'Check documents and income', 'Residents and professionals', 'No sign-in', 'public', 'Convert weekly, biweekly, twice-monthly or monthly pay with the rule trace.', '["Find benefits and tax help"]', 5),
('/documents', 'Check whether documents are enough', 'Check documents and income', 'Residents and staff', 'Sign-in required only to upload', 'mixed', 'Use samples or entered facts without sign-in. Staff sign in to upload; residents use an agency invitation. The original file is not retained, but extracted information and a review record are saved without linking them to an application.', '[]', 6),
('/tax-consent', 'Record consent to use tax information', 'Check documents and income', 'Tax filers and VITA preparers', 'No sign-in', 'public', 'Give or refuse permission for a tax site to use or share tax return information for other help. Tax preparation does not depend on this choice.', '["Find benefits and tax help"]', 7),
('/staff/documents', 'Scan and review staff documents', 'Check documents and income', 'Caseworkers and supervisors', 'Organization sign-in required', 'protected', 'Scan, confirm facts and run household rules in the session-only workspace.', '["Review cases and quality"]', 8),
('/chat', 'Ask a grounded policy question', 'Understand policy', 'Residents and professionals', 'No sign-in; model availability is shown', 'public', 'Ask about stored policy, inspect citations, and select available model modes.', '[]', 9),
('/navigator', 'Look up rules and terminology', 'Understand policy', 'Residents and professionals', 'No sign-in', 'public', 'Search the living manual, source quotes, figures and term help.', '[]', 10),
('/glossary', 'Browse the plain-language glossary', 'Understand policy', 'Residents and professionals', 'No sign-in', 'public', 'Search plain-language program terms and open the linked government sources.', '[]', 11),
('/rule-map', 'Compare rule versions', 'Understand policy', 'Residents and professionals', 'No sign-in', 'public', 'Compare policy versions and figures across dates.', '["Maintain policy"]', 12),
('/notices', 'Prepare English or Spanish notice drafts', 'Review cases and quality', 'Residents and professionals', 'No sign-in', 'public', 'Prepare English, Spanish or side-by-side notice drafts in plain language. Drafts are for review and are not agency notices.', '[]', 13),
('/proration', 'Prorate initial SNAP benefits', 'Review cases and quality', 'Residents and professionals', 'No sign-in', 'public', 'Calculate the initial-month amount with the selected proration method.', '[]', 14),
('/denial-proof', 'Check a SNAP denial proof', 'Review cases and quality', 'Residents and professionals', 'No sign-in', 'public', 'Inspect the formal proof result and violated-rule citations.', '[]', 15),
('/pre-issuance', 'Run pre-issuance quality checks', 'Review cases and quality', 'Program professionals', 'No sign-in', 'public', 'Check household calculations against an external wage match and shelter fees. This public check never authorizes issuance.', '[]', 16),
('/staff/case-reviews', 'Review sampled cases and corrections', 'Review cases and quality', 'Reviewers and supervisors', 'Organization sign-in and assigned role required', 'protected', 'Use independent review, corrective actions and supervisor session reports.', '[]', 17),
('/staff/qc-exports', 'Prepare USDA SNAP quality-control exports', 'Review cases and quality', 'Caseworkers, reviewers, supervisors and owners', 'Organization sign-in and assigned staff role required', 'protected', 'Validate and download FNS-380/380-1 Active or FNS-245 Negative files. Export inputs are transient; nothing is submitted to USDA.', '[]', 18),
('/review-queue', 'Review flagged document checks', 'Review cases and quality', 'Caseworkers and reviewers', 'Staff sign-in when sign-in is set up', 'mixed', 'Open document checks that need a person, see the marked areas on each page and record the review decision.', '["Check documents and income"]', 19),
('/staff', 'Run renewals, agency submissions and audit checks', 'Review cases and quality', 'Agency staff', 'Staff sign-in required', 'protected', 'Check renewals without a new form, prepare agency submissions and confirm the audit record is unbroken.', '[]', 20),
('/partners', 'Certify partner work hours and build portal packets', 'Partner certifications', 'Approved community partners', 'Partner sign-in required', 'protected', 'Check monthly work and service hours against the 80-hour rule, record the result in the audit log and prepare a portal packet.', '[]', 21),
('/studio#policy-monitor', 'Check policy dates and federal sources', 'Maintain policy', 'Policy users and editors', 'Stored-date checks are public; live source requests require Owner sign-in', 'mixed', 'Inspect expiring rule windows, source coverage and federal review signals.', '[]', 22),
('/studio/imported-sources', 'Compare imported policy source records', 'Maintain policy', 'Policy owners', 'Owner in the configured policy-owner organization', 'protected', 'Compare pinned source quotations, conditions, units, dates and recorded reviews with repository updates without changing policy.', '[]', 23),
('/studio#studio-access-heading', 'Draft, check and publish policy revisions', 'Maintain policy', 'Policy editors', 'Public checks; protected drafting and publication require Owner access', 'mixed', 'Review source-linked drafts, run consistency checks and publish as the Owner in the configured owner organization.', '[]', 24),
('/developer', 'Use the API, MCP and operational interfaces', 'Developer access', 'API and MCP users', 'Public and protected routes are documented separately', 'mixed', 'Find registered routes, MCP tools, setup requirements and API-only operations.', '[]', 25),
('/admin/brand-options', 'Choose product-area branding', 'Platform administration', 'Platform Owner', 'Owner sign-in in the configured platform-owner organization', 'protected', 'Select saved identity options for the application without changing policy rules or staff access.', '[]', 26)
ON CONFLICT (href) DO UPDATE SET title = EXCLUDED.title, group_title = EXCLUDED.group_title, audience = EXCLUDED.audience, access = EXCLUDED.access, access_type = EXCLUDED.access_type, description = EXCLUDED.description, shared_into = EXCLUDED.shared_into, sort_order = EXCLUDED.sort_order;

INSERT INTO ui_workspace_nav (path, label, sort_order) VALUES
('/', 'Home', 0),
('/tasks', 'All tools and workspaces', 1),
('/capabilities', 'Service coverage and access', 2),
('/screener', 'Household screener', 3),
('/chat', 'Policy questions', 4),
('/navigator', 'Policy manual', 5),
('/glossary', 'Glossary', 6),
('/rule-map', 'Compare versions', 7),
('/analysis', 'Analysis tools', 8),
('/document-scan', 'Scan and review documents', 9),
('/pay-conversion', 'Pay conversion', 10),
('/documents', 'Document checks', 11),
('/tax-consent', 'Tax information consent', 12),
('/cliffs', 'Income change comparison', 13),
('/notices', 'Draft notices', 14),
('/proration', 'Initial SNAP proration', 15),
('/denial-proof', 'Denial proof check', 16),
('/pre-issuance', 'Pre-issuance quality check', 17),
('/property-relief', 'Property relief programs', 18),
('/studio', 'Policy editor', 19),
('/studio/imported-sources', 'Imported policy source comparison', 20),
('/staff', 'Staff workspace', 21),
('/staff/documents', 'Staff document review', 22),
('/staff/case-reviews', 'Sampled cases and corrections', 23),
('/staff/qc-exports', 'USDA QC exports', 24),
('/review-queue', 'Document review queue', 25),
('/partners', 'Partner workspace', 26),
('/developer', 'API and MCP access', 27),
('/admin/brand-options', 'Platform brand administration', 28)
ON CONFLICT (path) DO UPDATE SET label = EXCLUDED.label, sort_order = EXCLUDED.sort_order;

-- 001_schema.sql creates the runtime role; a database without it keeps owner-only access.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        GRANT SELECT ON ui_goal_sections, ui_staff_pages, ui_capability_cards, ui_workspace_nav
            TO policy_app_runtime;
        GRANT SELECT, INSERT, UPDATE ON product_brand_settings TO policy_app_runtime;
    END IF;
END
$$;

COMMIT;
