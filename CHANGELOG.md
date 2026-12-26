# Changelog

This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).

Each pull request adds its entry as a file in [changelog.d](changelog.d), named
`+short-topic.added.md`, `.changed.md`, `.fixed.md`, `.removed.md`, `.deprecated.md` or
`.security.md`, so pull requests never edit this file at the same lines. At a release,
`uvx towncrier build --version X.Y.Z` moves those files into a section here. The entries under
[Unreleased] below were written before December 26, 2026, and move into the first such release.

<!-- towncrier release notes start -->

## [Unreleased]


### Added

- `policy-system export-cms-tables` writes `exports/cms_policy_chapters.csv` and
  `exports/cms_policy_parameters.csv` from the current chapters and figures, the same ones
  `db-sync` loads. The two tables were a copy from the December 11 package and had gone stale:
  they still showed the SNAP homeless shelter deduction as $143 for FY2026 and FY2027, where the
  Navigator holds $198.99 and $205.66. They now hold 1,404 chapters and 7,313 figures, and a test
  fails when they fall out of step.

- SSI income exclusions for January to September 2025 (migration 027): the $20 general income
  exclusion (20 CFR 416.1124(c)(12)), the $65 earned income exclusion (20 CFR 416.1112(c)(5)) and
  the one-half remainder exclusion (20 CFR 416.1112(c)(7)), for [2025-01-01, 2025-10-01). They held
  figures only from October 1, 2025, while the SSI federal benefit rate and resource limit start
  January 1, 2025, so SSI had no answer for those months. The amounts have been in force since SSI
  began in 1974; January 1, 2025 is the earliest SSI period the Navigator holds.

### Changed

- Public pages answer from memory instead of reading whole tables. The current chapters, figures and
  jurisdictions are kept in memory and read again only when a small fingerprint query, run at most
  once a minute, says they changed, or when an Owner publishes a revision; reads of an earlier
  recorded time still go to the database. The site menus are kept for five minutes. Measured on a
  copy of the database: a repeat view of the chat page read 7.15 MB from the database and now reads
  under 100 bytes; the studio page 3.45 MB and now 1 byte; a chapter page about 88 KB and now 1 byte.
- The chat page reuses its opening answer for the same jurisdiction, date and sample until the rules
  change, and views that arrive together wait for one answer. A burst of 320 mixed page views took
  200 seconds and now 18.
- The container runs with two glibc memory arenas (`MALLOC_ARENA_MAX=2`), and at most two chat
  answers are worked out at once. Peak memory for the same burst fell from 502 MB to 321 MB.

- The Navigator is pinned to rules jawn a11ad5ae (2026-12-25), 447 figures. The pin step now runs
  the same audit as `db-sync` (`audit_figure`): the Navigator has a row for the period, the source
  is on an approved host, the unit converts and the quote holds the figure. A rules jawn figure
  that differs from the Navigator's replaces it, as `db-sync` already did in the live database,
  so the pin and the database can no longer hold different figures. Before, the pin left such a
  record out while `db-sync` loaded it. The one figure this changes is Pennsylvania CHIP, 314% FPL
  from the 2026 CHIP Enrollment and Benefits Handbook, where the Navigator held 319%.

- `railway.json` now runs `policy-system db-sync` as Railway's pre-deploy command, so every
  deploy applies the schema, migrations and rules jawn figures before the new release starts.
  The same command was already set in the Railway dashboard; keeping it in the repository means
  it no longer depends on that setting. A failed sync stops the deploy and the running release
  stays up.

- `policy-system db-sync` now follows the latest rules jawn release. It fetches the register
  records of that release by commit, checks each against the release manifest, and replaces a
  Navigator row when the audit passes: the figure appears in its quote, the source is https on an
  approved host, and the unit converts. A record that fails is held whole and printed as
  `Held: ...`, and a period the Navigator has no row for is held for review. If the latest
  release cannot be read, the pinned commit applies. `db-sync --pinned` loads the pinned commit
  only. The seed repository and the tests stay on the pin. Against release 02bef6b6 all 447
  figures pass and none are held.

- The Navigator reads 426 dated figures (224 figure series) from rules jawn, the shared rules
  repository, pinned at commit d27b438 in `rules-jawn/release-lock.json` with every record's
  SHA-256. `policy-system db-sync` loads them into PostgreSQL after the migrations, replacing a
  row only where its citation, quote or source address differs, and the seed repository does the
  same. The values were already equal. `policy-system pin-rules-jawn CHECKOUT` writes a new pin;
  it leaves out records that disagree with the Navigator: 11 quote different words, and the SNAP
  homeless shelter deduction says $143 where the agency's memos say $198.99 and $205.66. Those
  wait for fixes in rules jawn. USDA's Food and Nutrition Service is now the Food and Nutrition
  Administration at www.fna.usda.gov, and the old www.fns.usda.gov addresses redirect there: the
  glossary no longer rewrites the new address to the old one, and the test that rejected the new
  address is replaced.
- Choosing a jurisdiction, date, explanation style, sample household, program or chapter no
  longer reloads the page by itself. Keyboard and screen reader users step through a menu's
  options one at a time, and the date field reported a change before the year was fully typed,
  so each step reloaded the page (WCAG 2.2, 3.2.2 On Input). Each form keeps its own button:
  Apply, Load Scenario, Load Chapter from Repository, Recompute Rule Graph & Diff or Stream
  Grounded Check.
- Pages, API calls, MCP tools and the CLI open on today's date when the address names none.
  Pages used to open on November 29, 2026, hard-coded in about 25 places, so they would show old
  rules once new figures took effect; API calls used the server's date, which on Railway is UTC
  and turns over five or more hours early. "Today" is now read in each jurisdiction's own time
  zone (its seat of government; Eastern for the federal baseline) from one place,
  `rules/jurisdiction_calendar.py`. An `as_of` in the address still wins, and links leave the
  date out when it is today. The rule map and the chat compare with the same day a year earlier.
  The IRC 7216 consent form's signed date defaults to today in place of December 8, 2026. The
  chat's pay conversion reads the live repository for the chat's jurisdiction and date in place
  of a fresh copy of the seed data for November 27, 2026. `tzdata` is a dependency so time zones
  work on any host. Tests read "today" from one fixed moment in `tests/conftest.py`.
- SonarQube Cloud settings move to `.sonarcloud.properties`. Both Sonar checks use automatic
  analysis, which ignores `sonar-project.properties`, so the vendored USWDS files and the SQL
  seed rows were never left out of copy-paste detection and the tests counted as application
  code. sonarcloud.io reported 4.9% duplication on new code against a 3% limit. The new file
  keeps the same scope and analyzes the tests as tests; the unused `sonar-project.properties` is
  removed.
- Replit is retired as the development host. `.replit`, `.replitignore`, `replit.md` and the
  Replit asset metadata are removed; run and test steps are in the README, and the agent
  rules moved from `.agents/memory` to `docs/agent-memory` with `CLAUDE.md` as the entry point.
- The Navigator is hosted on Railway (Dockerfile build, Neon PostgreSQL) and no longer on
  Render or Vercel; the Vercel address returns `DEPLOYMENT_NOT_FOUND`. It runs on Python 3.12
  and starts with its built-in rule data when no database is set.
- `GET /api/build` reads `VERCEL_GIT_COMMIT_SHA`, then Railway's `RAILWAY_GIT_COMMIT_SHA`. It
  no longer reads Render's `RENDER_GIT_COMMIT`.
- Eight duplicated code blocks became shared helpers with no change in behavior: the sentence
  splitter, the glossary term explanation, the preset household for the screener, cliff and
  notice pages, the cliff chart sample, the parameter fallback to US values, the SSI income
  worksheet, and two test fixtures (OIDC sign-in and the throwaway PostgreSQL cluster).
  A copy-paste scan of `src` and `tests` went from 12 clones (273 lines) to 4 (98 lines).
- Repository API: `upsert_agency_submission` takes one `AgencySubmissionRecord` in place of 20
  keyword arguments, and `get_chapter_by_slug` is one shared implementation
  (`ChapterLookupMixin`) for the PostgreSQL and seed repositories. The copy-paste scan of `src`
  and `tests` now finds no clones. There is no compatibility shim: callers pass the record.
- Neon data transfer: every HTML page loaded the full active-parameter snapshot with its source
  quotes (6,910 rows, about 3.2 MB) from PostgreSQL to show three counts in the page header.
  Crawlers opening the Navigator pages on Dec 18 drove 5.2 GiB through that query in about
  three hours and put the Free plan's 5 GB monthly limit out of reach. The snapshot is now
  reused until a 153-byte fingerprint of the parameter and chapter rows changes, and
  `/robots.txt` closes the API, staff pages and query-string addresses to crawlers.
- Faster quote checks: every page showed how many of the 6,910 active figures match their
  quotes, and checking them all took about 300 ms per page. The check's answer is now remembered
  for each figure and quote, so a repeat check takes about 2.5 ms, and an edited quote is still
  checked fresh. The chat's quote check, the chat's search index and staff rule drafts now read
  every chapter's figures in one snapshot instead of one database query per chapter.
- Search engines can reach chapter pages again. robots.txt closes addresses with a query string,
  and every chapter link carried `?as_of=...&audience=...`, so no chapter page could be found. Chapter
  links now use the plain path for the default date and audience, `/sitemap.xml` lists every
  chapter in effect, robots.txt names the sitemap, and each chapter page carries its chapter title
  and one canonical address under the chapter's own jurisdiction. An address for a chapter that
  does not exist now answers 404 instead of showing the first chapter in the list.
- Fewer chapter reads: the Navigator page reads the jurisdiction's chapters once per load (it read
  them up to three times), PostgreSQL finds one chapter by slug with one row instead of reading
  every chapter in the jurisdiction, and the chat asks for one program's chapters in the query.
- CI installs dependencies from wheels only (`--no-build`), then builds only this project.

### Fixed

- Four test files checked figures that the site no longer uses. `test_rules_conformance_and_units`
  (including the 20 hand-worked conformance vectors), `test_ex_parte_renewals`,
  `test_z3_session_and_gcs` and `test_policy_studio_drafts_and_checks` built the repository from
  the raw 002 seed, which skips every later correction (migrations 016 onward) and rules jawn's
  pinned figures. A figure fixed in a migration could not show up in them, and a correction could
  change the site without failing them. They now read the figures the site's seed mode uses. Two
  expectations were checking old figures and are corrected: the homeless shelter deduction case
  in `test_05` now uses FY2027's $205.66 cap ($468, was $466 with the $143 in 7 CFR
  273.10(e)(1)(i)(G)), and `test_02` counts current chapters. A new test stops a test from loading
  the raw seed again.

- SNAP utility allowances now change on October 1, 2026 (migration 033). 160 utility figures in 41
  jurisdictions held their FY2026 amount for FY2027 too, because the USDA FNS FY2026 table was the
  only source and USDA has posted no FY2027 table. Each FY2027 amount now comes from the
  jurisdiction's own SNAP agency, with its words: for example Pennsylvania's non-heating allowance
  is $505 (it was $488), Texas's basic utility allowance $417 ($400) and New York's Rest of State
  utility allowance $368. Wrong FY2026 amounts are fixed too: Pennsylvania's heating allowance was
  $857 (stored as $887), the District of Columbia's $384 ($397), Maryland's telephone allowance
  $40, New York's Rest of State utility allowance $355 ($388, which was Nassau and Suffolk's, now
  rows of their own), and Wisconsin's amounts change on May 1, 2026. Figures whose agency has
  published no FY2027 amount (Alabama, Delaware, Georgia, Guam, Hawaii, Idaho, Iowa, Mississippi,
  Nevada, Tennessee, Virginia, and the Virgin Islands telephone allowance) keep the FY2026 amount;
  the new test lists them so no other figure can do so unseen.
- A Navigator figure checked at its source after rules jawn's copy now stays until rules jawn
  records a later check (`checked_more_recently`). Rules jawn's register records for the
  Pennsylvania and District of Columbia FY2026 heating allowances still hold $887 and $397, which
  would otherwise replace the agency amounts on every deploy.
- Three tests could not fail or expected an old rule: the figure-and-quote check in
  `test_01_corpus_integrity` tested the result tuple, which is always true, and now tests its first
  item; `test_03` checked Alaska's regional and North Carolina's FY2026 utility allowances on a
  December 2026 date and now uses FY2027's.

- Arkansas's 165% SNAP gross income limit now applies only to a household with an elderly or
  disabled member (migration 032). The Arkansas DHS SNAP Certification Manual, Appendix AA
  (appendices dated October 1, 2026), sets 130% FPL for regular households and 165% for aged or
  disabled households, each with the $5,500 resource limit; the USDA BBCE chart and rules jawn
  say the same. The figure was stored for every household, so an Arkansas family between 130% and
  165% FPL with no elderly or disabled member was found eligible. The figure keeps its value under
  the `elderly_or_disabled` dimension, with the agency's words as its quote, and the Arkansas
  chapter names both limits. Texas and Nebraska, whose 165% holds for every household with
  resources under their asset limit, are unchanged.
- The rule map's calculation and the denial proof now use the same raised limit as the screener
  (Texas, Nebraska and Arkansas). Both read it from one function,
  `resolve_snap_bbce_raised_gross_limit`; before, only the screener raised the limit, so the rule
  map could deny a Texas or Nebraska family that the screener found eligible. An elderly or
  disabled Arkansan inside the 165% limit with resources not entered is asked for them instead of
  being denied for net income.

- SNAP no longer applies the net income limit to a household that is categorically eligible
  under broad-based categorical eligibility (7 CFR 273.2(j)(2)(iii)(B); PA SNAP Handbook 512.1).
  In each of the 50 jurisdictions that run it, a household within the gross income limit, with no
  disqualified member, now gets its computed benefit even when net income is over 100% FPL, and
  a one- or two-person household gets at least the minimum benefit; a household of three or more
  with a $0 benefit gets none. Over the limit, an elderly or disabled household is judged under the
  regular rules, resource limit included. Example: a Pennsylvania family of three earning $3,300 a
  month was denied and now gets $81; the income comparison's SNAP cliff for the sample family
  moves from $3,824.59 to $4,168.76 a month, where no benefit is left. The screener, the rule
  graph, the denial proof and denial notices all follow this. Rules jawn already had it right.
- The rule graph showed a quote next to each step from a matching or default chapter, often
  another figure's, and marked it "QUOTE OK" whenever the quote had 20 or more characters. Each
  step now shows the quote, citation, dates and source of the stored figure it reads, with
  "Quote shows this figure" only when that quote holds the figure; a step that reads no stored
  figure shows its citation and no quote or badge. The chat's source check now passes only when
  every figure's quote holds its figure. All 7,468 current figure quotes pass that check.

- Each SNAP categorical eligibility chapter now states the gross income limit the rules use.
  Thirty-three of these chapters said 130% of poverty while their figure said 160%, 165%, 185% or
  200%; Alaska, Hawaii and Guam among them. The chapter text now takes its number from the figure
  (`chapter_text_from_figures`), so the two cannot drift apart. The 51 quotes behind these figures
  are now the words of their source, as rules jawn records them: the jurisdiction's row of the USDA
  broad-based categorical eligibility chart (November 18, 2026), or 7 CFR 273.9(a)(1)(i) where there
  is no such row (migration 030). Nebraska's chapter also names its 165% limit with liquid assets up
  to $25,000.
- The Virgin Islands SNAP gross income limit is 175% of poverty for FY2026, from the Virgin Islands
  Department of Human Services' own FY2026 table, and 200% for FY2027 from the USDA chart. Ohio's is
  200% from November 1, 2026 under Ohio Administrative Code 5101:4-2-02, as rules jawn records, and
  130% before that (migration 029).
- The District of Columbia Medicaid limit for parents and caretaker relatives is 138% of poverty from
  January 1, 2026 (DC DHCF Medicaid Director Letter MDL 25-02); it was 221% for every date (migration 031).

- SNAP for Alaska, Hawaii, Guam and the U.S. Virgin Islands now uses FY2026 amounts for dates from
  October 1, 2025 to September 30, 2026 (migration 028). Each of the 152 figures (maximum
  allotments, minimum allotment, standard deduction, excess shelter cap, and Alaska and Hawaii net
  income limits) had one row for both years with the FY2027 amount. FY2026 now takes the amount
  and quote in the signed FNS FY 2026 cost-of-living memo; FY2027 keeps its row. For example, the
  Hawaii excess shelter cap is $1,003 in FY2026 and $1,036 in FY2027. The 18-or-more member cap,
  utility allowances and percent settings are unchanged.

- The three SSI exclusions quote the regulation's own words from the eCFR text, in place of
  summaries, for both periods. The figure-in-quote check now reads "one-half" as 50%, and the seed
  repository reads E'...' strings in plain INSERT statements.

- The Pennsylvania CHIP chapters take their percent, citation, quote and source link from the
  figure the rules use. The titles, summaries and staff guidance held a typed 319 percent, which
  would have stayed on the page after rules jawn corrected the limit to 314 percent.
  `policy-system db-sync` rewrites the text right after it loads the figures, so both change in
  the same step. The addresses are unchanged, and revisions published in Studio are not touched.
- The chat page no longer fails for a date before one of a program's figures starts. On
  December 24 and 25, 2026 it returned an error about 350 times for dates before October 1, 2025,
  because the SSI $20 general income exclusion has figures only from that date. Every
  repository now returns its figures as `ResolvedParameters`, and reading a figure that is not
  there raises `MissingParameterError`, which names the figure, the jurisdiction and the date.
  It is a `ValueError`, so the session check skips that one program, as it already did for a
  missing benefit rate, and the rest of the answer still shows.
- `ruff check` and `mypy --strict` pass again: an import order in the document check routes and
  two unchecked database reads in resident invitations.
- Four tests now match the current pages and tools: the sign-in notice, the document scan
  instructions, the documents page sign-in button, and the 44 MCP tools after
  `create_presigned_upload_intent` was removed. The scan instructions stay under 100 words; the
  link to the sample document checks moved into "How to use scan results".

## [5.0.1] - 2026-12-12

Fixes made after 5.0.0 was merged.

### Fixed

- The SNAP homeless shelter deduction was stored as $143, the figure printed in 7 CFR
  273.10(e)(1)(i)(G). Migration 018 stores the FNS cost-of-living figures under 7 CFR
  273.9(d)(6)(i): $198.99 from October 1, 2025 and $205.66 from October 1, 2026.
- Basic Health Program and ACA household pruning crashed (a list was used before it was set).
- Staff routes now require each 4.4.0 role's minimum sign-in level and refuse walkthrough
  accounts. Chat consent covers one question, and that question is sent once.
- Each evaluation reads one recorded version of the rules for its result, chapters and proofs.
- The integration catalog labels each route from the checks the route runs.
- SonarCloud findings: file paths kept inside a base folder, a loop bound on the rule map,
  six text patterns that could backtrack, accessible table regions and labels, MD5 marked as
  a storage checksum only, and a random CI database password.
- CI installs Tesseract and the PostgreSQL server tools, runs on Node 24 actions and installs
  from `uv.lock`; the Docker image installs from the same lock file.

## [5.0.0] - 2026-12-12

One Navigator again. Two lines grew from the 2.0.0 package of November 30, 2026: this
repository (2.0.0 on GitHub, 150 commits) and the owner's Drive packages (3.0 to 3.3, then
4.4.0 on December 8 and 11). This release takes 4.4.0 as the base and brings every feature
that only the GitHub line had.

### Why 5.0.0

Semantic Versioning asks for a new major number when the public interface changes in a way
older clients can break on. Against each parent there is such a change:

- Against 4.4.0: the policy chat no longer calls an outside AI model just because a key is
  set. The person must pick the company and consent for each question. The MCP server moved
  to the `mcp` 2.x library.
- Against 2.0.0: the pages, data layout and migrations are 4.4.0's.

### Added from GitHub 2.0.0

- Auth0 staff sign-in, staff roles and the staff workspace (intakes, documents, review
  queue, reports, corrective actions, SNAP-QCS upload file).
- Partner organizations, partner certifications and the monthly work-hours check.
- The pinned rules corpus, rule publication and imported policy source comparison.
- Document verification rules, the public document check with local OCR, service coverage
  and English, Spanish and bilingual notice drafts.
- USWDS 3.14.0 pages in one shared shell, brand settings and GitHub main's extra pages.
- MCP sign-in over streamable HTTP and four more MCP tools (45 in all).
- Engine fixes checked against primary sources: DC TY2025 EITC match, New Mexico FY2026
  heating and cooling allowance, Texas TP 08 two-parent limits, Texas and Nebraska SNAP
  asset conditions, LIHEAP and ACTC quotes, and dead U.S. Code links.

### Fixed in 4.4.0 code

- `001_schema.sql` granted rights on a table it never creates, so it failed on PostgreSQL.
- `db-sync` now applies every numbered migration after 002, in order.
- Current OR-Tools method names; a Pillow deprecation made every photo fail the quality
  check under the suite's warnings-as-errors setting.
- A held-for-review result could be issued as a denial notice.


### Known gaps

- The Navigator does not yet read the shared rules release in
  `Nash0984/benefit-and-tax-rules`; see "Shared rules" in the README.
