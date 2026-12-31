# Task-first rebuild on the rules jawn engine

Status: draft for owner approval, 2026-12-31.

## Intent

The owner reports that the UI needs a redesign, the workflows need rework, and the app does not
make sense to use. The owner chose to rebuild the workflows starting from tasks, and to run a
pinned rules jawn release in a local Node process.

## What the app does today

- The home page has 80 links and 1,761 words. The task list shows 27 tasks.
- The screener puts 47 fields on one page. Its answer sits below several unrelated buttons.
- Figures come partly from rules jawn: 140 records pinned at commit 1826d6a.
- The app decides eligibility with its own Python code in `src/policy_system/rules/`.

## Goals

1. A person picks a task, answers only what that task needs, and gets one result page.
2. Rules jawn decides. The app collects facts, reads documents and explains results.
3. Every result names the rule, version, source and release that produced it.
4. The app keeps working when the public rules API is down.

## Non-goals

- No AI decides an outcome.
- No change to access roles, sign-in, or stored case records.
- No removal of any document reading path.
- No new videos until the first rebuilt task is live.

## Constraints

`CLAUDE.md` applies: runs on any host, PostgreSQL for stored data, USWDS 3, changes made in the
real app. The three approved journeys (benefits help, casework, rules and integrations) stay.

## Approaches

| Question | Options | Picked |
|---|---|---|
| UI | start from tasks; separate sites per audience; tidy current pages | start from tasks (owner) |
| Engine | local Node process; hosted API; keep Python and compare | local Node process (owner) |

Separate sites would end the shared workbench. Tidying would keep the same workflows. The hosted
API stops when the network does. Keeping Python leaves two engines for good.

## The boundary

| Side | Holds | May not |
|---|---|---|
| Kernel (Node, rules jawn files) | rules, engine, catalogs | call the network, call AI, read household data from disk |
| App (Python) | pages, documents, storage, access, explanations | compute an outcome for a moved program |

- The app starts one Node child process and exchanges one JSON object per line on stdin and stdout.
  No port is opened.
- Request: program or rule id, jurisdiction, date, facts or household roster.
- Response: value, rule id, version dates, sources, missing facts, release commit and engine hash.
- `pin-rules-jawn` writes the whole release pack and engine next to the lock file, with hashes.
  The kernel refuses to start on any hash mismatch.
- If the process dies, the app restarts it once. After that the page says the check is unavailable.
  The app never falls back to a different answer.
- The container image adds Node 22.

## Coverage gap, and how programs move

Rules jawn at 8989724 registers 52 partial program decisions and no complete one. Of 6,344
program and place pairs, 5,029 are not modelled. SNAP has registered decisions for US and CA only.

So programs move one at a time. A program and place moves when both engines agree on every
existing test case and each difference has been settled from the primary source. Until then the
Python code answers for it. The result page shows the same layout either way and names which
engine answered. Missing rules are added in rules jawn, through its own review.

## The task pages

- Home: one sentence, then the tasks under the three journeys.
- A task: one topic per step (where, who, income, costs), with a way back. Answers travel with the
  form posts and are not stored.
- After each step the app asks the kernel which facts are still missing, and asks only those.
- Result: the answer first, then what is missing, then why with sources, then next actions.
- USWDS 3 step indicator, form and summary components. No internal field names on any page.

## Order of work

1. Kernel process, release pack and contract tests.
2. Household screening as a task flow, with SNAP moved first where parity holds.
3. The other benefits help tasks. Then casework, then rules and integrations.

Each step is its own plan and pull request. Old pages are deleted when their replacement ships.

## Testing

Contract tests for every request and response field. A parity test per moved program. A hash
mismatch test and a dead process test. Browser tests for each task at phone and desktop widths.

## Left to the builder

File layout, message field names, and the order of benefits help tasks after screening.
