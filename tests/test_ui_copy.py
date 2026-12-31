"""Check interface wording and shared error rendering without real user data.

Ported from GitHub main. Main's pages were static files in ui/; here they are Jinja templates
in templates/ and the scripts are in static/. The 4.4.0 pages that answer the same paths (home,
screener, manual, chat, rule map) keep their own pages, so the checks for main's versions of
those pages read the 4.4.0 home page and the shared place-and-date form in base.html instead.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.site_pages import STATIC_DIR, TEMPLATES_DIR

UI = TEMPLATES_DIR


@pytest.fixture(scope="module")
def http() -> TestClient:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def test_result_labels_and_validation_errors_explain_the_actual_state():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the shared browser JavaScript.")
    script = r"""
const assert = require("node:assert/strict");
global.window = {};
require(process.argv[1]);
const ui = window.PolicyUI;
assert.equal(ui.statusLabel("ELIGIBLE"), "May qualify");
assert.equal(ui.statusLabel("INELIGIBLE"), "Does not appear to qualify");
assert.equal(ui.statusLabel("NO_VERIFIED_AUTHORITY"), "Applicable rule could not be verified");
assert.equal(ui.statusLabel("CONSENT_REQUIRED"), "Tax-information consent needed");
assert.equal(ui.documentTypeLabel("utility_bill"), "utility bill");
assert.equal(ui.documentTypeLabel("unknown"), "Not identified");
assert.equal(ui.documentMethodLabel("local_ocr"), "Text recognition (OCR) on this server");
assert.equal(ui.documentMethodLabel("pdf_text"), "PDF text extraction");
assert.equal(ui.documentMethodLabel("unsupported_method"), "Method not identified");
const message = ui.errorFromResponse(422, {detail: [
  {loc: ["body", "members", 0, "monthly_wages_cents"], type: "missing",
   msg: "Field required", input: "PRIVATE_INPUT_MUST_NOT_APPEAR"},
  {loc: ["body", "case", "as_of_date"], msg: "Enter a valid date"},
  {loc: ["body", "members", 1, "age"], msg: "Input should be greater than or equal to 0"}
]});
assert.match(message, /Person 1 \u2014 Monthly wages: This information is required/);
assert.match(message, /Rules in effect on: Enter a valid date/);
assert.match(message, /Person 2 \u2014 Age in years/);
assert.match(message, /Correct these entries and try again/);
assert.ok(!message.includes("PRIVATE_INPUT_MUST_NOT_APPEAR"));
assert.ok(!message.includes(" > "));
assert.ok(!message.includes("[object Object]"));
assert.equal(ui.errorFromResponse(400, {detail: "Choose an active agency link."}),
             "Choose an active agency link.");
assert.match(ui.errorFromResponse(401, {}), /Sign in again/);
assert.match(ui.errorFromResponse(403, {}), /assigned organization/);
assert.match(ui.errorFromResponse(409, {}), /previous request succeeded/);
assert.match(ui.errorFromResponse(429, {}), /Wait a moment/);
assert.match(ui.errorFromResponse(503, {}), /Try again/);
assert.match(ui.errorFromResponse(422, {detail: []}), /required information/);
assert.match(ui.errorFromResponse(422, {detail: [null]}), /Check this entry/);
assert.doesNotThrow(() => ui.errorFromResponse(422, {detail: [
  {loc: ["body", "__proto__"], msg: "Check this entry"}
]}));
const target = {removeAttribute() {}, innerHTML: ""};
ui.showError(target, "Check your entries", new Error(ui.errorFromResponse(422, {detail: [
  {loc: ["body", "<img src=x onerror=alert(1)>"], msg: "<script>alert(1)</script>"}
]})));
assert.ok(!target.innerHTML.includes("<script>"));
assert.ok(!target.innerHTML.includes("<img"));
assert.ok(target.innerHTML.includes("&lt;script&gt;"));
"""
    subprocess.run(
        [node, "-e", script, str(STATIC_DIR / "common.js")],
        check=True,
        capture_output=True,
        text=True,
    )


def test_navigation_keeps_current_context_and_respects_explicit_link_context():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the shared browser JavaScript.")
    script = r"""
const assert = require("node:assert/strict");
const listeners = {};
global.window = {
  location: {
    href: "https://app.example/staff",
    origin: "https://app.example",
    search: "?jurisdiction=ca&as_of=2026-06-15&audience=caseworker"
  }
};
global.document = {
  documentElement: {dataset: {}},
  getElementById() { return null; },
  addEventListener(name, handler) { listeners[name] = handler; }
};
global.localStorage = {
  getItem() {
    return JSON.stringify({
      jurisdiction: "pa", as_of_date: "2026-12-29", audience: "public"
    });
  },
  setItem() {}
};
require(process.argv[1]);
function link(href) {
  return {href, hasAttribute() { return false; }};
}
function click(target) {
  listeners.click({target: {closest() { return target; }}});
}
const task = link("https://app.example/tasks?program=SNAP#referral-finder");
click(task);
const taskUrl = new URL(task.href, window.location.href);
assert.equal(taskUrl.searchParams.get("program"), "SNAP");
assert.equal(taskUrl.searchParams.get("jurisdiction"), "ca");
assert.equal(taskUrl.searchParams.get("as_of"), "2026-06-15");
assert.equal(taskUrl.searchParams.get("audience"), "caseworker");
assert.equal(taskUrl.hash, "#referral-finder");
const intentional = link(
  "https://app.example/navigator?jurisdiction=ny&as_of=2025-01-01&audience=public"
);
click(intentional);
assert.equal(intentional.href,
  "https://app.example/navigator?jurisdiction=ny&as_of=2025-01-01&audience=public");
"""
    subprocess.run(
        [node, "-e", script, str(STATIC_DIR / "common.js")],
        check=True,
        capture_output=True,
        text=True,
    )


def test_privacy_and_source_copy_distinguishes_actions_and_processing_location():
    home = (UI / "overview.html").read_text()
    assert "a calculation does not fetch government sites live" in home
    assert "Policy editors can run applicable source-evidence checks" in home
    assert "not proof that a rule is legally correct" in home
    partner = (STATIC_DIR / "partners.js").read_text()
    assert "saved organization records were not deleted" in partner
    assert "Organization data was cleared." not in partner
    assert "Workspace data was cleared," not in partner
    assert "on this service's server" in (STATIC_DIR / "public-documents.js").read_text()
    staff = (UI / "staff_task_workspace.html").read_text()
    assert "Signing out clears this page, not the shared organization workspace." in staff
    assert "for this calculation only" in staff
    assert "not on your device or an external AI provider" in staff


def test_rule_settings_heading_explains_the_user_choice_not_the_shared_implementation():
    base = (UI / "base.html").read_text()
    assert re.search(r'<h2 id="settings-heading"[^>]*>Choose where and when</h2>', base)
    for filename in ("screener.html", "navigator.html", "chat.html", "overview.html",
                     "rule_map.html"):
        assert (UI / filename).read_text().startswith('{% extends "base.html" %}'), filename
    pages = "\n".join(page.read_text() for page in UI.glob("*.html"))
    assert "Shared rule context" not in pages
    assert "shared rule context" not in pages


def test_task_pages_explain_their_purpose_before_requesting_rule_settings(http):
    for path in ("/screener", "/navigator", "/chat", "/rule-map", "/"):
        page = http.get(path).text
        assert page.index('<main id="main-content"') < page.index("<h1>"), path
        assert page.index("<h1>") < page.index('id="settings-heading"'), path
    home = http.get("/").text
    assert "One shared rules catalog. 4 workspaces by audience." in home
    assert "programs are recorded" not in home
    assert 'href="/capabilities#service-coverage"' in home
    assert 'href="/developer"' in home
    assert 'href="/admin/brand-options"' not in home
    assert "a confirmed pay amount" not in home


def test_scan_privacy_instructions_stay_visible_outside_optional_explanation():
    class VisibleInstructions(HTMLParser):
        def __init__(self):
            super().__init__()
            self.div_depth = 0
            self.explanation_depth = 0
            self.visible_text = []

        def handle_starttag(self, tag, attrs):
            if tag != "div":
                return
            self.div_depth += 1
            classes = dict(attrs).get("class") or ""
            if "usa-accordion__content" in classes and not self.explanation_depth:
                self.explanation_depth = self.div_depth

        def handle_endtag(self, tag):
            if tag != "div":
                return
            if self.explanation_depth == self.div_depth:
                self.explanation_depth = 0
            self.div_depth -= 1

        def handle_data(self, data):
            if not self.explanation_depth:
                self.visible_text.append(data)

    page = (UI / "analysis.html").read_text()
    scanner = page.split('<section id="public-documents"', 1)[1].split("<form", 1)[0]
    instructions = VisibleInstructions()
    instructions.feed(scanner)
    visible = " ".join(" ".join(instructions.visible_text).split())
    for warning in (
        "authorized to process",
        "Redaction may miss personal details",
        "not an external AI provider",
        "does not save the file or result to the database",
        "until cleared or closed",
        "cannot determine agency acceptance or eligibility",
    ):
        assert warning in visible.replace("&mdash;", " "), warning
    assert len(visible.split()) < 100
    assert ">How to use scan results</button>" in scanner


def test_upload_disclosures_distinguish_public_checks_from_saved_upload_records(http):
    footer = (UI / "layout.html").read_text()
    assert "For public calculators, enter only the facts they need" in footer
    assert "Before uploading a file, read that page&rsquo;s data-handling notice" in footer

    documents = http.get("/documents").text
    for statement in (
        "Uploads require sign-in; samples and manual checks are public.",
        "Original file:</strong> Processed for this request and not retained as a stored file.",
        "Extracted document information and its review record are saved in the service database",
        "This page does not show a retention period or provide a delete control",
    ):
        assert statement in documents

    scan = (UI / "analysis.html").read_text()
    assert "Document scanning requires" in scan
    assert "Pay conversion remains public and does not require an upload." in scan


def test_page_templates_stay_plain_ascii_with_html_entities():
    for path in UI.glob("*.html"):
        assert path.read_bytes().isascii(), path.name


def test_choosing_an_option_never_reloads_the_page_before_the_person_submits():
    """WCAG 2.2 success criterion 3.2.2 (On Input): a change of setting starts no navigation.

    Keyboard and screen reader users step through a menu's options one at a time, and a date
    field reports a change before the year is fully typed. Each form has its own button.
    """
    for path in UI.rglob("*.html"):
        assert "this.form.submit()" not in path.read_text(encoding="utf-8"), path.name
