# Medical exemption form checker in the Policy Navigator: design

Written 2026-12-11. Status: awaiting the owner's approval. Nothing in this document is built.

## Intent and why

A person who holds a medical exemption form for the SNAP or Medicaid work rules should be able to upload or photograph it and learn, part by part, whether the form asks for more than the federal rules require. The people who use it are the person asked for the form, the provider asked to sign it, caseworkers, and outreach and advocacy staff.

The owner wants this as a working application, not a fixed page in a browser. Two static checkers exist today, on grahamoneill.com and appliedpolicysystems.com. They work from questions the visitor answers by hand, so they cannot read a state's actual form. The Policy Navigator already scans documents on the server, so the checker becomes a new part of it.

"Passes" means one thing: on each check, the form asks no more than the federal rule requires. It does not mean the person is eligible, and it is not a legal opinion.

## Goals

1. A visitor uploads a form (PDF, PNG, JPEG or TIFF) or photographs one, and gets the result for each check that applies to the program picked (SNAP, Medicaid or both).
2. Each result shows the line of the form it came from, the federal rule's own words, and a link to the primary source.
3. The visitor confirms or changes every proposed answer before any result appears.
4. A short summary, a model form and a letter a provider can sign stay available, as on the static checkers.
5. The rules come from benefit-and-tax-rules, pinned to a commit, so a rule is fixed in one place.

## Non-goals

- No State rule layer in this build. Results state the federal minimum, and say a State or agency may ask for more.
- No eligibility decision for any person.
- No saved forms, accounts or case records. The staff workspace is untouched.

## Anti-goals

- Nothing is sent to an external model or service. A scan that leaves the server fails the design.
- A missing term is never read as "no". If OCR finds no signer list, the answer is Not sure until the visitor says otherwise.
- No result names a State as an example, and none calls a State's form unlawful or invalid. It says the form asks for more than the federal rule requires.
- The page never claims that nothing the visitor types is sent. Uploads do reach the server, and the page says so.
- No file, text or answer is stored. The scan response carries the proposals and quoted lines back to the browser, and the browser keeps them for the visit.

## Constraints

- Public, no sign-in. The owner decided this on 2026-12-11.
- The Navigator's public scan rules apply. The file lives in memory only for the length of one request and is cleared when the request ends. It is capped at 12 MB and 12 pages, one OCR job runs at a time, and no content goes in logs. The 30 minute idle timeout belongs to the staff workspace and does not apply here.
- OCR is local Tesseract. The extracted text proposes answers. The deterministic checks decide.
- Look and feel follow the Navigator's USWDS guidance, with system colors and no claim of official package adoption.
- No Replit files and no Render settings are added.
- The check wording must match the two static checkers, so a visitor gets the same result in each.

## Approaches considered

1. **Pattern matching with confirmation (chosen).** OCR the form locally. Search its text for the terms each check cares about, such as signer titles, requests for a diagnosis, questions about work limits, and records releases. Propose an answer with the quoted line. The visitor confirms. The existing `evaluate` logic gives the result. This follows the Navigator's rule that extraction proposes and rules decide, and it sends nothing out.
2. **A language model reads the form.** It handles odd wording better. It would send documents to an outside service, which the Navigator forbids. Rejected.
3. **OCR for display only.** The visitor still answers every question by hand. It is the safest, and adds little over the static checkers. Kept as the fallback when the extraction quality check says the text is too poor to search.

## Design

**Rules.** Copy the 8 rules from benefit-and-tax-rules at commit `f5f0d91` (the merge commit of pull request 7 on that repository's `main`, on GitHub) into `src/policy_system/data/benefit_and_tax_rules/`, with a manifest of each file's SHA-256 and the commit. The service checks the manifest at start and refuses to serve a check whose rule file fails the hash. Tests fail when a quote in the check data differs from the quote in its rule. The rules are `snap-abawd-medically-unfit-exception`, `snap-abawd-medical-statement-signers`, `snap-abawd-verify-exception-records-first`, `medicaid-community-engagement-medically-frail`, `medicaid-community-engagement-specified-excluded-individual`, `medicaid-community-engagement-frailty-list-and-request-route`, `medicaid-community-engagement-frailty-verification` and `medicaid-community-engagement-good-faith-exemption-duration`.

**Which rule backs which check.** The rule version in force today applies, so the frailty check reads the version from 2026-10-29, which carries the court's change.

| Check | Rule that backs it |
|---|---|
| signers, diagnosis, release | `snap-abawd-medical-statement-signers` |
| question, obvious | `snap-abawd-medically-unfit-exception` |
| records-first (SNAP) | `snap-abawd-verify-exception-records-first` |
| records-first (Medicaid) | `medicaid-community-engagement-frailty-verification` |
| frailty | `medicaid-community-engagement-medically-frail` |
| request-route | `medicaid-community-engagement-frailty-list-and-request-route` |
| the "Do I need a form?" list | `medicaid-community-engagement-specified-excluded-individual` and `snap-abawd-medically-unfit-exception` |
| the start date note | `medicaid-community-engagement-good-faith-exemption-duration` |

The quote test compares each check's embedded quotes with the quote in its rule.

**Check data.** The question wording, answers and findings come from the `form-checks.json` the two sites share, copied with a hash. The Navigator, grahamoneill.com and appliedpolicysystems.com must give the same result for the same answers, and a test compares them.

**Reading the form.** A new module reads OCR text page by page. For each check it holds a list of terms. The signer terms come from the signers rule, so a rule change changes the search. It returns, per check, a proposed answer id, a state of found, not found or unclear, and the quoted lines with line numbers. A not found state maps to Not sure.

**Interfaces.**
- A page at `/form-checker`, with the steps: pick the program, upload, review each proposed answer, see results, print the summary.
- `POST /api/v1/form-check/scan` takes the file and returns proposals.
- `POST /api/v1/form-check/evaluate` takes confirmed answers and returns findings, each with its rule quote and link.
- `GET /api/v1/form-check/checks` lists the checks with their rule citations.
- An MCP tool that takes answers, not files, and returns the same findings.
- A capability card in `ui_capability_cards`, added by a migration, so the Tools directory lists it.

**Privacy copy.** The page says what is held and when it clears, and asks the visitor to use a blank form when they have one and to leave out identity documents.

**Hosting.** Add a Dockerfile that installs Tesseract and starts `policy-system serve`, and Railway configuration. Render has no Tesseract, so scanning there probably fails today. Creating the Railway service, moving data and changing the public address are separate steps that need the owner's go.

**The static checkers.** They stay as the no-upload version. Each site's Tools row for the checker says that the app reads an uploaded form on the server. The Tools row links to the app only after cutover.

## Tests

- Unit tests: every check's answers give the same findings as the site tests; the hash checks; the quote match test; extraction on synthetic form text written for the tests, with no real person's data.
- Browser tests with Playwright, as the Navigator already runs: upload, confirm, results, keyboard use, phone width, print.
- Abuse tests: oversize file, wrong type, 13 pages, a second scan while one runs.

## Left to the builder

- File names, module split and the exact term lists, within the rules above.
- The upload and review layout, within USWDS.
- How the shared check data is copied and hashed.
- The Docker base image and the Tesseract language packs.
- The rate limit numbers, if the existing single slot is not enough.

## Calls made while writing this

These were settled without the owner. Change any of them before approval.
- The scan is stateless: nothing is held after the request, in place of a 30 minute session. A session would let the page show the form beside each proposal, at the cost of storing health documents.
- Each check maps to the rule above, and the version in force today decides.
- Pin `f5f0d91`, the GitHub merge commit.
- Quoted lines carry line numbers, because the extracted text has no page marks. Page numbers would need a change to the existing `extract_document`.

## Not decided here

- The date and method of moving the Navigator to Railway, and its public address.
- The wording of each site's Tools row after cutover.
- A State layer, which is a later project.
