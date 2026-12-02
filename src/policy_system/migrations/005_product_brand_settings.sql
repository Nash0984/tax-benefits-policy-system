-- One shared product setting. No users, organization IDs, case data or audit history.
-- Operator-applied only; neither startup nor policy seeds run this migration.
CREATE TABLE IF NOT EXISTS product_brand_settings (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    configuration JSONB NOT NULL CHECK (jsonb_typeof(configuration) = 'object'),
    revision BIGINT NOT NULL CHECK (revision > 0)
);
