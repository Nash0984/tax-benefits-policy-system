-- Distinguish identical source item keys that occur in separate representations.
BEGIN;

ALTER TABLE published_axiom_rules
    ADD CONSTRAINT published_axiom_rules_source_collection_check
    CHECK (coalesce(
        rule_record->>'source_collection' IN (
            'registered', 'alternate_rules', 'legacy_axioms', 'formal_adapter'
        ),
        false
    ));

COMMIT;
