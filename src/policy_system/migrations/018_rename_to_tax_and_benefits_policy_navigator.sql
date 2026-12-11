-- The product was renamed on 2026-12-06 from "Tax and Benefits Policy System" to the
-- "Tax and Benefits Policy Navigator". Saved brand settings keep the name they were
-- saved with, so this renames any brand direction whose service name is still exactly
-- the old default. A name the owner chose stays as it is.
-- Operator-applied only, after 017_rename_to_tax_and_benefits_policy_system.sql. Safe to
-- run again: a second run finds nothing to change and leaves the revision alone.
UPDATE product_brand_settings AS settings
SET configuration = jsonb_set(
        settings.configuration,
        '{directions}',
        (
            SELECT jsonb_object_agg(
                direction.key,
                CASE
                    WHEN direction.value->>'service_name' = 'Tax and Benefits Policy System'
                    THEN jsonb_set(
                        direction.value, '{service_name}',
                        to_jsonb('Tax and Benefits Policy Navigator'::text)
                    )
                    ELSE direction.value
                END
            )
            FROM jsonb_each(settings.configuration->'directions') AS direction
        )
    ),
    revision = settings.revision + 1
WHERE settings.id = 1
  AND EXISTS (
      SELECT 1
      FROM jsonb_each(settings.configuration->'directions') AS direction
      WHERE direction.value->>'service_name' = 'Tax and Benefits Policy System'
  );
