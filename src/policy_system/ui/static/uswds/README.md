# U.S. Web Design System (USWDS) 3.14.0

Vendored compiled files from the npm package `@uswds/uswds` version 3.14.0
(https://www.npmjs.com/package/@uswds/uswds, source https://github.com/uswds/uswds).
They are unmodified copies from the package `dist` folder. LICENSE.md is the package license file,
which covers the public-domain USWDS code and the font and icon licenses.

This is the official USWDS code package. The site is still an independent service, not a
government website, and does not use the government banner or agency identity.

## Files

| Path | Source in `dist` | Use |
| --- | --- | --- |
| `css/uswds.min.css` | `css/uswds.min.css` | All USWDS component and utility styles |
| `js/uswds-init.min.js` | `js/uswds-init.min.js` | Loaded in `head`; sets the `usa-js-loading` state |
| `js/uswds.min.js` | `js/uswds.min.js` | Loaded at the end of `body`; header menu, accordion and other component behavior |
| `img/sprite.svg` | `img/sprite.svg` | Icons used as `<svg><use href="/static/uswds/img/sprite.svg#name">` |
| `img/*` | `img/*` | Only the images that `uswds.min.css` references |
| `fonts/*` | `fonts/*` | Only the `.woff2` files that `uswds.min.css` lists first for Source Sans Pro, Merriweather and Roboto Mono |

## Left out

- `uswds.min.css.map` and `uswds.min.js.map`: source maps are for debugging only.
- `.woff` and `.ttf` font fallbacks and the Public Sans family: every supported browser loads the `.woff2` file, and the compiled CSS does not use Public Sans.
- `img/hero.jpg`: only the unused `usa-hero` component references it.
- Uncompressed `uswds.css`, `uswds.js`, SCSS sources and individual component builds.

## Update

1. In an empty scratch directory run `npm pack @uswds/uswds@<version>` and extract it.
2. Copy the files in the table above from `package/dist`, and the image and font files that `uswds.min.css` references, over this directory.
3. Update the version in this file and run the tests.

The app serves these files from `/static/uswds/...` (see `ui_static_asset` in `web_routes.py`).
Everything is self-hosted. No page loads fonts, scripts or styles from another site.
