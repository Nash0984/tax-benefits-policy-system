# Medical Exemption Form Checker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a public, no-sign-in checker to the Policy Navigator that reads an uploaded SNAP or Medicaid medical exemption form and reports, check by check, whether it asks for more than the federal rules require.

**Architecture:** A new package `policy_system/form_checker/` holds pinned rule loading, the check logic ported from the two static checkers, a deterministic text proposer, and a FastAPI router. The scan is stateless: bytes are read, OCR'd by the existing `extract_document`, and cleared in the same request. The visitor confirms every proposed answer, and `evaluate` decides.

**Tech Stack:** Python 3.11, FastAPI, pydantic, pytest, Playwright, the existing local Tesseract OCR, plain USWDS-style HTML and JavaScript.

**Spec:** `docs/superpowers/specs/2026-12-11-medical-exemption-form-checker-design.md`

## Global Constraints

- Public, no sign-in. Nothing is stored. No file, text or answer is logged.
- Nothing is sent to an external model or service.
- A term not found in the text is `not_found`, and the proposed answer is Not sure. It is never read as "no".
- Upload limits are the existing ones: 12 MiB (`MAX_DOCUMENT_BYTES`), 12 pages, one scan at a time (429 when busy).
- Rules are pinned from benefit-and-tax-rules commit `f5f0d91`, with a SHA-256 manifest checked at start.
- The rule version in force on the date asked decides. The default date is today.
- Check wording, answers and findings equal the two static checkers. Python and TypeScript must give the same finding for the same answers.
- No State is named as an example. A form that asks for more "asks for more than the federal rule requires". It is never called unlawful or invalid.
- No Replit files and no Render settings. Follow `.agents/memory` notes: USWDS guidance without claiming package adoption, and small files.
- The page says uploads reach the server and are cleared when the request ends.

## Review Focus

- A document that is not a medical form (a pay stub): every check is `not_found`, the page says so, and the visitor answers by hand. Tested in Task 3 and Task 5.
- An image-only or unreadable scan (`NO_TEXT` or `LIMITED_TEXT`): no proposals, a plain message, manual answers. Tested in Task 4 and Task 5.
- A form line that names "physician assistant" must not also tick "Physician", and "nurse practitioner" must not also tick "Nurse". Tested in Task 3.
- An unknown check id or answer id in `evaluate`: 422 with the bad id named, never a 500. Tested in Task 4.
- An `as_of` date before any rule version applies (before 2026-07-31 for the Medicaid checks): 422 saying no rule version is in force. Tested in Task 2 and Task 4.

---

### Task 1: Check logic and shared check data

**Files:**
- Create: `src/policy_system/form_checker/__init__.py` (empty)
- Create: `src/policy_system/form_checker/checks.py`
- Create: `src/policy_system/data/form_checks.json` (copy of `graham-oneill-website/artifacts/personal-portfolio/src/tools/medical-exemption-form-checker/form-checks.json` at that repo's `main`)
- Create: `tests/data/form_check_parity.json`
- Create: `scripts/generate_form_check_parity.mjs`
- Test: `tests/test_form_checker_checks.py`

**Interfaces:**
- Produces:
  - `Verdict = Literal["follows","asks-more","leaves-out","mixed","unsure"]`
  - `@dataclass(frozen=True) class Answer: id: str; label: str; status: Verdict | None; finding: str | None; required: bool; exclusive: bool`
  - `@dataclass(frozen=True) class Check: id: str; name: str; programs: tuple[str, ...]; question: str; hint: str; kind: Literal["radio","checkbox"]; answers: tuple[Answer, ...]; rule: str; plain: str; source_key: str; paragraph: str`
  - `@dataclass(frozen=True) class Finding: verdict: Verdict; finding: str`
  - `load_checks() -> tuple[Check, ...]`
  - `checks_for(program: str) -> tuple[Check, ...]` where program is `"snap"`, `"medicaid"` or `"both"`
  - `evaluate(check: Check, picked: Sequence[str]) -> Finding | None` (None when nothing is picked; same rules as `form-checker.ts` `evaluate`)
  - `summarize(findings: Sequence[Finding | None]) -> str` (same sentences as `summarize` in `form-checker.ts`)
  - `@dataclass(frozen=True) class NeedItem: id: str; programs: tuple[str, ...]; label: str; note: str; cites: tuple[tuple[str, str], ...]` and `need_matches(ticked: Sequence[str]) -> tuple[NeedItem, ...]` (the "Do I need a form?" list)
  - `build_letter(name: str, programs: Sequence[str], groups: Sequence[int], duration: str, note: str) -> tuple[str, ...]` (same paragraphs as `buildLetter` in `form-checker.ts`)
  - `model_form() -> dict` (the `modelForm` block of the data, unchanged)

- [ ] **Step 1: Generate parity vectors.** `scripts/generate_form_check_parity.mjs` imports `form-checker.ts` from the website repo path given as `argv[2]` and prints JSON: for every radio check, one entry per answer; for the signers check, every subset of the 8 non-exclusive answers plus each exclusive answer alone; each entry holds `check_id`, `picked`, and the TypeScript `evaluate` result. It also prints three `summarize` cases, the `needMatches` result for each single id and for two ids together, and six `buildLetter` cases (SNAP only, Medicaid only, both, with and without a duration and a note). Run: `node --experimental-strip-types scripts/generate_form_check_parity.mjs /home/user/graham-oneill-website/artifacts/personal-portfolio/src/tools/medical-exemption-form-checker/form-checker.ts > tests/data/form_check_parity.json`. Expected: valid JSON, more than 280 entries.
- [ ] **Step 2: Write the failing tests** in `tests/test_form_checker_checks.py`: `test_every_parity_vector_matches_the_typescript_result` (loops all vectors, asserts verdict and finding text equal), `test_summarize_matches_the_typescript_sentences`, `test_need_matches_matches_the_typescript_result`, `test_build_letter_matches_the_typescript_paragraphs`, `test_checks_for_snap_returns_six_checks_and_medicaid_three_with_records_first_shared` (asserts ids), `test_nothing_picked_returns_none`.
- [ ] **Step 3: Run** `python -m pytest tests/test_form_checker_checks.py -v`. Expected: FAIL, module not found.
- [ ] **Step 4: Implement** `checks.py` per the Interfaces block. Load `data/form_checks.json` with `importlib.resources`. Port `evaluate` and `summarize` line for line from `form-checker.ts`.
- [ ] **Step 5: Run the tests.** Expected: all PASS.
- [ ] **Step 6: Commit** `feat: add medical exemption check logic with parity vectors`.

### Task 2: Pinned rules and version lookup

**Files:**
- Create: `src/policy_system/form_checker/rules.py`
- Create: `src/policy_system/data/benefit_and_tax_rules/` holding the 8 rule files from benefit-and-tax-rules at `f5f0d91` and `manifest.json`
- Create: `scripts/pin_form_check_rules.py`
- Test: `tests/test_form_checker_rules.py`

**Interfaces:**
- Consumes: `Check` from Task 1.
- Produces:
  - `RULE_FOR_CHECK: dict[str, tuple[str, ...]]` using the mapping table in the spec (signers, diagnosis and release map to `snap-abawd-medical-statement-signers`, and so on; `records-first` maps to both its SNAP and Medicaid rules)
  - `@dataclass(frozen=True) class RuleQuote: citation: str; locator: str; url: str; text: str`
  - `@dataclass(frozen=True) class RuleInForce: rule_id: str; effective_from: str; quotes: tuple[RuleQuote, ...]; value: object | None`
  - `load_pinned_rules() -> dict[str, dict]` raising `RuntimeError("SHA-256 mismatch: <file>")` when a file differs from `manifest.json`
  - `rule_in_force(rule_id: str, on: date) -> RuleInForce` raising `LookupError(f"No version of {rule_id} is in force on {on}")`
  - `rules_for_check(check_id: str, on: date) -> tuple[RuleInForce, ...]`

- [ ] **Step 1: Write `scripts/pin_form_check_rules.py`.** Given a benefit-and-tax-rules checkout path and a commit, copy the 8 files, write `manifest.json` with `commit`, each file's SHA-256, and the SHA-256 of `form_checks.json`. Run it against `/home/user/benefit-and-tax-rules` after `git checkout f5f0d91` (fetch it first if absent).
- [ ] **Step 2: Write the failing tests:** `test_manifest_hashes_match_files`, `test_a_changed_rule_file_fails_with_sha256_mismatch` (copy to a tmp dir, edit one byte), `test_frailty_before_the_ruling_is_the_first_version` (on 2026-09-01 the version starts 2026-07-31), `test_frailty_after_the_ruling_carries_the_court_quotes` (on 2026-11-01, a quote contains `ultra vires`), `test_a_date_before_2026_07_31_has_no_version_for_medicaid_rules`, `test_every_check_maps_to_existing_rules`, `test_each_quoted_phrase_in_a_check_rule_text_appears_in_its_rules` (take every double-quoted phrase of 4 or more words in `Check.rule`, normalize curly quotes to straight and collapse whitespace, assert it appears in the joined quotes of `rules_for_check`; list every miss in the failure message).
- [ ] **Step 3: Run.** Expected: FAIL.
- [ ] **Step 4: Implement `rules.py`.** Select the version whose `effective.from <= on` and (`to` absent or `on <= to`). Report a failed phrase test to the owner instead of editing `form_checks.json`, which is shared with two sites.
- [ ] **Step 5: Run the tests.** Expected: PASS, or only the phrase test listing named misses to report.
- [ ] **Step 6: Commit** `feat: pin the medical exemption rules from benefit-and-tax-rules`.

### Task 3: Text proposals

**Files:**
- Create: `src/policy_system/form_checker/extract.py`
- Create: `src/policy_system/data/form_check_terms.json`
- Create: `tests/data/form_texts/` with 4 synthetic form texts (`snap_clear.txt`, `snap_overreach.txt`, `medicaid_overreach.txt`, `pay_stub.txt`), written for the tests with no real person's data
- Test: `tests/test_form_checker_extract.py`

**Interfaces:**
- Consumes: `Check`, `checks_for` from Task 1.
- Produces:
  - `@dataclass(frozen=True) class QuotedLine: line: int; text: str`
  - `@dataclass(frozen=True) class Proposal: check_id: str; answer_ids: tuple[str, ...]; state: Literal["found","unclear","not_found"]; quotes: tuple[QuotedLine, ...]`
  - `propose_answers(text: str, program: str) -> tuple[Proposal, ...]` returning one proposal per check in `checks_for(program)`

Behavior the term lists must meet:
- `not_found` gives `answer_ids == ("unsure",)` for radio checks and `("unsure",)` for signers.
- `signers` ticks only the signers whose term matches; `physician assistant` never ticks `physician`, and `nurse practitioner` never ticks `nurse`.
- When two answers of one radio check both match, `state` is `unclear` and `answer_ids` holds the answer that asks for more, so the visitor sees the worst case first.
- Each quote is a whole line of the text, at most 200 characters, with its 1-based line number.

- [ ] **Step 1: Write the failing tests:** `test_clear_snap_form_proposes_follows_answers` (signers all 7 required ticked, diagnosis `optional` or `no`, question `unfit`), `test_overreaching_snap_form_proposes_asks_more` (diagnosis `required`, question `plus-more`, release `required`), `test_overreaching_medicaid_form_proposes_groups_and_limits` (frailty `groups-and-limits`), `test_a_pay_stub_finds_nothing` (every proposal `not_found` with `("unsure",)`), `test_physician_assistant_does_not_tick_physician`, `test_nurse_practitioner_does_not_tick_nurse`, `test_quotes_carry_line_numbers_and_are_whole_lines`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** `extract.py` with the term lists in `form_check_terms.json` (keyed by check id and answer id; the signer terms may also be read from the pinned signers rule). The builder chooses the exact patterns.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: propose answers from form text`.

### Task 4: Scan and evaluate API

**Files:**
- Create: `src/policy_system/form_checker/routes.py`
- Modify: `src/policy_system/public_documents.py` (extract the body-reading loop into `read_upload_body(request) -> bytearray` and expose `SCAN_SLOT`; behavior unchanged)
- Modify: `src/policy_system/api_and_mcp.py` (include the new router next to `public_document_router`, around line 952)
- Test: `tests/test_form_checker_routes.py`

**Interfaces:**
- Consumes: `propose_answers` (Task 3), `evaluate`, `summarize`, `checks_for`, `load_checks` (Task 1), `rules_for_check`, `rule_in_force` (Task 2), `extract_document`, `assess_extraction_quality` from `document_intelligence`.
- Produces: `router = APIRouter()` with
  - `POST /api/v1/form-check/scan?program=snap|medicaid|both` (raw body, content type pdf, png, jpeg or tiff; same 415, 413, 408, 400, 503 and 429 responses as `/api/v1/documents/analyze`) returning `FormScanResponse{extraction_quality, proposals: list[ProposalOut]}`; no extracted text beyond the quoted lines is returned
  - `POST /api/v1/form-check/evaluate` taking `EvaluateRequest{program, answers: dict[str, list[str]], as_of: date | None}` and returning `EvaluateResponse{summary, findings: list[FindingOut]}` where `FindingOut` has `check_id, name, verdict, finding, rule_quotes: list[{citation, locator, url, text}], rule_effective_from`
  - `GET /api/v1/form-check/checks?program=` returning the checks with their questions, answers and `rule_citations`
  - `GET /api/v1/form-check/model` returning `model_form()` and the full "Do I need a form?" items with citations; `POST /api/v1/form-check/need-form` taking `{ticked: list[str]}` and returning `need_matches`; `POST /api/v1/form-check/letter` taking `{name, programs, groups, duration, note}` and returning `{paragraphs: list[str]}`
  - all three set `Cache-Control: no-store, private`

- [ ] **Step 1: Write the failing tests** with `TestClient`, patching `extract_document` where OCR is needed: `test_scan_returns_proposals_and_no_full_text`, `test_scan_of_no_text_returns_quality_no_text_and_no_proposals`, `test_scan_rejects_a_wrong_content_type_with_415`, `test_a_second_scan_while_busy_returns_429` (hold `SCAN_SLOT`), `test_scan_clears_the_slot_after_an_error`, `test_evaluate_matches_the_parity_vectors_for_a_sample`, `test_evaluate_with_an_unknown_check_id_is_422_and_names_it`, `test_evaluate_with_an_unknown_answer_id_is_422_and_names_it`, `test_evaluate_before_any_rule_version_is_422`, `test_findings_carry_rule_quotes_and_a_primary_link`, `test_letter_endpoint_matches_build_letter`, `test_need_form_endpoint_lists_the_matching_ways`, `test_no_response_echoes_the_uploaded_bytes`, `test_existing_document_analyze_tests_still_pass` (run `tests/test_document_verification.py`).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** the three endpoints and the refactor. Reuse the busy and error handling of `analyze_public_document`. Clear the body in `finally`.
- [ ] **Step 4: Run** `python -m pytest tests/test_form_checker_routes.py tests/test_document_verification.py -v`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: add form check scan and evaluate endpoints`.

### Task 5: Page, tool card and browser test

**Files:**
- Create: `src/policy_system/ui/form_checker.html`
- Create: `src/policy_system/ui/static/form-checker.js`
- Create: `src/policy_system/migrations/019_form_checker_capability_card.sql`
- Modify: `src/policy_system/web_routes.py` (add `GET /form-checker`)
- Modify: `src/policy_system/ui_pages.py` (add `"form_checker.html": "/form-checker"` to the active-path map near line 104)
- Test: `tests/test_form_checker_page.py`, `tests/browser_form_checker.py`

**Interfaces:**
- Consumes: the three endpoints of Task 4.
- Produces: page route `/form-checker`; one `ui_capability_cards` row with `href '/form-checker'`, group `Check documents and income`, `access 'No sign-in'`, `access_type 'public'`.

The page also holds the "Do I need a form?" list, the model form and a printable letter, from the Task 4 endpoints. It follows `glossary.html` structure and the Navigator's USWDS guidance. Steps on one page: pick the program; upload or photograph (`<input type="file" accept="application/pdf,image/*" capture>`); review each proposed answer with its quoted lines and change any; see results with rule quote and link; print a summary. It states: uploads reach the server, are cleared when the request ends, use a blank form if you have one, leave out identity documents. When quality is `NO_TEXT` or `LIMITED_TEXT`, or every proposal is `not_found`, it says so and shows the questions for hand answers.

- [ ] **Step 1: Write the failing tests:** `test_page_renders_with_the_privacy_statement` (200, contains `cleared when the request ends`), `test_page_never_claims_nothing_is_sent` (does not contain `Nothing you type is sent`), `test_the_tool_card_is_in_the_directory` (seed repo lists `/form-checker` as public), `test_page_is_listed_in_the_active_path_map`. Browser test `tests/browser_form_checker.py` (style of `browser_public_documents.py`) at widths 390 and 1280: upload a generated text PDF, confirm each proposal by keyboard, reach results, print view shows the summary only; a pay stub upload shows the hand-answer message.
- [ ] **Step 2: Run the Python tests.** Expected: FAIL.
- [ ] **Step 3: Implement** the page, script, route, map entry and migration. The script uses `fetch` with the raw file body and `Content-Type` set to the file's type.
- [ ] **Step 4: Run** `python -m pytest tests/test_form_checker_page.py -v`, then the browser test as the other `browser_*` tests are run. Expected: PASS. If Tesseract is missing, the browser test uploads a text PDF, which needs no OCR.
- [ ] **Step 5: Commit** `feat: add the form checker page and tool card`.

### Task 6: MCP tool

**Files:**
- Modify: `src/policy_system/mcp_tools.py` (new `@mcp.tool()` next to the existing ones)
- Test: `tests/test_form_checker_mcp.py`

**Interfaces:**
- Consumes: `evaluate`, `summarize`, `rules_for_check`.
- Produces: `check_medical_exemption_form(program: str, answers: dict[str, list[str]], as_of: str | None = None) -> dict` returning the same body as `/api/v1/form-check/evaluate`. It takes answers, never files.

- [ ] **Step 1: Write the failing tests:** `test_tool_is_registered`, `test_tool_returns_the_same_findings_as_the_endpoint`, `test_tool_rejects_an_unknown_answer_id`.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: add the form check MCP tool`.

### Task 7: Railway hosting files and docs

**Files:**
- Create: `Dockerfile`, `.dockerignore`, `railway.json`, `docs/railway-deployment.md`
- Modify: `README.md` (add the checker to the capability list), `pyproject.toml` (only if the new data folders are not covered by `data/*.json`; add `data/benefit_and_tax_rules/*.json`)
- Test: `tests/test_packaging.py`

**Interfaces:**
- Produces: a Docker image that installs `tesseract-ocr`, runs `pip install .`, and starts `policy-system serve --host 0.0.0.0 --port ${PORT}`; a `railway.json` health check on `/api/build`.

- [ ] **Step 1: Write the failing test** `test_wheel_contains_the_pinned_rules_and_check_data` (build the wheel in a tmp dir, assert it lists `data/form_checks.json`, `data/form_check_terms.json`, the 8 rule files and `manifest.json`).
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3:** Fix `pyproject.toml` if needed, add the Docker and Railway files. `docs/railway-deployment.md` lists the variables the service needs and says the cutover (service creation, database move, address change) is the owner's step and not part of this change.
- [ ] **Step 4: Run** the packaging test, then `docker build .` if Docker exists in the session. Expected: PASS. If Docker is absent, say so in the pull request as not verified.
- [ ] **Step 5: Commit** `chore: add Railway hosting files for the Navigator`.

### Task 8: Whole-branch check

- [ ] **Step 1:** Run `python -m pytest` and `ruff check src tests` and `mypy src`. Expected: all pass, with the existing results unchanged.
- [ ] **Step 2:** Open a draft pull request using the repository template if one exists. List the files, the commands run and what was not verified (Docker build, a real Tesseract scan, the Railway cutover).
