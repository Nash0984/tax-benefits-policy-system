# Research Notes: Neuro-Symbolic AI for the Living Policy Manual

**Status:** complete
**Depth:** Quick

## Plan

- **Question:** Which neuro-symbolic definitions and market analogs justify a design for this living benefits policy manual, and does the current code meet those definitions?
- **Scope:** Academic definitions; relevant benefits, tax, legal, policy-rule, and decision-support analogs; current public product claims; and the current project code. Select analogs by matching workflow shape, not only exact product names. Exclude Drive materials. Separate verified implementations from vendor claims. No code changes until the evidence identifies a concrete gap.
- **Audience:** Product owner and public-benefit policy expert.
- **Deliverable:** A concise, rendered-citation brief plus the saved product rationale in project memory.

## Focus Areas

| # | Area | Status | Sources |
|---|---|---|---|
| 1 | Neuro-symbolic definitions and architectures | done | 11 |
| 2 | Benefit, tax, legal, and policy-rule analogs | done | 19 |
| 3 | Current products and what they actually use it for | done | 13 |
| 4 | Conformal-prediction boundary and current-app relevance | done | 1 paper + 4 supplied notes |

## Coverage Checklist

- [x] Is neuro-symbolic AI one fixed method or a family of approaches?
- [x] What minimum integration distinguishes it from an LLM merely alongside a rule engine?
- [x] Does the current code meet broad and stricter definitions, based on actual execution paths?
- [x] What properties of a living public-benefit policy manual could justify this approach?
- [x] Which relevant analogs or competitors publicly document neural-symbolic integration, and for what use?
- [x] Which adjacent services use rules, language models, or formal verification without substantiating a neuro-symbolic claim?
- [x] What specific implementation gap is evidenced, and what remains uncertain?
- [x] Is conformal prediction applicable to the current rule evaluator, or only to a separate predictive task?

## Findings Log

_[@key] markers reference sources in research/sources.json; they become numbered citations in the final report._

### Neuro-symbolic definitions and architectures

- The term has no single required architecture. Research spans broad neural-plus-symbolic combinations through tightly integrated or jointly learned systems. [@oxford-neurosymbolic-overview] [@springer-neurosymbolic-survey] [@springer-hybrid-design-patterns]
- LLMs calling external symbolic solvers are recognized hybrid/application-level designs; this is distinct from putting logic inside model training or representations. [@pmlr-neurosymbolic-comparison] [@springer-llm-integration-survey]
- The app's code has a modular path: deterministic policy retrieval/evaluation and Z3 checks, optional LLM tool use, then a limited output check for figures and citations. Live status says no LLM provider is configured, so the preview currently runs rules-only.
- The LLM provider clients use the Python standard library's HTTP support. The app's existing hybrid path does not require adding a model SDK package, but it does require a provider connection to run the neural portion.

### Benefit, tax, legal, and policy-rule analogs

- NYC's public screening API and ACCESS NYC use explicit eligibility rules at scale; official pages differ between 35+ and 40+ programs. Do not present one count as stable. [@nyc-benefits-screening-api] [@nyc-benefits-platform-overview]
- mRelief and 18F illustrate rules-as-code for public-benefit screening; PolicyEngine combines deterministic tax-benefit calculations with LLM explanations of intermediate calculations. [@mrelief-project-snapshot] [@eighteenf-eligibility-api-snapshot] [@policyengine-ai-explanations] [@policyengine-core-docs]
- Georgetown's Policy2Code experiments found LLMs can help draft policy representations, but complex rules require authoritative inputs and human review; experiments are not a deployed replacement for policy staff. [@policy2code-benefits-study] [@policy2code-demo-recap]
- Nava reports prototypes for navigator support and document review; their materials describe human review and do not establish a symbolic decision engine. [@nava-benefits-ai]
- The IRS VITA/TCE PIA describes a retrieval chatbot proof of concept for volunteers during the 2025 filing season and says it would expire after that season; it does not establish present-day availability. [@irs-vita-tce-genai-poc]
- A November 2026 civic-policy preprint describes edition-bound citations and claim verification for public laws, but it is not a benefits engine and does not use solver-based policy adjudication. [@ai-voyager-civic-policy-preprint]

### Current products and what they actually use it for

- A peer-reviewed public-service recommender proposal uses LLM extraction with knowledge-graph and SHACL validation, but its current student housing-allowance example is a prototype, not an end-to-end live service. [@public-service-neurosymbolic-prototype]
- Bosch describes industrial knowledge-graph reasoning and manufacturing analysis. Kognitos, Prometheux, and EY describe finance, compliance, and commercial workflows, but their performance claims are vendor claims, not independent validation. [@bosch-neurosymbolic-research] [@kognitos-neurosymbolic-product] [@prometheux-neurosymbolic-product] [@ey-neurosymbolic-platform]
- A financial legal-analysis preprint evaluates LLM-generated SMT constraints, but it is research evidence, not proof of production suitability for benefits decisions. [@financial-compliance-preprint]
- A 2026 FAccT paper applies formal checks to CalFresh benefit explanations to find legal mismatches; it audits explanations, not the underlying eligibility determination. [@facct-public-sector-legal-accountability]
- A 2026 public-benefit fund announcement lists projects still being developed, piloted, or tested; it documents sector activity, not proven outcomes or neuro-symbolic deployments. The page body says October 22, 2026, while fetched page metadata says April 17, 2025. [@public-benefit-innovation-fund-2026]
- A Stanford public-administration evaluation brief reports that an unemployment-insurance fact-finding assistant did not substantially improve quality or efficiency against a control, underscoring the need to measure benefit against the existing workflow. [@stanford-public-ai-evaluation-brief]
- The owner-provided product-universe and portfolio notes support selecting analogs by workflow shape (authority → rules → checks → explanation/review), not only by exact product name. Treat them as portfolio context, not external validation.
- The supplied conformal-prediction paper describes a calibrated statistical wrapper around a predictive model, not symbolic policy reasoning. Its marginal coverage guarantee depends on exchangeability; group-conditional coverage and drift require separate treatment. [@angelopoulos-bates-conformal-tutorial]
- The current app's source and tests contain no conformal-prediction or predictive-model calibration implementation. Do not transfer `jawn_iee` or `jawn_qc` implementation claims from the supplied pre-repair assessment to this app.

## Conflicts & Open Questions

- Academic sources disagree about the minimum integration required: some use a broad combination definition; others require the neural and symbolic components to inform one another. [@oxford-neurosymbolic-overview] [@springer-hybrid-design-patterns]
- The app supports application-level coupling when an LLM provider is configured, but the current running preview reports no configured LLM. Its output gate checks figures and citations, not every semantic policy claim.
- NYC's official pages say both 35+ and 40+ programs; counts likely differ by page vintage or scope and remain unresolved. [@nyc-benefits-screening-api] [@nyc-benefits-platform-overview]
- The IRS PIA's public posting date is after the chatbot's stated 2025 proof-of-concept expiry; no current production status was established.
- The official public-benefit fund page's fetched publication metadata conflicts with the date printed in its body.
- Public-service and commercial examples vary in maturity: live products, vendor-described deployments, pilots, research prototypes, and aspirational frameworks must remain separate.
- The supplied workflow assessment is explicitly pre-repair and names `jawn_iee`/`jawn_qc` code not found in this workspace. Its code-specific findings remain out of scope for this app.

## Gaps

- No independent evidence reviewed establishes a neuro-symbolic benefits eligibility system in production.
- No independent outcome evaluation reviewed validates the commercial vendors' performance claims for a policy-manual use case.
- Current code's numeric/citation check does not establish that all semantic claims, eligibility conclusions, or rule interpretations are valid.
- No predictive model or calibration pipeline was found in the current app, so conformal prediction has no present role in its eligibility calculations.
- Implementation timing remains constrained by the user's earlier instruction to await the incoming branch merge.
