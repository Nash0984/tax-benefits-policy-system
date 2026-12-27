# Changelog

This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).

Each pull request adds its entry as a file in [changelog.d](changelog.d), named
`+short-topic.added.md`, `.changed.md`, `.fixed.md`, `.removed.md`, `.deprecated.md` or
`.security.md`, so pull requests never edit this file at the same lines. At a release,
`uvx towncrier build --version X.Y.Z` moves those files into a section here.

## [Unreleased]

<!-- towncrier release notes start -->

## [5.1.0] - 2026-12-27

### Added

- A test checks that Medicare Savings Programs and Part D Extra Help count wages after the $20 and
  $65 exclusions and half of the rest. A test run that set the $65 exclusion to zero had passed every
  test before; it was the one of eleven such changes to a key calculation that no test caught.
- Backfilled Pennsylvania SNAP pay conversion (weekly 4.0 and biweekly 2.0 factors) for FY2026 ([2025-10-01, 2026-10-01)) in migration 051 and the seed baseline to match federal, Texas, and New York coverage.
- Pages and results now say which year's amount a yearly figure uses when it may be out of date
  (`rules/figure_years.py`). 1,752 figures that change every year by law, such as Medicare Savings
  Program resource limits, state median income, state tax brackets and unemployment maximums, hold
  one amount for several years. A result card, chapter page, chat source or rule map step dated
  outside the year the figure's source names says "This uses the 2025 amount of ... The amount for
  2026 is not confirmed."; this covers an earlier year's amount used for a later date and a later
  year's amount used for an earlier date, such as the 2027 Medicare Savings resource limits stored
  from 2025. Where the source names no year, the note gives the date the figure was last checked.
  Every dollar figure is placed in one group: yearly by law, changed by a legislature or agency, or
  fixed. Tests stop a new yearly figure from being stored without an end date or for several years.
- Pennsylvania SNAP pay conversion now uses the state manual's weekly 4.0 and biweekly 2.0 monthly factors from PA DHS SNAP Handbook secs. 567.2 and 567.22 (migration 050) for FY2027, and migrations 037, 045, and 046 skip exact active rows so `db-sync` can rerun them safely.
- State income tax schedules can now hold what several jurisdictions print and the bracket model
  could not: rates finer than a basis point (`state_pit_bracket_rate_ppm`, for Ohio's 3.125% and New
  Jersey's 5.525%), rates and bracket counts for one filing status (New Jersey's joint schedule has
  8 brackets and its single schedule 7), the tax printed at a bracket's lower bound
  (`state_pit_bracket_base_cents`, for Ohio's "$342.00 plus 2.750%"), and a dependent credit apart
  from the personal credit (`state_pit_dependent_credit_cents`, for California). Taxes figured
  from the current figures are unchanged, checked for every jurisdiction, filing status and six
  incomes. The figures themselves follow by year.
- The Navigator reads where a rule stands in law (proposed, made final, challenged in court, stopped by a court) from rules jawn's legal_status, pinned at commit 20a9d35 with a SHA-256 lock for its 12 records. The status on a day is the last step on or before it; a rule with no recorded step says so and never reads as unchallenged. The status never changes an answer. No page shows it yet.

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

- A Navigator figure is kept over rules jawn's copy only while it is listed in
  `NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN`, with its source and the date it was checked. The list
  is empty, since rules jawn release d95dabc agrees with the Pennsylvania and District of Columbia
  FY2026 heating allowances the Navigator checked later. A test
  fails once the pinned rules jawn figure equals the listed one, and `db-sync` prints "rules jawn
  now agrees with ..." for the latest release, so each entry is removed when rules jawn catches
  up. Before, any Navigator figure checked after rules jawn's copy was kept.
- Aligned production docs and agent memory with the live Railway deployment (navigator.appliedpolicysystems.com and in-project Railway PostgreSQL 18), folded .agents/memory into docs/agent-memory, and removed retired .replit and .agents files.
- Changelog entries now go in their own files in `changelog.d`, collected into `CHANGELOG.md` by
  towncrier at a release. Seven open pull requests had each edited the same lines of
  `CHANGELOG.md`, so every merge left the others in conflict.
- The Navigator is pinned to rules jawn d95dabc (2026-12-26), 392 figures. Virginia's FY2027 heating
  allowance is $388 for 1 to 3 people and $493 for 4 or more (DMAS transmittal 40), and rules jawn
  now holds the Pennsylvania ($857) and DC ($384) FY2026 allowances the Navigator checked. A record
  rules jawn marks not to be used in every version is left out of the pin, as `db-sync` already
  skipped it; records that add 2027 periods the Navigator has no row for are held whole for review.
- The rule map and chapter pages use plain words: "Worksheet steps in order", "How it is worked
  out", "Comes after", "Feeds into" and "The final result" in place of "Topological Worksheet Nodes",
  "Coded Formula", "Upstream Inputs", "Downstream Dependents" and "Terminal Determination", and
  "Figures and their sources" in place of "Quote-Attested Parameter Schedule". The rule map now asks
  whether the household pays heating or cooling costs; it counted the heating allowance for every
  household before.
- Updated `policy-system pin-rules-jawn` to refresh `rules-jawn/legal-status-lock.json` alongside `release-lock.json`, refreshed both pins to rules jawn commit `a4d959c4` (`140` figure records and `12` legal status records), and emptied `NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN` now that CA and NM CHIP are rule expressions and PHL LOOP uses June 30 periods outside the pin.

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

- 141 figure quotes now copy the source's own words (migration 043): IRS revenue procedures, the
  United States Code, Federal Register tables, USDA's cost-of-living tables, SSA's fact sheet, the
  Pennsylvania Code and statutes, and city and agency pages. Each held text the Navigator had written,
  with internal names such as hh_size:3, under a label that calls it the source's verbatim words.
  Seventy more come from rules jawn's register copies and change with its next release.
  Philadelphia LOOP's 2025 income limits for households of 1 to 8 held the 2026 limits; they are now
  the 2025 flyer's ($100,300 for one person, migration 044).
  The eight 2025 LOOP limits are listed in `NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN`, since rules jawn's
  release d95dabc holds the 2026 amounts for 2025.
- CHIP covers only children whose income is above the Medicaid limit for their age (42 CFR
  457.310(b)(2)(i)): a child eligible for Medicaid is not a targeted low-income child. The screener
  counted every child under the CHIP limit, so a Texas child at $250 a month was shown as CHIP
  eligible though the child qualifies for Children's Medicaid. The CHIP result now reads each
  child's Medicaid limit (under 1, 1 to 5, 6 to 18) with the child's own MAGI household and says
  when the children qualify for Medicaid instead. Two Texas vectors expected CHIP for children
  who qualify for Medicaid; one now expects Medicaid and the other uses $3,000, above the 138%
  Medicaid limit and within the 206% CHIP limit.
- CHIP limits now follow each child's age where the jurisdiction sets them by age (migration 045).
  New Mexico's limit was 300 percent for every child; it is 300 percent to age 5 and 240 percent from
  age 6. California's limit was 322 percent everywhere; children's Medi-Cal covers up to 266 percent
  statewide, and 322 percent applies in Santa Clara, San Francisco and San Mateo counties only. A
  case can give its county with `county_fips`; the screener does not ask for it yet.
- Child care help no longer adds an amount to a household's total when no child care cost was given. It showed the provider rate for each child, $2,149.44 a month for the Pennsylvania sample family, and added it to the total. With a cost given, the help pays that cost up to the provider rate, minus the family co-payment. The explanation no longer claims a 7 percent cap that was rescinded on July 13, 2026.
- Energy assistance alone gives SNAP's heating and cooling utility allowance only to a household
  with an elderly or disabled member, from July 4, 2025 (P.L. 119-21 sec. 10103; USDA FNS,
  "Treatment of Energy Assistance Payments"). The forms asked one question that joined paying for
  heating or cooling with getting LIHEAP, so a household whose only reason was LIHEAP got the
  allowance. The screener, the rule analysis form and the staff workspace now ask which applies,
  and `heating_cooling_only_from_energy_assistance` carries the answer to the screener, the rule
  map's calculation and the denial proof.
- Federal regular tax on taxable income under $100,000 now comes from the IRS Tax Table, as the
  Form 1040 instructions require: each row ($25 wide to $3,000, then $50 wide) is taxed at its
  midpoint and rounded to the dollar. The Navigator taxed the exact amount, so a head of household
  with $11,850 of taxable income owed $1,185 instead of $1,188, and the Child Tax Credit and
  Additional Child Tax Credit split was off by $3. The screener and the rule map's calculation
  share `tax_table_income_cents`; conformance vector 16 now expects $1,188 and $3,212.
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
- Maine's SNAP utility allowances from October 1, 2026 are back to its adopted FY2026 amounts, $1,096
  heating and $598 non-heat (migration 038). Migration 033 had taken $1,183 and $646 from SNAP Rule
  #248P, which Maine DHHS lists as proposed and not adopted. Maine adopts these amounts by rule, as
  Rule #244 did for FY2026, retroactive to October 1, 2025. Pages say the current year's amount is
  not confirmed until the next rule is adopted.
- Medicare Savings Program resource limits and the Part B premium now hold one amount for each year
  (migration 035). Every jurisdiction held the 2027 resource limits ($10,320 and $15,470) from
  January 2025 to September 2028, and a Part B premium of $206.50 that no year had. Each year now
  has its CMS amount: resource limits $9,660 and $14,470 for 2025, $9,950 and $14,910 for 2026, and
  $10,320 and $15,470 for 2027; Part B $185.00, $202.90 and $209.40. January to September 2028 keeps
  the 2027 amount, labelled on the page, until CMS publishes 2028. California had no MSP asset limit
  in 2025 and limits of $130,000 and $195,000 from January 1, 2026 (DHCS ACWDL 25-27). A new
  `yearly_figure` correction form replaces a figure held for several years by one row a year.
- Nevada's Medicaid limit for pregnant individuals was 165 percent of poverty for every date. It is 190 percent through June 30, 2025 and 205 percent from July 1, 2025, each including the 5-point disregard (migration 047).
- New York's earned income credit is now reduced by the household credit, as Form IT-215 line 16
  does: 30% of the federal credit less the smaller of the New York State tax and the household
  credit (N.Y. Tax Law sec. 606(b) and (d)). The Navigator paid the full 30%, so a New York City
  head of household with two children at $24,000 got $2,186.40 instead of $2,116.40. Migration
  034 holds household credit tables 1 and 2 from the IT-201-I (210 figures for tax years 2025 to
  2027); a household that owes no state tax keeps the full 30%. Conformance vector 11 now expects
  $3,209.60 with New York City's credit.
- Paid family and medical leave figures now hold each agency's amount for each period, with its
  words (migration 040, 71 series). Each was held at one amount from January 2025 to September 2028,
  and every program was marked as paying benefits for that whole time: Delaware and Minnesota began
  paying on January 1, 2026, Maine on May 1, 2026, and Maryland pays from January 1, 2028. Most
  maximum weekly benefits rise each year (California $1,681 for 2025 and $1,765 for 2026; New York
  $1,177.32, $1,228.53 and $1,287.91).
- Partner organizations, their certifications and saved staff case workspaces now have row rules for the application's database role, so each agency, partner or user sees only its own rows (migration 048). The partner tables also get the grants that role needs.
- Quality control calibration files work hours under Handbook 310 element 161 (time limit), not 170 (Social Security number), and utility fields under 364 (standard utility allowance). A test ties each element code to its handbook name.
- SSI state supplements for a person in their own household now hold one amount for each year,
  with the words of each agency's or SSA's source (migration 036, 39 supplements). Vermont was
  $52.04 and $98.88, and is $55.68 and $105.80. Washington was $33.00 throughout, and was $35.50
  until June 30, 2026. Wisconsin was $92.16 and $144.50 throughout; it was $83.78 and $132.05 until
  April 30, 2026, and the couple amount is $145.26. Idaho, Utah, South Dakota, Oklahoma and New
  Jersey also changed. Supplements paid by need minus income (Colorado, Connecticut, Illinois,
  Nebraska, New Hampshire) and $0 rows whose source states no amount keep their rows.
- State income tax schedules now hold one set of figures for each tax year, with the words of each
  revenue department's own source (migration 037, 43 jurisdictions, 2025 to 2027). Each was held at
  one set from January 2025 to September 2028, and many were wrong: California, Connecticut, DC,
  Hawaii, Maryland, New Jersey and New York had too few brackets; head of household schedules in
  Alabama, Kansas, New Mexico, North Dakota, Oklahoma, Oregon and Wisconsin were not the state's;
  rates changed by law were missing (Georgia 4.99% for 2026, Kentucky 4.0% for 2025, Indiana,
  Mississippi, North Carolina, West Virginia, Montana, Utah, Colorado from 2027); and indexed
  deductions and exemptions held one year's amount. Ohio's schedule now starts each bracket at the
  amount it prints. Rates are held in parts per million and the bracket count follows the rates. A
  year whose source was not found uses the nearest year's figure and says so.
- The Navigator no longer holds a federal SNAP heating and cooling allowance. It held $464 for the
  United States for FY2026 and FY2027, quoted from the Texas Works Handbook, though each state agency
  sets its own (7 CFR 273.9(d)(6)(iii)) and Guam, Hawaii and the Virgin Islands have none (USDA FNS
  FY 2026 SUA table). Migration 038 ends those rows, and the utility allowance lookup no longer falls
  back to a federal amount.
- The Philadelphia wage tax refund now taxes each half of the tax year at its own rate. The City
  changes the rate each July 1 (3.74% from July 1, 2025 and 3.735% from July 1, 2026 for
  residents), and the refund used the rate on the case's date for the whole year. Wages paid
  evenly through 2026 now have $807.30 withheld on $21,600, not $806.76. The screener and the rule
  map's calculation share `resolve_phl_wage_tax_year_rates_ppm` and `phl_wage_tax_withheld_cents`;
  conformance vector 19 now expects a $483.30 refund.
- The Virgin Islands SNAP gross income limit of 200 percent now says that its start date is not
  confirmed (migration 042). The agency's own table gives 175 percent through September 30, 2026, and
  no agency page gives the date 200 percent began, so the Navigator keeps October 1, 2026.
- The federal 7 percent cap on child care co-payments now runs from January 1, 2025 until July 13,
  2026, when HHS rescinded it (91 FR 25796, migration 046). The Navigator held the cap for 2027 only
  and used 7 percent for every other date; from July 13, 2026 a family's co-payment follows its
  jurisdiction's schedule.
- The home page counts 42 programs, credits and tax rules. It counted 44, including "Cross Program"
  and "State Median Income", which are rules several programs share; those are now listed under
  "Rules shared by several programs". The home page's "One policy foundation" now reads "One set of dated rules with their sources",
  and "the same policy foundation" reads "the same rules".
- The state median income, and 60 percent of it, now hold HHS's amount for each federal fiscal year
  (migration 041, 96 series). Each was held at the FY2027 amount from January 2025 to September 2028,
  though LIHEAP must use each year's table from October 1. Kentucky's 60 percent limit for a family of
  four is $57,783 for FY2025, $60,554 for FY2026 and $62,479 for FY2027.
- The yearly money total on the income changes page, and in the cliff checks behind it, now
  subtracts each jurisdiction's income tax. Outside Pennsylvania it left state income tax out, so a
  New York parent with one child and $5,000 a month in wages was shown $2,381.50 a year too much. The
  page's table now lists federal and state income tax and an "Other help" column, so its parts add
  up to the total, and its labels use plain words in place of "1-Cent Statutory Cliffs" and "Net
  Resources".
- Unemployment insurance figures now hold each agency's amount for each period it set (migration
  039, 170 series). Each maximum weekly benefit, taxable wage base and maximum number of weeks was
  held at one amount from January 2025 to September 2028, most of them July 2026's. Kentucky,
  Montana, North Dakota, Texas, Massachusetts and the Virgin Islands had a maximum benefit out of
  date; Nevada's wage base was the 2027 amount; and maximum weeks in Georgia, Kentucky, Louisiana, North
  Carolina and Tennessee were the legal ceiling, though the unemployment rate sets fewer (14, 16, 12,
  12 and 12). Idaho's maximum is 21 weeks at its 3.6% to 3.7% rate under Idaho Code 72-1367(3),
  though its facts sheet says 20. Oregon's maximum benefit keeps its row until a source covers every
  period.
- `db-sync` now loads the pinned rules jawn commit, with a warning, when the latest release cannot
  be loaded, such as a record shape the Navigator cannot read. Before, such a release stopped every
  deploy at its database step, so no fix could go live.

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
