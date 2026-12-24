BEGIN;

INSERT INTO ui_capability_cards (
    href, title, group_title, audience, access, access_type,
    description, shared_into, sort_order
) VALUES (
    '/review-queue',
    'Review flagged document checks',
    'Review cases and quality',
    'Caseworkers, reviewers, supervisors and owners',
    'Organization sign-in required',
    'protected',
    'Open the assigned-agency review queue, inspect document details and record authorized review decisions.',
    '["Check documents and income"]',
    19
)
ON CONFLICT (href) DO UPDATE SET
    title = EXCLUDED.title,
    group_title = EXCLUDED.group_title,
    audience = EXCLUDED.audience,
    access = EXCLUDED.access,
    access_type = EXCLUDED.access_type,
    description = EXCLUDED.description,
    shared_into = EXCLUDED.shared_into,
    sort_order = EXCLUDED.sort_order;

COMMIT;
