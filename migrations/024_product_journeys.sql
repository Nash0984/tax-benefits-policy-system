-- Product journeys connect supported tasks around user outcomes without implying
-- that different audiences share a case, session, permission, or document store.
BEGIN;

CREATE TABLE IF NOT EXISTS ui_product_journeys (
    journey_key TEXT PRIMARY KEY CHECK (journey_key ~ '^[a-z0-9-]+$'),
    path        TEXT NOT NULL UNIQUE CHECK (path ~ '^/journeys/[a-z0-9-]+$'),
    nav_label   TEXT NOT NULL,
    title       TEXT NOT NULL,
    audience    TEXT NOT NULL,
    description TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    sort_order  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_product_journey_steps (
    journey_key TEXT NOT NULL REFERENCES ui_product_journeys(journey_key) ON DELETE CASCADE,
    step_order  INTEGER NOT NULL CHECK (step_order > 0),
    title       TEXT NOT NULL,
    description TEXT NOT NULL,
    href        TEXT NOT NULL CHECK (href ~ '^/[a-z0-9/-]+([?#][a-zA-Z0-9_=&%.-]+)?$'),
    step_kind   TEXT NOT NULL DEFAULT 'step'
        CHECK (step_kind IN ('step', 'related', 'separate')),
    PRIMARY KEY (journey_key, step_order)
);

CREATE TABLE IF NOT EXISTS ui_product_journey_routes (
    route_path        TEXT PRIMARY KEY CHECK (route_path ~ '^/[a-z0-9/-]+$'),
    journey_key       TEXT NOT NULL REFERENCES ui_product_journeys(journey_key) ON DELETE CASCADE,
    display_label     TEXT NOT NULL,
    include_descendants BOOLEAN NOT NULL DEFAULT FALSE,
    redirect_to       TEXT CHECK (redirect_to IS NULL OR redirect_to ~ '^/journeys/[a-z0-9-]+$'),
    sort_order        INTEGER NOT NULL
);

INSERT INTO ui_product_journeys VALUES
    (
        'benefits-help', '/journeys/benefits-help', 'Find benefits help',
        'Understand your options and find a next step',
        'Households, tax filers, and the people who support them',
        'Explore tax and benefit programs using dated rules, check what evidence may be needed, and find official program information.',
        'A clearer picture of available options and where to go next.',
        0
    ),
    (
        'casework', '/journeys/casework', 'Review casework',
        'Review evidence and complete authorized work',
        'Caseworkers, reviewers, supervisors, and approved community partners',
        'Use the shared policy rules in distinct organization workflows for document review, case quality, and partner certifications.',
        'Reviewable work completed within the user''s actual role and organization access.',
        1
    ),
    (
        'rules-and-integrations', '/journeys/rules-and-integrations', 'Use and maintain rules',
        'Understand, maintain, and connect policy rules',
        'Residents, professionals, policy editors, and software teams',
        'Read source-backed rules, compare dated versions, review proposed policy changes, or connect software to the same policy services.',
        'A traceable path from source material to tested rules and supported software access.',
        2
    )
ON CONFLICT (journey_key) DO UPDATE SET
    path = EXCLUDED.path,
    nav_label = EXCLUDED.nav_label,
    title = EXCLUDED.title,
    audience = EXCLUDED.audience,
    description = EXCLUDED.description,
    outcome = EXCLUDED.outcome,
    sort_order = EXCLUDED.sort_order;

INSERT INTO ui_product_journey_steps VALUES
    (
        'benefits-help', 1, 'Explore programs for a household',
        'Compare household facts with stored tax and benefit rules. The result is an estimate, not an agency decision.',
        '/screener', 'step'
    ),
    (
        'benefits-help', 2, 'Check document requirements',
        'Use samples or entered facts without sign-in. File uploads require staff sign-in or a resident invitation. The original file is not retained; extracted information and a review record are saved without linking them to an application.',
        '/documents', 'step'
    ),
    (
        'benefits-help', 3, 'Read a document on this service',
        'Sign in before scanning. Local OCR reads the file for this request; the file and scan result are not saved to the database. Pay conversion remains public. Scanning does not decide eligibility or move facts into another tool.',
        '/document-scan', 'related'
    ),
    (
        'benefits-help', 4, 'Find official program information',
        'Choose a jurisdiction and program to find verified government links. This service does not submit an application.',
        '/tasks#referral-finder', 'step'
    ),
    (
        'benefits-help', 5, 'Compare how income changes results',
        'Explore how changing one person''s monthly wages can affect program results.',
        '/cliffs', 'related'
    ),
    (
        'benefits-help', 6, 'Convert pay to a monthly amount',
        'Convert common pay schedules into monthly income before using a separate calculation.',
        '/pay-conversion', 'related'
    ),
    (
        'benefits-help', 7, 'Record tax information consent',
        'Record permission for a tax site to use or share tax return information for other help.',
        '/tax-consent', 'related'
    ),
    (
        'benefits-help', 8, 'Draft a plain-language notice',
        'Create an example notice for review. Drafts are not agency notices.',
        '/notices', 'related'
    ),
    (
        'benefits-help', 9, 'Calculate initial SNAP proration',
        'Calculate the initial-month amount using the selected proration method.',
        '/proration', 'related'
    ),
    (
        'benefits-help', 10, 'Check a SNAP denial proof',
        'Inspect the formal proof result and violated-rule citations.',
        '/denial-proof', 'related'
    ),
    (
        'benefits-help', 11, 'Compare property relief programs',
        'Explore the current Philadelphia Homestead and LOOP projections using property facts.',
        '/property-relief', 'related'
    ),
    (
        'benefits-help', 12, 'Run a public pre-issuance check',
        'Check a calculation against available wage and shelter information. This does not authorize benefit issuance.',
        '/pre-issuance', 'related'
    ),
    (
        'casework', 1, 'Open the staff workspace',
        'Continue organization-level casework using the assigned staff role. Sign-in does not grant access by itself.',
        '/staff', 'step'
    ),
    (
        'casework', 2, 'Review submitted documents',
        'Inspect recognized facts and make an authorized review decision. Raw uploads are not saved to disk, but extracted text and review work are persisted in PostgreSQL for the organization. An authorized supervisor or Owner can clear them; otherwise they expire after more than 30 minutes without activity.',
        '/staff/documents', 'step'
    ),
    (
        'casework', 3, 'Resolve flagged document checks',
        'Review document checks that require a person before any supported follow-up.',
        '/review-queue', 'step'
    ),
    (
        'casework', 4, 'Review sampled cases and corrections',
        'Complete the assigned independent review and corrective-action workflow.',
        '/staff/case-reviews', 'step'
    ),
    (
        'casework', 5, 'Prepare SNAP quality-control exports',
        'Validate an authorized export before downloading it. The service does not submit the file to USDA.',
        '/staff/qc-exports', 'related'
    ),
    (
        'casework', 6, 'Submit or review partner certifications',
        'Approved organizations use a separate certification workflow; partner records are not household eligibility decisions.',
        '/partners', 'separate'
    ),
    (
        'rules-and-integrations', 1, 'Read the dated policy manual',
        'Inspect stored policy text, source quotations, and rule dates for a selected jurisdiction.',
        '/navigator', 'step'
    ),
    (
        'rules-and-integrations', 2, 'Ask a source-grounded question',
        'Search policy and inspect the sources behind the answer. Language models are optional and never replace the rule engine.',
        '/chat', 'step'
    ),
    (
        'rules-and-integrations', 3, 'Compare policy versions',
        'See how selected rules and figures changed across effective dates.',
        '/rule-map', 'step'
    ),
    (
        'rules-and-integrations', 4, 'Check and publish policy changes',
        'Authorized policy editors review source evidence, run checks, and publish dated rule revisions.',
        '/studio', 'step'
    ),
    (
        'rules-and-integrations', 5, 'Connect software through API or MCP',
        'Use the documented interfaces to access supported policy capabilities from other software.',
        '/developer', 'related'
    )
ON CONFLICT (journey_key, step_order) DO UPDATE SET
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    href = EXCLUDED.href,
    step_kind = EXCLUDED.step_kind;

INSERT INTO ui_product_journey_routes VALUES
    ('/journeys/benefits-help', 'benefits-help', 'Benefits help journey', FALSE, NULL, 0),
    ('/journeys/casework', 'casework', 'Casework journey', FALSE, NULL, 0),
    ('/journeys/rules-and-integrations', 'rules-and-integrations', 'Rules and integrations journey', FALSE, NULL, 0),
    ('/screener', 'benefits-help', 'Household screener', FALSE, NULL, 0),
    ('/cliffs', 'benefits-help', 'Income change comparison', FALSE, NULL, 1),
    ('/property-relief', 'benefits-help', 'Property relief comparison', FALSE, NULL, 2),
    ('/documents', 'benefits-help', 'Document proof check', FALSE, NULL, 3),
    ('/document-scan', 'benefits-help', 'Document scan', FALSE, NULL, 4),
    ('/pay-conversion', 'benefits-help', 'Pay conversion', FALSE, NULL, 5),
    ('/tax-consent', 'benefits-help', 'Tax information consent', FALSE, NULL, 6),
    ('/benefits', 'benefits-help', 'Benefits help', FALSE, '/journeys/benefits-help', 7),
    ('/documents-and-income', 'benefits-help', 'Documents and income', FALSE, '/journeys/benefits-help', 8),
    ('/analysis', 'benefits-help', 'Analysis tools', FALSE, '/journeys/benefits-help', 9),
    ('/staff', 'casework', 'Staff workspace', FALSE, NULL, 0),
    ('/staff/documents', 'casework', 'Staff document review', FALSE, NULL, 1),
    ('/staff/case-reviews', 'casework', 'Sampled case reviews', FALSE, NULL, 2),
    ('/staff/qc-exports', 'casework', 'SNAP quality-control exports', FALSE, NULL, 3),
    ('/review-queue', 'casework', 'Document review queue', FALSE, NULL, 4),
    ('/notices', 'benefits-help', 'Notice drafts', FALSE, NULL, 10),
    ('/proration', 'benefits-help', 'Initial SNAP proration', FALSE, NULL, 11),
    ('/denial-proof', 'benefits-help', 'SNAP denial proof check', FALSE, NULL, 12),
    ('/pre-issuance', 'benefits-help', 'Pre-issuance quality check', FALSE, NULL, 13),
    ('/partners', 'casework', 'Partner workspace', FALSE, NULL, 9),
    ('/case-review', 'casework', 'Case review', FALSE, '/journeys/casework', 10),
    ('/partner-certifications', 'casework', 'Partner certifications', FALSE, '/journeys/casework', 11),
    ('/navigator', 'rules-and-integrations', 'Policy manual', TRUE, NULL, 0),
    ('/chat', 'rules-and-integrations', 'Policy questions', FALSE, NULL, 1),
    ('/glossary', 'rules-and-integrations', 'Plain-language glossary', FALSE, NULL, 2),
    ('/rule-map', 'rules-and-integrations', 'Compare policy versions', FALSE, NULL, 3),
    ('/studio', 'rules-and-integrations', 'Policy editor', FALSE, NULL, 4),
    ('/studio/imported-sources', 'rules-and-integrations', 'Imported source comparison', FALSE, NULL, 5),
    ('/developer', 'rules-and-integrations', 'API and MCP access', FALSE, NULL, 6),
    ('/admin/brand-options', 'rules-and-integrations', 'Platform administration', FALSE, NULL, 7),
    ('/understand-policy', 'rules-and-integrations', 'Understand policy', FALSE, '/journeys/rules-and-integrations', 8),
    ('/maintain-policy', 'rules-and-integrations', 'Maintain policy', FALSE, '/journeys/rules-and-integrations', 9)
ON CONFLICT (route_path) DO UPDATE SET
    journey_key = EXCLUDED.journey_key,
    display_label = EXCLUDED.display_label,
    include_descendants = EXCLUDED.include_descendants,
    redirect_to = EXCLUDED.redirect_to,
    sort_order = EXCLUDED.sort_order;

INSERT INTO ui_workspace_nav VALUES
    ('/tasks', 'Find a task', 2),
    ('/capabilities', 'Program coverage', 3),
    ('/sign-in', 'Sign in', 100)
ON CONFLICT (path) DO UPDATE SET
    label = EXCLUDED.label,
    sort_order = EXCLUDED.sort_order;

-- Keep public access to the product journey data; it contains no household or case records.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'policy_app_runtime') THEN
        GRANT SELECT ON ui_product_journeys, ui_product_journey_steps,
            ui_product_journey_routes TO policy_app_runtime;
    END IF;
END
$$;

COMMIT;
