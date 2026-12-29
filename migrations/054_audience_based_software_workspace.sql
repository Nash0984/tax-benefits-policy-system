-- Make software integrations a distinct audience workspace while retaining the
-- existing policy-reading and maintenance path.
BEGIN;

INSERT INTO ui_product_journeys VALUES
    (
        'rules-and-integrations', '/journeys/policy-rules', 'Read policy rules',
        'Understand and maintain policy rules',
        'Policy readers, analysts, and authorized editors',
        'Read source-backed rules, compare dated versions, and review proposed changes when authorized.',
        'A traceable explanation of which rules apply, with reviewable changes for authorized editors.',
        2
    ),
    (
        'software-integration', '/journeys/software-integration', 'Connect software',
        'Connect software to policy services',
        'Software developers and integration teams',
        'Use documented interfaces to connect other software to supported policy capabilities.',
        'A clear route to supported API and MCP access, with its own documentation and controls.',
        3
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
        'rules-and-integrations', 5, 'For software development teams',
        'Software integrations have their own workspace, documentation, and access controls.',
        '/journeys/software-integration', 'separate'
    ),
    (
        'software-integration', 1, 'Connect through API or MCP',
        'Use the documented interfaces to access supported policy capabilities from other software.',
        '/developer', 'step'
    )
ON CONFLICT (journey_key, step_order) DO UPDATE SET
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    href = EXCLUDED.href,
    step_kind = EXCLUDED.step_kind;

INSERT INTO ui_product_journey_routes VALUES
    (
        '/journeys/policy-rules', 'rules-and-integrations',
        'Policy rules workspace', FALSE, NULL, 0
    ),
    (
        '/journeys/rules-and-integrations', 'rules-and-integrations',
        'Previous policy workspace address', FALSE, '/journeys/policy-rules', 0
    ),
    (
        '/journeys/software-integration', 'software-integration',
        'Software integration workspace', FALSE, NULL, 0
    ),
    (
        '/developer', 'software-integration',
        'API and MCP access', FALSE, NULL, 6
    )
ON CONFLICT (route_path) DO UPDATE SET
    journey_key = EXCLUDED.journey_key,
    display_label = EXCLUDED.display_label,
    include_descendants = EXCLUDED.include_descendants,
    redirect_to = EXCLUDED.redirect_to,
    sort_order = EXCLUDED.sort_order;

COMMIT;
