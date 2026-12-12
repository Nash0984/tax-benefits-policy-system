-- Maine SNAP chapter text said the gross income limit is 130% of the federal poverty level.
-- The parameter in the same chapter, and the USDA FNS Broad-Based Categorical Eligibility
-- chart (page updated 2026-11-18), give 200% with no asset limit. This corrects the text
-- people read so it matches the figure the rules use. Running it again changes nothing.
BEGIN;

UPDATE policy_chapters SET public_summary = 'Maine gives SNAP to households that get a Maine TANF-funded benefit or service, so most households with income up to 200% of the federal poverty level pass the gross income test, and there is no asset limit.', practitioner_guide = 'Use 200% of the federal poverty level (20000 basis points) as the Maine gross income limit. The utility allowances in this chapter come from the USDA FNS fiscal year 2026 table.', verbatim_authority = 'USDA FNS Broad-Based Categorical Eligibility chart, Maine row: Maine All households are eligible (resource guide) No limit on assets 200%' WHERE chapter_id = '60000000-0000-4000-8000-000000000146';

COMMIT;
