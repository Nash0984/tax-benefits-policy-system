-- Published rules name which source representation they came from, because the same
-- source item key can occur in more than one representation (GitHub main 012). The
-- reviewed source-host list lives in 013_reference_data_files.sql.
-- Source-policy data only: no household or case content.
BEGIN;

ALTER TABLE published_rules
    DROP CONSTRAINT IF EXISTS published_rules_source_collection_check;
ALTER TABLE published_rules
    ADD CONSTRAINT published_rules_source_collection_check
    CHECK (coalesce(
        rule_record->>'source_collection' IN (
            'registered', 'alternate_rules', 'legacy_axioms', 'formal_adapter'
        ),
        false
    ));

COMMIT;
