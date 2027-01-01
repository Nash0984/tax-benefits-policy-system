-- The benefits help journey opens household screening as short steps at /screener/steps.
-- The detailed screener keeps /screener.
BEGIN;

INSERT INTO ui_product_journey_steps VALUES
    (
        'benefits-help', 1, 'Explore programs for a household',
        'Answer four short questions about your home, then read an estimate. It is not an agency decision.',
        '/screener/steps', 'step'
    )
ON CONFLICT (journey_key, step_order) DO UPDATE SET
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    href = EXCLUDED.href,
    step_kind = EXCLUDED.step_kind;

INSERT INTO ui_product_journey_routes VALUES
    ('/screener/steps', 'benefits-help', 'Check what you may get', FALSE, NULL, 0)
ON CONFLICT (route_path) DO UPDATE SET
    journey_key = EXCLUDED.journey_key,
    display_label = EXCLUDED.display_label,
    include_descendants = EXCLUDED.include_descendants,
    redirect_to = EXCLUDED.redirect_to,
    sort_order = EXCLUDED.sort_order;

COMMIT;
