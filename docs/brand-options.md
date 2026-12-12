# Shared product brand options

## Product and access boundary

`/admin/brand-options` is the sign-in entry point. The page shell and the identities
shown elsewhere in the product are public. The editor is hidden and cleared until
`GET /api/v1/admin/branding` verifies the Auth0 session and access token. Reading editor metadata
and saving settings both require role `owner` **and** membership in the organization
configured by `AUTH0_OWNER_ORGANIZATION_ID`. An Owner in another organization is not
a platform administrator.

The administrator maintains exactly three saved directions: neutral public-service,
JAWN-led, and agency co-brand. Six shared product areas independently choose an
identity and optional palette, typography and treatment overrides. There are no
agency selectors, organization-specific overrides, new roles, billing, or branding
marketplace. An optional agency name does not establish an affiliation.

Only public service names, taglines, an optional agency name, supported token choices,
and a save revision are stored. Do not enter names of people, identifiers, household
facts, case information or credentials. No actor identifier, sign-in details, case
record, document, or audit event is written by branding.

## Evidence retained from the earlier work

These are design inputs, not evidence of routes, permissions, legal authority, or
delivered operational capabilities. Identically named paths in different repositories
are not interchangeable.

| Source repository/material | Application here |
| --- | --- |
| `jawn_the_younger/docs/brand/identity.json` | USWDS Reference, JAWN Common, Civic Infrastructure colors; identity stays separate from component/status meaning. |
| `jawn_the_younger/docs/brand/expanded-directions.json` | All 17 source specimens remain selectable as color references, including Green & Gold, Neighbor, Operator, Canvas Editorial and the QC variants. |
| `qc_platform/shared/design_systems.ts` and `portal/design-systems/qc-standard.css` | Explicit theme contracts, public-service action colors, and status-color separation. |
| `qc_platform/portal/design-systems/harbor.css` | Harbor's warm paper, green actions and reading-focused presentation. |
| `apsllccode/docs/website-review/brand-directions.md` | Civic Delivery and Verifiable Systems are proposals, with evidence and scope boundaries beside claims. |
| Connected Drive: Brand Identity current manifest and BRAND-APS-1 / BRAND-APS-2 token materials | Confirmed proposal status and the two APS palettes; did not substitute the personal-portfolio identity or biography. |
| Connected Miro: JAWN design-systems board, VITA screen map, APS demo design and boundaries | The recovered source index identifies these as related evidence. Their linked canvases were not independently inspected during implementation; no new facts are attributed to them. |

The registry contains the application's current palette, the 17 JAWN/QC specimens,
Harbor, and two APS proposals: 21 choices. The five QC treatment references are not
presented as five extra platform identities. Color choices do not add deadline
calculations, workflow states, permission grants, or triage decisions.

Typography is deliberately limited to system sans-serif and installed Georgia.
The source proposals' other font families are not falsely advertised as loaded.
Where sources omit a surface or secondary token, existing readable neutrals complete
the contract; APS action-hover shades are implementation choices, not quoted source
tokens. Marks, seals, logos and company biography were not imported. The current
application remains the initial public identity; saving a JAWN direction does not
activate JAWN across every area.

USWDS informs palette choices and interaction guidance. Since 2026-12-11 the app also
ships the official USWDS 3.14.0 compiled CSS, JavaScript, fonts and icon sprite under
`src/policy_system/ui/static/uswds/`, and the migrated pages use its components. Saved
palettes still change the page through `/static/brand-tokens.css`. No certification,
endorsement or government status is claimed.

## Persistence and migration

The actual configured PostgreSQL catalog, constraints, indexes and policies were
inspected alongside all schema migrations, seed loading and runtime construction.
The existing catalog contained policy and partner tables, but no branding table.
There is no ORM or per-agency data model used to invent an agency-specific brand boundary.

Apply **only** `src/policy_system/migrations/005_product_brand_settings.sql` to an
existing application database after the usual operator review. Startup does not
migrate anything. The migration adds one singleton table and does not touch policy
rules, partners, audit tables, or seeds. It is safe to reapply without overwriting
settings. No configuration row is inserted until an authorized save.

The product was renamed on 2026-12-05 from "Living Policy Manual" to the "Tax and
Benefits Policy System". Code defaults carry the new name, but a saved configuration
row keeps the name it was saved with. Apply
`src/policy_system/migrations/017_rename_to_tax_and_benefits_policy_system.sql` after
`005` to rename any direction whose service name is still exactly the old default. It
leaves a name the owner chose alone, raises the revision only when it changes a row,
and is safe to run again.

On 2026-12-06 the product was renamed again, to the "Tax and Benefits Policy
Navigator". Apply
`src/policy_system/migrations/018_rename_to_tax_and_benefits_policy_navigator.sql`
after `005`: it renames any direction still named exactly "Living Policy Manual" or
"Tax and Benefits Policy System", whether or not `017` ran, and leaves every other
name alone.

The SQL-seed development repository supplies the current display defaults but
explicitly cannot save. The editor reports that environment as read-only. Configured
PostgreSQL failures return a specific 503 response; they do not claim a save succeeded
or silently switch to another database. Saves use revision checks; stale saves return
409 rather than overwriting a newer setting unnoticed.

## Existing product behavior

All task paths remain mounted. Dedicated analysis paths, including `/pre-issuance`,
retain their forms and active Analysis navigation. The REST/MCP capability catalog
is unchanged. Capabilities render on the server and task search retains its filters.
Staff and partner endpoints retain their existing authorization.

The public pre-issuance tool checks calculations. It does not issue benefits or
export cases. Branding adds no download, USDA-ready export claim or protected
staff-workflow substitute.

## Accessibility verification

Reference criteria:

- [USWDS form guidance](https://designsystem.digital.gov/components/form/):
  visible labels, native controls, related fields grouped with legends, explicit
  loading, success, validation, storage and access messages.
- [WCAG 2.2 focus visibility](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html):
  visible persistent keyboard focus, with a two-color indicator.
- [WCAG 2.2 contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)
  and [non-text contrast](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html):
  text/action contrast and readable control boundaries.
- [WCAG reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html):
  phone, tablet and desktop layouts without loss of content or controls.

Automated checks in `tests/test_brand_options.py` verify all 21 palettes for 4.5:1
body/muted/link/action-label contrast and 3:1 control-boundary contrast on the
supported reading surfaces. These checks do not establish universal accessibility
or replace rendered-page, keyboard, zoom or assistive-technology testing.

Verified against the implemented application:

The following results predate the Auth0 migration and do not verify current sign-in.

- **92 automated tests and 287 subtests passed**, including real PostgreSQL storage,
  reconnect, reapplying the additive migration, stale-revision rejection, invalid
  input, every capability route and organization-bound access.
- Chromium exercised **all 22 page routes at 320, 390, 768 and 1280 CSS pixels**,
  checking overflow, modest heading size and one active primary-navigation link.
  The signed-out brand page loaded the real Clerk sign-in without exposing editor
  fields. The signed-in editor was also checked at those four widths.
- Keyboard checks covered the skip link, focus appearance, mobile menu opening,
  Escape-to-close and focus return. Forced-colors and reduced-motion checks passed.
  All 21 registry palettes loaded their intended tokens in the rendered browser.
- A separate persistent, headed Chromium profile used Chrome's actual Page zoom
  setting at **200%**, not CSS scaling or device emulation. `devicePixelRatio` was
  2 and the CSS viewport was 636 pixels in a 1280-pixel window. Landing, capabilities,
  `/pre-issuance` and brand sign-in fit without horizontal content overflow.
- Real provider-created Clerk users and sessions verified platform Owner access,
  denial for an outside-organization Owner and a caseworker, organization switching,
  sign-out, editing, conflict recovery, and a full application-process restart.
  Tests used two temporary organizations and isolated PostgreSQL, not real people,
  real memberships, or the application's policy/partner database.
- The caseworker's genuine staff workspace session still worked. Branding created
  no audit or partner-certification rows. Temporary users, organizations, memberships,
  sessions and the private ticket fixture were removed after testing.
- Existing browser flows passed for pay conversion, public document OCR, public
  pre-issuance calculations, property relief, notices, policy-date checks and
  signed-out partner entry at 390 and 1280 pixels. The public-access checks also
  exercised staff/studio sign-in, Navigator guidance, glossary, screener and chat
  at 390, 768 and 1280 pixels.

Reproducible checks:

```bash
python -m pytest
PLAYWRIGHT_NODEJS_PATH="$(command -v node)" python tests/browser_tool_access.py APP_ORIGIN
PLAYWRIGHT_NODEJS_PATH="$(command -v node)" python tests/browser_brand_layouts.py APP_ORIGIN
PLAYWRIGHT_NODEJS_PATH="$(command -v node)" python tests/browser_brand_options.py PRIVATE_FIXTURE
```

`APP_ORIGIN` means the running app's origin. `PRIVATE_FIXTURE` is a mode-0600
manifest of approved Auth0 test identities and private browser-state paths from
genuine logins; see README.md. The branding runner requires an approved
`AUTH0_BROWSER_TEST_ORIGIN` HTTPS origin proxied to its local port 5001, creates
and removes an isolated PostgreSQL instance, and does not capture browser state.
Provider test identities and state files must be provisioned and removed separately.
Historical Clerk results above must not be treated as verification of Auth0.

The configured application database has the additive table but no saved configuration
row after verification: tests did not change its active identity. No production
publishing occurred.

**Limitations:** No screen-reader user study, full assistive-technology
matrix or formal accessibility certification was performed. These are documented
engineering checks, not a blanket WCAG conformance claim.
