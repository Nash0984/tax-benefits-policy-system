-- The product was renamed twice: on 2026-12-05 from "Living Policy Manual" to the
-- "Tax and Benefits Policy System", and on 2026-12-06 to the "Tax and Benefits Policy
-- Navigator". Saved brand settings keep the name they were saved with, so this renames every
-- brand direction still named exactly one of the two earlier defaults. A name the owner chose
-- stays as it is, and so does every other saved field. This one file does the work of
-- GitHub main's 017 and 018 renames.
-- Run after 014_brand_settings_and_site_navigation.sql. Safe to run again: a second run
-- finds nothing to change and leaves the revision alone.
WITH renamed AS (
    SELECT
        settings.id,
        jsonb_object_agg(
            direction.key,
            CASE
                WHEN direction.value->>'service_name' = ANY (
                    ARRAY['Living Policy Manual', 'Tax and Benefits Policy System']
                )
                THEN direction.value
                    || jsonb_build_object('service_name', 'Tax and Benefits Policy Navigator')
                ELSE direction.value
            END
        ) AS directions
    FROM product_brand_settings AS settings
    CROSS JOIN LATERAL jsonb_each(settings.configuration->'directions') AS direction
    WHERE settings.id = 1
    GROUP BY settings.id
    HAVING bool_or(
        direction.value->>'service_name' = ANY (
            ARRAY['Living Policy Manual', 'Tax and Benefits Policy System']
        )
    )
)
UPDATE product_brand_settings AS settings
SET configuration = settings.configuration || jsonb_build_object('directions', renamed.directions),
    revision = settings.revision + 1
FROM renamed
WHERE settings.id = renamed.id;
