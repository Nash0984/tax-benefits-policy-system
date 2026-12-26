A Navigator figure is kept over rules jawn's copy only while it is listed in
`NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN`, with its source and the date it was checked. The list
is empty, since rules jawn release d95dabc agrees with the Pennsylvania and District of Columbia
FY2026 heating allowances the Navigator checked later. A test
fails once the pinned rules jawn figure equals the listed one, and `db-sync` prints "rules jawn
now agrees with ..." for the latest release, so each entry is removed when rules jawn catches
up. Before, any Navigator figure checked after rules jawn's copy was kept.
