"""User-facing entry points for the application's real workflows."""

GOAL_SECTIONS = (
    dict(path="/benefits", title="Find benefits and tax help", nav="Benefits and tax help",
         description="Check household programs, explore how income changes affect results, "
                     "and find an official next step.",
         related=("/documents-and-income", "/understand-policy")),
    dict(path="/documents-and-income", title="Check documents and income",
         nav="Documents and income",
         description="Check documents against program verification requirements, review and "
                     "correct extracted facts, and compare conflicting evidence. "
                     "Pay conversion is a separate optional step.",
         related=("/benefits", "/case-review")),
    dict(path="/understand-policy", title="Understand policy", nav="Understand policy",
         description="Ask a source-linked question, read the manual, understand terms, "
                     "and compare rules across dates.",
         related=("/benefits", "/maintain-policy")),
    dict(path="/case-review", title="Review cases and quality", nav="Review cases and quality",
         description="Inspect calculations, prepare review drafts, check cases, "
                     "and complete authorized quality-control work.",
         related=("/documents-and-income", "/understand-policy")),
    dict(path="/partner-certifications", title="Partner certifications",
         nav="Partner certifications",
         description="Submit and track certifications, correct returned records, "
                     "or review partner organizations and submissions.",
         related=("/case-review", "/understand-policy")),
    dict(path="/maintain-policy", title="Maintain policy", nav="Maintain policy",
         description="Draft and check policy revisions, verify source excerpts, "
                     "publish authorized changes, and monitor policy dates.",
         related=("/understand-policy", "/case-review")),
)

STAFF_PAGES = {
    "/staff/documents": ("Scan and review staff documents", "documents"),
    "/staff/case-reviews": ("Review sampled cases and corrections", "reviews"),
    "/staff/qc-exports": ("Prepare USDA SNAP quality-control exports", "exports"),
}

CAPABILITY_CARDS = [
    dict(title="Check household program rules", href="/screener",
         group="Find benefits and tax help",
         audience="Residents and professionals", access="No sign-in", access_type="public",
         description="Run the household rules and see calculations and source citations."),
    dict(title="Scan and review documents", href="/document-scan",
         group="Check documents and income",
         audience="Anyone using their own or authorized documents",
          access="No sign-in", access_type="public",
         description="Check an authorized document against program verification requirements. "
                     "Review extracted facts, correct errors, and recheck the evidence. "
                     "Pay conversion is optional."),
    dict(title="Ask a grounded policy question", href="/chat", group="Understand policy",
         audience="Residents and professionals", access="No sign-in; model availability is shown",
         access_type="public",
         description="Ask about stored policy, inspect citations, "
                     "and select available model modes."),
    dict(title="Look up rules and terminology", href="/navigator", group="Understand policy",
         audience="Residents and professionals", access="No sign-in", access_type="public",
         description="Search the living manual, source quotes, figures and term help."),
    dict(title="Browse the plain-language glossary", href="/glossary", group="Understand policy",
         audience="Residents and professionals", access="No sign-in", access_type="public",
         description="Search plain-language program terms and open the linked government sources."),
    dict(title="Compare rule versions", href="/rule-map", group="Understand policy",
         audience="Residents and professionals", access="No sign-in", access_type="public",
         description="Compare policy versions and figures across dates."),
    dict(title="Find official next steps", href="/tasks#referral-finder",
         group="Find benefits and tax help",
         audience="Residents and professionals", access="No sign-in", access_type="public",
         description="Find verified government links for a jurisdiction and program."),
    dict(title="Convert pay to monthly income", href="/pay-conversion",
         group="Check documents and income",
         audience="Residents and professionals", access="No sign-in",
          access_type="public",
         description="Convert weekly, biweekly, twice-monthly or monthly pay with the rule trace."),
    dict(title="Analyze an income change", href="/cliffs", group="Find benefits and tax help",
         audience="Residents and professionals", access="No sign-in",
          access_type="public",
         description="Compare program results while changing one person's monthly wages."),
    dict(title="Prepare English or Spanish notice drafts", href="/notices",
         group="Review cases and quality",
         audience="Residents and professionals", access="No sign-in",
         access_type="public",
         description="Prepare English, Spanish or bilingual review drafts, not agency notices."),
    dict(title="Prorate initial SNAP benefits", href="/proration",
         group="Review cases and quality",
         audience="Residents and professionals", access="No sign-in",
         access_type="public",
         description="Calculate the initial-month amount with the selected proration method."),
    dict(title="Check a SNAP denial proof", href="/denial-proof",
         group="Review cases and quality",
         audience="Residents and professionals", access="No sign-in",
         access_type="public",
         description="Inspect the formal proof result and violated-rule citations."),
    dict(title="Run pre-issuance quality checks", href="/pre-issuance",
         group="Review cases and quality", audience="Program professionals", access="No sign-in",
         access_type="public",
         description="Check household calculations against an external wage match "
                      "and shelter fees. This public check never authorizes issuance."),
    dict(title="Compare Philadelphia property relief", href="/property-relief",
         group="Find benefits and tax help", audience="Philadelphia residents and professionals",
         access="No sign-in; Philadelphia facts required", access_type="public",
         description="Compare the existing Homestead and LOOP projections using property facts."),
    dict(title="Check policy dates and federal sources", href="/studio#policy-monitor",
         group="Maintain policy", audience="Policy users and editors",
         access="Stored-date checks are public; live source requests require Owner sign-in",
         access_type="mixed",
         description="Inspect expiring rule windows, source coverage and federal review signals."),
    dict(title="Compare imported policy source records", href="/studio/imported-sources",
         group="Maintain policy", audience="Policy owners",
         access="Owner in the configured policy-owner organization",
         access_type="protected",
         description="Compare pinned source quotations, conditions, units, dates and recorded "
         "reviews with repository updates without changing policy."),
    dict(title="Draft, check and publish policy revisions", href="/studio#studio-access-heading",
         group="Maintain policy", audience="Policy editors",
         access="Public checks; protected drafting and publication require Owner access",
         access_type="mixed",
         description="Review source-linked drafts, run consistency checks and publish as "
                     "the Owner in the configured owner organization."),
    dict(title="Scan and review staff documents", href="/staff/documents",
         group="Check documents and income", audience="Caseworkers and supervisors",
         access="Organization sign-in required", access_type="protected",
         description="Scan, confirm facts and run household rules in the session-only workspace."),
    dict(title="Review sampled cases and corrections", href="/staff/case-reviews",
         group="Review cases and quality", audience="Reviewers and supervisors",
         access="Organization sign-in and assigned role required", access_type="protected",
         description="Use independent review, corrective actions and supervisor session reports."),
    dict(title="Prepare USDA SNAP quality-control exports",
         href="/staff/qc-exports", group="Review cases and quality",
         audience="Caseworkers, reviewers, supervisors and owners",
         access="Organization sign-in and assigned staff role required",
         access_type="protected",
         description="Validate and download FNS-380/380-1 Active or FNS-245 Negative files. "
                     "Export inputs are transient; nothing is submitted to USDA."),
    dict(title="Submit partner certifications", href="/partners#submission-section",
         group="Partner certifications", audience="Approved community partners",
         access="Partner sign-in, approved organization and configured record storage required",
         access_type="protected",
         description="Submit activity facts you confirm are accurate, "
                     "track review and correct returned records."),
    dict(title="Verify partners and review certifications", href="/partners#organization-section",
         group="Partner certifications", audience="Agency supervisors",
         access="Supervisor sign-in and configured partner-record storage required",
         access_type="protected",
         description="Verify organizations, configure retention, review records and manage holds."),
    dict(title="Choose product-area branding", href="/admin/brand-options",
         group="Platform administration", audience="Platform Owner",
         access="Owner sign-in in the configured platform-owner organization",
         access_type="protected",
         description=(
             "Select saved identity options for the application without changing policy rules "
             "or staff access."
         )),
    dict(title="Use the API, MCP and operational interfaces", href="/developer",
         group="Developer access", audience="API and MCP users",
         access="Public and protected routes are documented separately",
         access_type="mixed",
         description="Find registered routes, MCP tools, setup requirements "
                     "and API-only operations."),
]

_GROUP_ORDER = [section["title"] for section in GOAL_SECTIONS] + [
    "Developer access", "Platform administration",
]
CAPABILITY_CARDS.sort(key=lambda card: _GROUP_ORDER.index(card["group"]))

TOOL_CARDS = CAPABILITY_CARDS


def cards_for_goal(title: str) -> list[dict[str, str]]:
    """Include shared tasks where useful without duplicating their implementation."""
    shared = {
        "Find benefits and tax help": {"/pay-conversion"},
        "Check documents and income": {"/screener"},
        "Review cases and quality": {"/staff/documents"},
        "Maintain policy": {"/rule-map"},
    }
    goal_cards = [card for card in CAPABILITY_CARDS if card["group"] == title]
    goal_hrefs = {card["href"] for card in goal_cards}
    shared_cards = [
        card for card in CAPABILITY_CARDS
        if card["href"] in shared.get(title, set()) and card["href"] not in goal_hrefs
    ]
    return goal_cards + shared_cards
