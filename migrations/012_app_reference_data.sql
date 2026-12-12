-- Reference data the application reads from the database instead of source code:
-- navigation, task cards, staff pages and the jurisdictions open to partner certification.
-- Source-policy data only: no household or case content.
-- Brought from GitHub main migration 014. The partner jurisdiction list takes the name GitHub
-- main 016 gave it (partner_certification_jurisdictions), because partner certification
-- covers SNAP and Medicaid.
BEGIN;

CREATE TABLE IF NOT EXISTS ui_goal_sections (
    path          TEXT PRIMARY KEY CHECK (path ~ '^/[a-z0-9-]+$'),
    title         TEXT NOT NULL UNIQUE,
    nav_label     TEXT NOT NULL,
    description   TEXT NOT NULL,
    related_paths JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order    INTEGER NOT NULL UNIQUE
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
    sort_order  INTEGER NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS ui_workspace_nav (
    path       TEXT PRIMARY KEY,
    label      TEXT NOT NULL,
    sort_order INTEGER NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS partner_certification_jurisdictions (
    jurisdiction_code TEXT PRIMARY KEY REFERENCES jurisdictions(code)
);

INSERT INTO ui_goal_sections (path, title, nav_label, description, related_paths, sort_order) VALUES
('/benefits', 'Find benefits and tax help', 'Benefits and tax help', 'Check household programs, explore how income changes affect results, and find an official next step.', '["/documents-and-income","/understand-policy"]', 0),
('/documents-and-income', 'Check documents and income', 'Documents and income', 'Check documents against program verification requirements, review and correct extracted facts, and compare conflicting evidence. Pay conversion is a separate optional step.', '["/benefits","/case-review"]', 1),
('/understand-policy', 'Understand policy', 'Understand policy', 'Ask a source-linked question, read the manual, understand terms, and compare rules across dates.', '["/benefits","/maintain-policy"]', 2),
('/case-review', 'Review cases and quality', 'Review cases and quality', 'Inspect calculations, prepare review drafts, check cases, and complete authorized quality-control work.', '["/documents-and-income","/understand-policy"]', 3),
('/partner-certifications', 'Partner certifications', 'Partner certifications', 'Submit and track certifications, correct returned records, or review partner organizations and submissions.', '["/case-review","/understand-policy"]', 4),
('/maintain-policy', 'Maintain policy', 'Maintain policy', 'Draft and check policy revisions, verify source excerpts, publish authorized changes, and monitor policy dates.', '["/understand-policy","/case-review"]', 5);

INSERT INTO ui_staff_pages (path, title, view) VALUES
('/staff/documents', 'Scan and review staff documents', 'documents'),
('/staff/case-reviews', 'Review sampled cases and corrections', 'reviews'),
('/staff/qc-exports', 'Prepare USDA SNAP quality-control exports', 'exports');

INSERT INTO ui_capability_cards (href, title, group_title, audience, access, access_type, description, shared_into, sort_order) VALUES
('/screener', 'Check household program rules', 'Find benefits and tax help', 'Residents and professionals', 'No sign-in', 'public', 'Run the household rules and see calculations and source citations.', '["Check documents and income"]', 0),
('/tasks#referral-finder', 'Find official next steps', 'Find benefits and tax help', 'Residents and professionals', 'No sign-in', 'public', 'Find verified government links for a jurisdiction and program.', '[]', 1),
('/cliffs', 'Analyze an income change', 'Find benefits and tax help', 'Residents and professionals', 'No sign-in', 'public', 'Compare program results while changing one person''s monthly wages.', '[]', 2),
('/property-relief', 'Compare Philadelphia property relief', 'Find benefits and tax help', 'Philadelphia residents and professionals', 'No sign-in; Philadelphia facts required', 'public', 'Compare the existing Homestead and LOOP projections using property facts.', '[]', 3),
('/document-scan', 'Scan and review documents', 'Check documents and income', 'Anyone using their own or authorized documents', 'No sign-in', 'public', 'Check an authorized document against program verification requirements. Review extracted facts, correct errors, and recheck the evidence. Pay conversion is optional.', '[]', 4),
('/pay-conversion', 'Convert pay to monthly income', 'Check documents and income', 'Residents and professionals', 'No sign-in', 'public', 'Convert weekly, biweekly, twice-monthly or monthly pay with the rule trace.', '["Find benefits and tax help"]', 5),
('/staff/documents', 'Scan and review staff documents', 'Check documents and income', 'Caseworkers and supervisors', 'Organization sign-in required', 'protected', 'Scan, confirm facts and run household rules in the session-only workspace.', '["Review cases and quality"]', 6),
('/chat', 'Ask a grounded policy question', 'Understand policy', 'Residents and professionals', 'No sign-in; model availability is shown', 'public', 'Ask about stored policy, inspect citations, and select available model modes.', '[]', 7),
('/navigator', 'Look up rules and terminology', 'Understand policy', 'Residents and professionals', 'No sign-in', 'public', 'Search the living manual, source quotes, figures and term help.', '[]', 8),
('/glossary', 'Browse the plain-language glossary', 'Understand policy', 'Residents and professionals', 'No sign-in', 'public', 'Search plain-language program terms and open the linked government sources.', '[]', 9),
('/rule-map', 'Compare rule versions', 'Understand policy', 'Residents and professionals', 'No sign-in', 'public', 'Compare policy versions and figures across dates.', '["Maintain policy"]', 10),
('/notices', 'Prepare English or Spanish notice drafts', 'Review cases and quality', 'Residents and professionals', 'No sign-in', 'public', 'Prepare English, Spanish or bilingual review drafts, not agency notices.', '[]', 11),
('/proration', 'Prorate initial SNAP benefits', 'Review cases and quality', 'Residents and professionals', 'No sign-in', 'public', 'Calculate the initial-month amount with the selected proration method.', '[]', 12),
('/denial-proof', 'Check a SNAP denial proof', 'Review cases and quality', 'Residents and professionals', 'No sign-in', 'public', 'Inspect the formal proof result and violated-rule citations.', '[]', 13),
('/pre-issuance', 'Run pre-issuance quality checks', 'Review cases and quality', 'Program professionals', 'No sign-in', 'public', 'Check household calculations against an external wage match and shelter fees. This public check never authorizes issuance.', '[]', 14),
('/staff/case-reviews', 'Review sampled cases and corrections', 'Review cases and quality', 'Reviewers and supervisors', 'Organization sign-in and assigned role required', 'protected', 'Use independent review, corrective actions and supervisor session reports.', '[]', 15),
('/staff/qc-exports', 'Prepare USDA SNAP quality-control exports', 'Review cases and quality', 'Caseworkers, reviewers, supervisors and owners', 'Organization sign-in and assigned staff role required', 'protected', 'Validate and download FNS-380/380-1 Active or FNS-245 Negative files. Export inputs are transient; nothing is submitted to USDA.', '[]', 16),
('/partners#submission-section', 'Submit partner certifications', 'Partner certifications', 'Approved community partners', 'Partner sign-in, approved organization and configured record storage required', 'protected', 'Submit activity facts you confirm are accurate, track review and correct returned records.', '[]', 17),
('/partners#organization-section', 'Verify partners and review certifications', 'Partner certifications', 'Agency supervisors', 'Supervisor sign-in and configured partner-record storage required', 'protected', 'Verify organizations, configure retention, review records and manage holds.', '[]', 18),
('/studio#policy-monitor', 'Check policy dates and federal sources', 'Maintain policy', 'Policy users and editors', 'Stored-date checks are public; live source requests require Owner sign-in', 'mixed', 'Inspect expiring rule windows, source coverage and federal review signals.', '[]', 19),
('/studio/imported-sources', 'Compare imported policy source records', 'Maintain policy', 'Policy owners', 'Owner in the configured policy-owner organization', 'protected', 'Compare pinned source quotations, conditions, units, dates and recorded reviews with repository updates without changing policy.', '[]', 20),
('/studio#studio-access-heading', 'Draft, check and publish policy revisions', 'Maintain policy', 'Policy editors', 'Public checks; protected drafting and publication require Owner access', 'mixed', 'Review source-linked drafts, run consistency checks and publish as the Owner in the configured owner organization.', '[]', 21),
('/developer', 'Use the API, MCP and operational interfaces', 'Developer access', 'API and MCP users', 'Public and protected routes are documented separately', 'mixed', 'Find registered routes, MCP tools, setup requirements and API-only operations.', '[]', 22),
('/admin/brand-options', 'Choose product-area branding', 'Platform administration', 'Platform Owner', 'Owner sign-in in the configured platform-owner organization', 'protected', 'Select saved identity options for the application without changing policy rules or staff access.', '[]', 23);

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
('/cliffs', 'Income change comparison', 11),
('/notices', 'Draft notices', 12),
('/proration', 'Initial SNAP proration', 13),
('/denial-proof', 'Denial proof check', 14),
('/pre-issuance', 'Pre-issuance quality check', 15),
('/property-relief', 'Property relief programs', 16),
('/studio', 'Policy editor', 17),
('/studio/imported-sources', 'Imported policy source comparison', 18),
('/staff', 'Staff workspace', 19),
('/staff/documents', 'Staff document review', 20),
('/staff/case-reviews', 'Sampled cases and corrections', 21),
('/staff/qc-exports', 'USDA QC exports', 22),
('/partners', 'Partner workspace', 23),
('/developer', 'API and MCP access', 24),
('/admin/brand-options', 'Platform brand administration', 25);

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

GRANT SELECT ON ui_goal_sections, ui_staff_pages, ui_capability_cards, ui_workspace_nav,
    partner_certification_jurisdictions TO policy_app_runtime;

COMMIT;
