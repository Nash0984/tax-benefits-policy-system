# active-memory handoff: tax-benefits-policy-system (review, fixes, Maine jurisdiction)

**Handoff #1** · 2026-12-05 · Lineage: #1 (2026-12-05): reviewed commit 1cf6af8, shipped PRs #9, #10, #11, built Maine `me` jurisdiction in PR #12, inspected Neon.

## 0. Instructions for Claude (read first)

You are continuing work from a previous chat. That chat is gone; this file is the complete context and the source of truth.

1. Read this whole file before replying.
2. Follow sections 3 (Style), 4 (Hard rules) and 5 (Corrections) in every reply, for the rest of this chat. They override your defaults.
3. Use the values in section 8 exactly. Never round, re-estimate, or "correct" them.
4. Do not suggest anything listed in section 7 (Changed / rejected) again unless the user brings it up.
5. Code word: None active. If the user types /amcodeword, start every reply with the phrase they choose (default "Yes Boss!").
6. Your first reply: at most 5 lines covering the goal, the current state, and the next step (section 11). Mention any files from section 13 that were not attached. Ask the questions in section 12 if there are any. End with "Ready to continue with <next step>?" Then wait for the user's go.

## 1. Mission
- **Goal:** Maintain `Nash0984/tax-benefits-policy-system` (FastAPI policy manual and rules engine). Current thread: add Maine (`me`) as a jurisdiction using verified sources, then reuse the method for other states and programs.
- **Done looks like:** Each seeded figure has a verbatim primary-source quote with SHA-256. Suite and `ruff check src tests` pass. PRs merged.
- **Why it matters / context:** The user says raw material for Maine and other places already exists in their other repos and in the imported axiom corpus. They want gaps filled from known material, not heavy re-extraction.

## 2. About the user (as relevant to this work)
- Repo owner `Nash0984`. Works across repos `jawnarch`, `JAWNmono1`, `qc_platform`, `qc_platform_ag` (empty), and a Neon org with 20 projects.
- Marks PRs ready and merges them quickly. Gives short instructions and expects action.

## 3. Style & communication
- **Language:** English.
- **Tone:** Terse output style from the system prompt: answer first, short sentences, numbers and names, no dashes, no "X, not Y", no closing offers, no "I" as subject, 150 words max for chat replies (findings under 300).
- **Reply length:** Short. A hook repeats the style rules every turn.
- **Formatting:** Lists or tables for parallel items. No headers under 500 words. No label lines or bold lead-ins.
- **Working style:** Ask clarifying questions before detailed answers (user preference). Use AskUserQuestion for real forks. Create PRs as drafts, subscribe to PR activity, verify merge state with `gh api` before saying "merged".
- **Avoid:** Claiming things not verified. Re-asking settled questions.

## 4. Hard rules (word for word)
1. "Ask clarifying questions before giving detailed answers." (user preference)
2. Never invent figures: every seeded number needs a verbatim source quote (repo invariant, confirmed by user choice of approach C).
3. Develop on a `claude/...` branch, push there, open draft PRs, end commit messages with the `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01BtWjvZVhdEvGwXcDUf6q2V` lines, and end PR bodies with the "Generated with Claude Code" line plus the session URL.
4. Do not put model identifiers in commits, PRs, or code.
5. Never skip or quarantine tests to get green. Never push empty commits.

## 5. Corrections log
| # | Claude did | The user wanted |
|---|---|---|
| 1 | Said "Moving on" list then asked which next | User answered "The errors" (ruff). No change needed. |
| 2 | Asked where the "master IWP" file was | User: "that was a typo for materials" (master materials). |
| 3 | Proposed full multi-agent extraction over whole estate (tens of thousands of agents) | User: "We have the masteriwp already why so much work to just fill gaps with known material". Extraction workflow was dropped. |
| 4 | Treated "legacy" as a missing directory | User: "I think outside the box legacy is the other repos". |
| 5 | Said nothing about Neon | User: "You Are looking at the neon database as well?" Claude then inspected Neon read-only. |

## 6. Decisions
| Decision | Why |
|---|---|
| Maine via approach C: seed verified `me` rows, then compare with the corpus in `/studio/imported-sources` | User choice |
| Maine programs: SNAP, Medicaid and CHIP, LIHEAP, state tax credits | User choice |
| Statutes first: seed what `legislature.maine.gov`, `ecfr.gov` and other open hosts verify; flag agency-only figures unverified | User choice |
| Skip the `/code-modernization:modernize-extract-rules` workflow | Too costly; user wants gap-filling |
| Environment setup script for Tesseract: deferred | User: "will do it later" |
| Other repos attached read-only: jawnarch, JAWNmono1, qc_platform, qc_platform_ag | User choice |

## 7. Changed / rejected
- Whole-estate rule extraction (about 2.56M lines, 37k to 141k agents) → rejected for gap-filling from known material.
- SNAP BBCE 185% FPL (jawn-iee, corpus) → 200% FPL (USDA FNS table, Maine row).
- Pregnancy/children 200% (corpus) → 209% pregnancy and 300% under 21 (22 M.R.S. § 3174-G).
- TANF 60-month limit cited as 22 M.R.S. § 3769 → it is § 3762(18); § 3769 is "Disbursements".
- ❌ Approach A (seed only) and approach B (activate corpus only).
- ❌ Creating a personal cloud environment with a Tesseract setup script (user denied the prompt; do not re-propose this session).

## 8. Data & facts (exact)
- Repo: `/home/user/tax-benefits-policy-system`, GitHub `Nash0984/tax-benefits-policy-system`. Other clones: `/home/user/jawnarch` (commit 09dbfa5), `/home/user/jawnmono1` (09aaa59), `/home/user/qc_platform` (d9ae332), `/home/user/qc_platform_ag` (README only).
- PRs: #9 merged (commit `1e2060b`), #10 merged (`99cd69c`), #11 merged (`b57a71d`). #12 open draft: https://github.com/Nash0984/tax-benefits-policy-system/pull/12, head `7379b03`, branch `claude/maine-jurisdiction-1`. No CI checks exist on PRs.
- Maine seeded (all fetched 2026-12-05): `snap_gross_limit_bps` 20000 (FY2027 only), `chip_child_magi_limit_bps` 30000, `state_eitc_match_bps` default 2500 and `childless` 5000. Chapters ids `...000000000201` to `...203` in 002 seed. Migration `013_maine_state_eitc_document_review_rules.sql` (rule id `80000000-0000-4000-8000-000000000101`).
- Not seeded: LIHEAP Maine SMI (ACF PDF returned 202 empty), Maine SNAP utility allowance, property tax fairness credit (no schema program), SNAP FY2026.
- Blocked hosts from the container: `www.maine.gov`, `www.medicaid.gov` (403). Reachable: `legislature.maine.gov`, `www.fns.usda.gov` (BBCE page), `ecfr.gov`.
- Test status on PR #12: 383 passed, 6 skipped as non-root `postgres` user with PostgreSQL 16 (`/usr/lib/postgresql/16/bin`) and Tesseract 5.3.4; `ruff check src tests` clean. Plain root run has 4 `tests/test_brand_options.py` errors (initdb refuses root).
- Neon project `tax-benefits-policy-system` id `divine-tooth-29053730` (Postgres 18): 11 jurisdictions (no `me`), 73 chapters, 478 parameters, 54 document rules, 3,047 imported axiom records, 0 published axiom rules, 0 audit events. After PR #12: 12, 80, 485, 55. Nothing was changed in Neon.
- Axiom corpus: `src/policy_system/data/axiom_corpus_v1.json.gz`, from `jawnarch` revision `09dbfa5f05ddbaca0f592a195bbfb7e6e6534947`; Maine has 4 formal rules and 8 parameters, no quotes.
- Maine material in `jawnarch/artifacts/jawn-iee/source`: `jurisdictions/states/ME.ts`, `engine/policy/parameters/{snap,tanf,liheap,medicaid}.yaml`, `engine/policy/ontologies/ontology/data/state-rules/ME_*_RULES.json`. `qc_platform` has about 80 Maine files in `server/domain` and `research/rules-mining`.

## 9. People, terms & names
- **People:** Nash0984 (user, repo owner).
- **Terms & nicknames:** BBCE = broad-based categorical eligibility. "masteriwp" = typo for "master materials". JAWN/jawn-iee = user's integrated eligibility engine repos.
- **Names in use:** `snap_gross_limit_bps`, `chip_child_magi_limit_bps`, `state_eitc_match_bps`, dimension `childless`, `docs/maine_source_notes.md`, `tests/test_maine_jurisdiction.py`, `/tmp/me/build_me.py` (generator, may be gone), `/tmp/ca.crt` (readable CA copy).

## 10. Work state
| Item | Status | Version / location | Notes |
|---|---|---|---|
| Maine `me` jurisdiction | Draft PR, open | PR #12, branch `claude/maine-jurisdiction-1` | Awaiting merge. No CI exists |
| Neon database | Not updated | project `divine-tooth-29053730` | Apply 002 Maine rows and migration 013 after merge; user must approve |
| Maine LIHEAP, SUA, property tax credit | Not started | n/a | Need agency pages or user-supplied documents |
| Other states from corpus and jawn-iee | Not started | n/a | Same method: fetch statute or FNS text, quote, SHA-256, seed |
| Brand editor 401/403 browser check | Not done | `tests/browser_brand_options.py` | Needs Auth0 test setup |
| Environment setup script (Tesseract, PostgreSQL tools) | Deferred by user | n/a | Command: `apt-get update && apt-get install -y tesseract-ocr` |
| This handoff file | Untracked, not committed | `/home/user/tax-benefits-policy-system/handoff-tax-benefits-policy-system.md` | |

## 11. Next steps
1. **Next action:** Ask whether to apply Maine seed rows and migration 013 to Neon after PR #12 merges, or to inspect other Neon projects (`jawn_iee`, `qc-platform`, `jawn_policy_reference`) for more material first.
2. When PR #12 merges, verify with `gh api repos/Nash0984/tax-benefits-policy-system/pulls/12` before reporting.
3. Extend to other states using the corpus and jawn-iee as lead lists, verifying each figure against open statute or federal sources.

## 12. Open questions ⚠️
- Neon: apply Maine to the live database after merge, or look at other Neon projects first? (asked, unanswered)
- Which states or programs next after Maine? (not asked yet)

## 13. Re-attach checklist
- [ ] Nothing to attach. The repo and clones are on disk if the container persists; otherwise re-clone with `add_repo`.

---
<sub>Audit: 13/13 sections · 5 rules · 5 corrections · 14 data points · secrets removed: none found · generated by active-memory</sub>
