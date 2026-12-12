---
name: Neuro-symbolic policy-service rationale
description: Why this living public-benefit policy service should combine language support with explicit, versioned policy rules, and what analogs use similar patterns.
---

# Product rationale

Treat this as a modular, application-level hybrid when a language model is actively connected: the model helps people ask questions and understand policy; the versioned rules engine and formal checks remain the authority for calculations and eligibility logic. Keep policy changes reviewable by policy owners; do not let a language model silently publish rules or determine eligibility from free-form text.

**Why:** This service has to support residents, tax preparers, caseworkers, policy editors, and API/MCP clients across programs, jurisdictions, and effective dates. A shared explicit rule layer can give those paths repeatable calculations and traceable sources, while language support can make the manual easier to search and understand. Benefits rules have exceptions, thresholds, and changes over time; plausible prose is not enough evidence for a calculation. Georgetown's Policy2Code experiments report that policy documents and templates improve LLM outputs, while complex policy-to-code work still needs expert review: https://digitalgovernmenthub.org/publications/ai-powered-rules-as-code-experiments-with-public-benefits-policy and https://digitalgovernmenthub.org/publications/policy2code-demo-day-recap.

**How to apply:** Use language models for question interpretation, retrieval/tool selection, and explanations grounded in the engine's returned results. Use explicit rules and solver checks for calculations. Preserve jurisdiction, effective dates, source citations, rule steps, and missing-fact states. Require a human policy review for updates. Test the same rule results through the web UI, API, and MCP path.

# Owner controls

Use the application-host Ollama connection as the explicitly selected local model option. Policy publication requires the Owner role. Owner is the application administrator and includes household case-review access. External providers remain opt-in and require clear consent for each request that sends question or case-evaluation content.

**Why:** The owner selected local Ollama and Owner-only publication for this product.

**How to apply:** Keep provider selection visible, do not silently switch providers, and keep policy publishing authorization separate from casework access.

# Classification boundary

Neuro-symbolic AI is a family of architectures, not one required model design. A separate LLM and explicit rule/solver system can count under broad system-level definitions when they interact; stricter work may reserve the label for deeper integration or shared representations. Prefer the precise description "modular/application-level hybrid" and distinguish code that supports that path from a runtime that actually has a language model configured.

**Why:** Academic surveys and comparisons use different boundaries and taxonomies: https://academic.oup.com/nsr/article/9/6/nwac035/6542460, https://link.springer.com/article/10.1007/s00521-024-09960-z, https://link.springer.com/article/10.1007/s10489-021-02394-3, and https://proceedings.mlr.press/v284/chen25b.html. A solver proves properties of the formal input, not that the policy was encoded completely, is current, or was interpreted correctly.

**How to apply:** State which layer is neural and which is symbolic. Report whether the language-model path is active. Do not claim full semantic proof from numeric/citation checks or a solver result alone.

# Product analogs and market uses

- PolicyEngine is the closest tax/benefit pattern found: its deterministic tax-benefit engine supplies intermediate calculations to an LLM for plain-language explanation. This is an AI explanation layer, not evidence that the model decides eligibility: https://www.policyengine.org/us/research/us-household-ai and https://policyengine.github.io/policyengine-core/.
- NYC's screening API and ACCESS NYC use explicit eligibility rules and share a rules engine; its official pages report different program counts (35+ and 40+), so do not repeat one as a timeless figure: https://screeningapidocs.cityofnewyork.us/ and https://www.nyc.gov/site/opportunity/portfolio/nyc-screening-api.page.
- mRelief and 18F illustrate SNAP-specific rules-as-code and pre-screening; 18F intentionally explored a lower-risk pre-screener rather than a final eligibility engine: https://digitalgovernmenthub.org/publications/mrelief/ and https://digitalgovernmenthub.org/publications/18fs-eligibility-apis-initiative/.
- The IRS VITA/TCE chatbot document describes a source-grounded retrieval proof of concept for volunteers during the 2025 tax season, with an expiry after that season; current availability is not established: https://www.irs.gov/pub/irs-pia/vita-genai-pia.pdf.
- Public-sector neuro-symbolic research includes a housing-allowance recommendation prototype and a CalFresh explanation-auditing paper; neither establishes a deployed neuro-symbolic benefits eligibility service: https://www.mdpi.com/2076-3417/15/20/11235 and https://dl.acm.org/doi/10.1145/3805689.3812335.
- Commercial materials position neuro-symbolic methods for industrial knowledge graphs, finance/process automation, credit-risk explanation, compliance, and commercial strategy. Bosch describes industrial research; Kognitos, Prometheux, and EY describe their own products and claims, which are not independent performance validation: https://www.bosch.com/research/bcai/neuro-symbolic-ai, https://www.kognitos.com/platform/neurosymbolic-ai, https://www.prometheux.ai/capabilities/neurosymbolic-ai, and https://www.ey.com/en_us/services/strategy/neurosymbolic-ai.

The owner approved all previously presented analog-derived features. Keep those approved ideas in scope, while verifying each against the real policy sources and current runtime before implementation.

# Analog selection and prediction boundaries

Select analogs by matching workflow shape and controls, not only by matching product names or sectors. Relevant shapes include authoritative source -> versioned rule -> deterministic result -> sourced explanation -> human review, even when the analog serves a different population or does not use the neuro-symbolic label. An analog can suggest a pattern; it cannot transfer legal authority, performance, maturity, or completeness.

**Why:** The user clarified that matching shape and pattern matters more than an exact name match. The supplied portfolio notes map related product families and distinguish policy reference, rule execution, formal assurance, and adjacent service workflows.

**How to apply:** Compare each candidate by its authority, inputs, transformations, checks, user roles, outputs, and review path. Label evidence maturity and state which parts are adaptable; do not infer features from a product name or category.

## Capability-level acceptance

For the current policy-system, the relevant approved analogs set a capability floor: build the real product workflows to at least comparable capability, and exceed them where the product needs to. A source overlay is a transfer format, not a product capability or proof of parity.

**Why:** The owner clarified that the product itself must reach the same capability level as relevant analogs, if not more.

**How to apply:** Compare user outcomes and end-to-end UI, API, and MCP paths against the relevant analogs. Verify the working app before claiming parity; do not count a packaged archive as implementation.

Conformal prediction is distinct from symbolic policy reasoning. It calibrates uncertainty around an existing predictive model and, under exchangeability assumptions, can provide marginal coverage for a defined outcome. That does not verify legal authority, rule completeness, eligibility, or subgroup performance. Do not add conformal methods to the deterministic eligibility path; consider them only for a separate predictive feature with labeled calibration data, group-level evaluation, drift checks, and a safe abstention path.

**Why:** Angelopoulos and Bates, "A Gentle Introduction to Conformal Prediction and Distribution-Free Uncertainty Quantification," arXiv:2107.07511v6 (2022-12-08), explains marginal coverage, group-balanced variants, and limitations under distribution shift: https://arxiv.org/abs/2107.07511. The current policy-system source has no prediction-calibration implementation.

**How to apply:** Keep any future predictive uncertainty output separate from the authoritative policy result, and describe exactly which statistical guarantee is measured and under what data assumptions.
