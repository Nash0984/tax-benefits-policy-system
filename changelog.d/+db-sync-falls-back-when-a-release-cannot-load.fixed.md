`db-sync` now loads the pinned rules jawn commit, with a warning, when the latest release cannot
be loaded, such as a record shape the Navigator cannot read. Before, such a release stopped every
deploy at its database step, so no fix could go live.
