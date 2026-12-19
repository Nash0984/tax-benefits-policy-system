# Plan: the Navigator reads its rules from rules jawn

December 19, 2026. A plan for review. Nothing in the Navigator changes until it is approved.

Decided by Graham on December 19, 2026: "It's all the same system. It should take all the
figures." Every figure the Navigator uses comes from rules jawn, and the Navigator keeps no
figures of its own. Also on December 19: "One address" for every tool that reads rules jawn.

## Bottom line

- The Navigator does not read rules jawn (`Nash0984/rules-jawn`, formerly
  `Nash0984/benefit-and-tax-rules`) today. Its 7,310 figures come from its own seed SQL.
- Rules jawn holds only 236 of the Navigator's 6,955 figure series under matching ids. 234 of the
  235 in force on November 29, 2026 match the Navigator once units are converted.
- The one that differs is a real error in rules jawn: its `register.snap-homeless-shelter-cap-cents.default.us`
  says $143 for FY2026 and FY2027. FNS's cost-of-living memos say $198.99 and $205.66, and rules
  jawn's own `snap.param.homeless-ded` already has the right figures. One figure, two records, two
  answers.
- The three tools that already read rules jawn each take it a different way: newest release,
  a commit pinned on December 10, or a live API at a second address. The Navigator should follow
  one written pattern, and the other tools should converge on it.
- Recommended for the Navigator: pin one exact rules jawn release in a lock file, check its hashes,
  load its records into the Navigator's PostgreSQL, and read every figure from them.
- First, the Navigator's figures that rules jawn lacks move into rules jawn with their quotes, so
  the move ends with one copy of each figure. Each figure is checked on the way in; where the two
  differ (as with the homeless shelter deduction), the primary source decides.

## How the other tools read rules jawn today

Read from each repository's main branch on December 19, 2026.

| Tool | Where it gets rules | Which release | Checks | What runs the rules |
|---|---|---|---|---|
| grahamoneill.com screener (`graham-oneill-website`) | At build, `scripts/rules-loading/copy-benefit-and-tax-rules.mjs --from-api` reads the Worker `benefit-and-tax-rules-api.graham-oneill.workers.dev`; the page also fetches the same release at run time and falls back to the bundled copy | The newest published release; the bundled copy is commit `e7a2769` (Dec 16, version `1.2.0-pre`), 132 commits behind main | Manifest SHA-256, every rule against the manifest, engine byte for byte; fails the build on a difference | rules jawn's own engine, `rule-book.js`, copied unchanged |
| `jawn_the_younger` | A copy checked into `rules/shared/`, with `release-lock.json` and `manifest.json` | Commit `937c67c` (Dec 10), under the old repository name, 286 commits behind main and before `v1.1.0` | Every record's hash at startup; four Pennsylvania records added locally replace the shared ones | Its own compiler from rule logic to Z3 (`src/rules/shared/`) |
| `partner-change-reporting` | A live API at `rules.appliedpolicysystems.com` (`/v1/releases/latest`, cached 60 seconds), with pinned releases kept in a `shared_rule_releases` table | Newest live release, or the active row in its database | In the code read (`shared-rule-store.js`), the live path reads release details only; hash checks were not found there | Its own Z3 rule-record engine |

Differences to settle across all tools, for the rules jawn channel:

1. **Two API addresses.** The website uses the `workers.dev` address and
   `partner-change-reporting` uses `rules.appliedpolicysystems.com`. One public address, named in
   rules jawn's README, keeps every tool on the same service.
2. **Three release choices.** Newest, an old pin, and newest-or-database. Rules jawn's README
   allows a live API or exact-release packs, and its own review (`docs/rule-distribution-and-comparison.md`)
   notes there is no staging channel. So a tool that takes "newest" gets every rules change the
   moment it is published, with no test first.
3. **Three engines.** The README says app code "does not decide eligibility or figures
   independently" and that `RuleBook` evaluates rules. Two tools run their own engines today, and
   the Navigator runs its own Python evaluator too.
4. **Old names.** `jawn_the_younger`'s lock and `partner-change-reporting`'s default still say
   `Nash0984/benefit-and-tax-rules`. GitHub redirects it, so nothing breaks today.

## What the Navigator should do

The Navigator answers questions about any past date and keeps its policy data in PostgreSQL (a
standing rule in `CLAUDE.md`). It is a server app and must keep working when the rules API is
down. That points to an exact, pinned release loaded into its own database. This is the
`jawn_the_younger` pattern, with the website's hash checks:

1. **Lock file.** `rules-jawn/release-lock.json` names the repository, the commit, the commit
   time and the SHA-256 of every record the Navigator reads. A rules update is a pull request
   that changes this file, so CI tests the new commit before it reaches visitors.
2. **Pinned records.** `rules-jawn/records/` holds those records byte for byte, at their rules
   jawn paths. Loading stops if any record's hash differs from the lock. The app reads no rules
   address at run time, so it keeps working when the rules API is down.
3. **Pin command.** `policy-system pin-rules-jawn CHECKOUT` writes the lock and records from a
   rules jawn checkout. It takes a `register.*` record only when its values, quotes and source
   hosts agree with the Navigator, and lists every record it leaves out with the reason.
4. **Load.** `policy-system db-sync` loads the pinned figures into PostgreSQL after the
   migrations: each row whose citation, quote, address or value differs is closed and replaced,
   so the history keeps both. The seed repository does the same in memory. Running it again
   changes nothing.
5. **Agree, then switch.** A test compares every mapped series on every effective date in both
   sources. When every series agrees, the Navigator reads all of them from rules jawn and a
   numbered migration retires its seed figures. A disagreement is settled first, in rules jawn,
   from the primary source.
6. **Same answers.** The full test suite and the conformance vectors must pass unchanged after
   each batch.

Rule logic stays in the Navigator's evaluator in this plan. It takes figures only, which is how
rules jawn's own release packs and `RuleBook.value(id, facts, day)` are meant to be read. Running
rules jawn's logic through `RuleBook` would mean calling a JavaScript engine from Python or calling
the API for every evaluation; that is a separate decision, listed below.

## What rules jawn would need to add or fix

1. **About 6,700 figure series.** The Navigator has 6,955 series across 326 figure names and 61
   jurisdictions. 236 match a rules jawn id. Some of the rest may exist under other ids (as the
   homeless shelter figure does); the map in step 4 will give the true count. The rest move from
   the Navigator's seed SQL into rules jawn rule files, each with its citation, verbatim quote,
   quote SHA-256, source address and effective dates, through rules jawn's own checks. That is a
   rules jawn pull request, made in coordination with the rules jawn channel.
2. **A quote for every figure.** All 7,310 Navigator figures carry a verbatim source quote, its
   SHA-256 and a source address. In rules jawn a quote is optional: 5,506 of 7,827 active versions
   have one, though all 449 active versions of the 236 matching records do.
3. **The agency's new address.** USDA's Food and Nutrition Service is now the Food and
   Nutrition Administration, and its pages moved to `www.fna.usda.gov`; the old addresses
   redirect there. Rules jawn already uses the new address. The Navigator's own figures still
   use the old one, which works through the redirects.
4. **Eleven quotes that differ from the Navigator's.** Rules jawn's quotes for the LIHEAP income
   standard, the child tax credit figures, the EITC investment income cap, the SNAP medical
   deduction floor, Pennsylvania's income tax rate, a VITA document rule and New Mexico's CHIP
   and SNAP limits differ from the Navigator's. Migrations 016 to 018 corrected several of these
   after checking the statute: the LIHEAP sentence in rules jawn is the one migration 017
   removed because it is not the text of 42 U.S.C. 8624(b)(2)(B).
5. **The homeless shelter correction.** Set `register.snap-homeless-shelter-cap-cents.default.us`
   to $198.99 (FY2026) and $205.66 (FY2027), or retire it in favor of `snap.param.homeless-ded`,
   and check for other ids that hold the same figure.
6. **The Navigator's chapters stay in the Navigator.** Its 1,404 manual chapters (summaries,
   practitioner guides and quoted authority) are manual text, not rules, and are not part of this
   switch.

## Decisions for Graham

1. Decided: all figures come from rules jawn. Rule logic stays in the Navigator's evaluator for
   now; moving the logic to `RuleBook` is a later decision.
2. Decided: one rules jawn address for every tool. The rules jawn channel picks it and moves the
   website and `partner-change-reporting` to it. The Navigator pins an exact commit, so it reads
   no address at run time.

## Not checked

- Open pull requests in rules jawn, including the Social Security work: this session could read
  the code on main but not the repository's pull requests. Main has recent Social Security commits
  (15 rule files under `rules/US/social-security-oasdi-and-ssdi/`).
- The live Worker and API addresses: not called from this session.
- `partner-change-reporting`: only its shared rule store was read.
