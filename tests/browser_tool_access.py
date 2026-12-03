"""Check public tool wiring against real HTTP endpoints and Chromium, with no auth bypass."""

from __future__ import annotations

import io
import shutil
import sys

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright


def open_analysis_tool(page, path: str, title: str) -> None:
    picker = page.locator("#analysis-overview")
    if not picker.evaluate("(element) => element.open"):
        picker.locator("summary").click()
    picker.locator(f'a[href="{path}"]').click()
    expect(page.locator("#analysis-title")).to_have_text(title)
    expect(page.locator("#analysis-overview")).not_to_have_attribute("open", "")


def verify_tool_access(origin: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        try:
            for width in (390,):
                context = browser.new_context(viewport={"width": width, "height": 900})
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                page.goto(origin + "/")
                expect(
                    page.locator(".home-goal-list a[href='/documents-and-income']")
                ).to_be_visible()
                expect(page.get_by_role(
                    "link", name="Platform brand administration", exact=True,
                )).to_be_visible()
                page.locator(".home-supporting-links a[href='/tasks']").click()
                expect(page.get_by_role("heading", name="All tools and workspaces")).to_be_visible()
                task_count = page.evaluate(
                    "() => fetch('/api/v1/tasks')" +
                    ".then(response => response.json()).then(tasks => tasks.length)"
                )
                expect(page.locator("#task-options .task-list > li")).to_have_count(task_count)
                expect(page.locator("#referral-jurisdiction")).to_have_value("pa")
                page.locator("#task-search").fill("no task should have this name")
                expect(page.locator("#task-options .task-list > li")).to_have_count(0)
                expect(page.locator("#task-no-results")).to_be_visible()
                page.locator("#clear-task-filters").click()
                page.locator("#task-access").select_option("public")
                expect(page.locator("#task-options a[href='/pay-conversion']")).to_be_visible()
                page.locator("#clear-task-filters").click()
                page.goto(origin + "/capabilities")
                expect(page.get_by_role(
                    "heading", name="Find the right tool for your task",
                )).to_be_visible()
                expect(page.locator("#referral-form")).to_have_count(0)
                capability_count = page.evaluate(
                    "() => fetch('/api/v1/capabilities')" +
                    ".then(response => response.json()).then(cards => cards.length)"
                )
                expect(
                    page.locator("#capability-directory .capability-list > li")
                ).to_have_count(capability_count)
                page.goto(origin + "/tasks")
                page.get_by_role("link", name="Convert pay to monthly income", exact=True).click()
                expect(page.locator("#analysis-title")).to_have_text(
                    "Convert pay to monthly income"
                )
                expect(page.locator("#member-1-wages")).to_be_attached()
                page.locator("#confirmed-pay").fill("250")
                page.locator("#confirmed-frequency").select_option("weekly")
                page.locator("#convert-pay").click()
                expect(page.locator("#pay-conversion-result")).to_contain_text("1,075")
                page.locator("#pay-person").select_option("member-1")
                page.locator("#apply-pay").click()
                expect(page.locator("#member-1-wages")).to_have_value("1075.00")
                page.locator("#confirmed-pay").fill("300")
                expect(page.locator("#apply-pay")).to_be_disabled()
                page.locator("#convert-pay").click()
                expect(page.locator("#pay-conversion-result")).to_contain_text("1,290")
                page.locator("#apply-pay").click()
                page.locator("#add-member").click()
                page.locator("#add-member").click()
                page.get_by_role("button", name="Remove Person 2", exact=True).click()
                page.locator("#add-member").click()
                assert page.evaluate(
                    "(() => {const ids=[...document.querySelectorAll('[id]')].map(x=>x.id);"
                    "return ids.length === new Set(ids).size})()"
                ), "Member changes introduced duplicate element IDs"
                expect(page.locator("#member-1-wages")).to_have_value("1290.00")
                open_analysis_tool(page, "/document-scan", "Scan and review documents")
                page.locator("#public-scan-clear").click()
                expect(page.locator("#document-program option[value='SNAP']")).to_have_count(
                    1, timeout=30000,
                )
                page.locator("#document-program").select_option("SNAP")
                page.locator("#document-jurisdiction").select_option("nyc")
                page.locator("#document-as-of-date").fill("2026-12-03")
                page.locator("#document-purpose").select_option("gross_nonexempt_income")
                page.locator("#document-case-stage").select_option("initial_application")
                page.locator("#public-evidence-scope-member").fill("member-1")
                page.locator("#public-evidence-scope-reference").fill("job-1")
                page.locator("#public-evidence-scope-start").fill("2026-11-01")
                page.locator("#public-evidence-scope-end").fill("2026-11-30")
                expect(page.locator("#confirmed-pay")).to_have_value("")
                expect(page.locator("#member-1-wages")).to_have_value("1290.00")
                image = Image.new("RGB", (1600, 500), "white")
                ImageDraw.Draw(image).text(
                    (40, 100), "Gross Pay $250.00 Weekly",
                    font=ImageFont.load_default(size=80), fill="black",
                )
                data = io.BytesIO()
                image.save(data, format="PNG")
                page.locator("#public-document-file").set_input_files({
                    "name": "pay-period.png", "mimeType": "image/png", "buffer": data.getvalue(),
                })
                page.locator("#public-scan-button").click()
                expect(page.locator("#public-scan-result")).to_contain_text(
                    "Extraction ready for your review", timeout=30000,
                )
                expect(page.locator("#public-scan-result")).to_contain_text(
                    "candidate found requires review"
                )
                expect(page.locator("#public-scan-result")).to_contain_text(
                    "Federal SNAP baseline only"
                )
                expect(page.locator("#public-scan-result")).to_contain_text(
                    "Text recognition ran on this service's server"
                )
                expect(page.locator("#confirmed-pay")).to_have_value("250.00")
                expect(page.locator("#confirmed-frequency")).to_have_value("weekly")
                expect(page.locator("#member-1-wages")).to_have_value("1290.00")
                expect(page.locator("#apply-pay")).to_be_disabled()
                page.locator("#public-scan-clear").click()
                expect(page.locator("#public-scan-result")).to_have_text("")
                open_analysis_tool(page, "/pre-issuance", "Run pre-issuance quality checks")
                page.locator("#jurisdiction").select_option("phl")
                page.locator("#as-of-date").fill("2026-12-01")
                page.locator("#rent").fill("900")
                page.locator("#utilities").select_option("true")
                page.locator("#tax-liability").fill("0")
                page.locator("#countable-resources").fill("0")
                for person in (3, 4):
                    page.get_by_role("button", name=f"Remove Person {person}", exact=True).click()
                for suffix, value in {
                    "age": "34", "unearned": "0", "investment": "0",
                    "profit": "0", "expenses": "0",
                }.items():
                    page.locator("#member-1-" + suffix).fill(value)
                for suffix in ("student", "elderly", "business", "rental"):
                    page.locator("#member-1-" + suffix).select_option("false")
                page.locator("#member-1-food").select_option("true")
                page.locator("#external-wages").fill("1290")
                page.locator("#run-quality").click()
                expect(page.locator("#analysis-result")).to_contain_text(
                    "Pre-issuance quality checks", timeout=30000,
                )
                expect(page.locator("#analysis-result .result-context")).to_contain_text(
                    "Dec 1, 2026"
                )
                page.locator("#rent").fill("901")
                expect(page.locator("#analysis-result")).to_contain_text(
                    "previous result was cleared"
                )
                open_analysis_tool(page, "/property-relief", "Compare Philadelphia property relief")
                page.locator("#homeowner").select_option("true")
                page.locator("#years-owned").fill("15")
                page.locator("#property-value").fill("400000")
                page.locator("#tax-current").select_option("true")
                page.locator("#prior-assessed-value").fill("200000")
                page.locator("#run-property-relief").click()
                expect(page.locator("#analysis-result")).to_contain_text(
                    "Philadelphia property-relief projection", timeout=30000,
                )
                open_analysis_tool(page, "/notices", "Prepare English or Spanish notice drafts")
                page.locator("#program").select_option("SNAP")
                page.locator("#notice-language").select_option("bilingual")
                page.locator("#run-notice").click()
                expect(page.locator("#analysis-result section[lang=en]")).to_be_visible(
                    timeout=30000,
                )
                expect(page.locator("#analysis-result section[lang=es]")).to_be_visible()
                open_analysis_tool(page, "/proration", "Prorate initial SNAP benefits")
                page.locator("#proration-method").select_option("standard_30_day")
                page.locator("#application-date").fill("2026-12-15")
                page.locator("#run-proration").click()
                expect(page.locator("#analysis-result")).to_contain_text(
                    "Initial-month SNAP calculation", timeout=30000,
                )
                open_analysis_tool(page, "/denial-proof", "Check a SNAP denial proof")
                page.locator("#run-denial").click()
                expect(page.locator("#analysis-result")).to_contain_text(
                    "SNAP denial proof", timeout=30000,
                )
                open_analysis_tool(page, "/cliffs", "Analyze an income change")
                page.locator("#cliff-member").select_option("member-1")
                page.locator("#max-wages").fill("500")
                page.locator("#wage-step").fill("250")
                page.locator("#run-cliffs").click()
                expect(page.locator("#analysis-result table")).to_be_visible(timeout=60000)
                page.goto(origin + "/rule-map")
                page.locator("#btn-compare").click()
                expect(page.locator("#figures-result .result-context")).to_contain_text(
                    "in effect from", timeout=60000,
                )
                expect(page.locator("#worked-result")).to_contain_text(
                    "How the amount is worked out", timeout=60000,
                )
                if page.locator("#worked-result details").count():
                    page.locator("#worked-result details").first.locator("summary").click()
                    expect(page.locator("#worked-result details").first).to_contain_text(
                        "Read the source"
                    )
                page.locator("#rm-rent").fill("901")
                expect(page.locator("#figures-result")).to_contain_text(
                    "previous results were cleared"
                )
                expect(page.locator("#worked-result")).to_be_empty()
                if width == 390:
                    page.locator("#menu-button").click()
                    expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "true")
                    workspace_summary = page.locator(
                        "#site-nav .workspace-nav summary"
                    )
                    expect(workspace_summary).to_be_visible()
                    workspace_summary.click()
                    page.get_by_role("navigation", name="Primary navigation").get_by_role(
                        "link", name="All tools and workspaces", exact=True,
                    ).focus()
                    page.keyboard.press("Escape")
                    expect(
                        page.locator("#site-nav .workspace-nav details")
                    ).not_to_have_attribute("open")
                    expect(workspace_summary).to_be_focused()
                    expect(page.locator("#menu-button")).to_have_attribute(
                        "aria-expanded", "true",
                    )
                    page.keyboard.press("Escape")
                    expect(page.locator("#menu-button")).to_be_focused()
                    expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "false")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.goto(origin + "/studio#policy-monitor")
                page.locator("#monitor-windows").click()
                expect(page.locator("#monitor-result")).to_contain_text(
                    "Stored policy-date results", timeout=30000,
                )
                page.locator("#monitor-coverage").click()
                expect(page.locator("#monitor-result")).to_contain_text(
                    "NOT_REQUESTED", timeout=30000,
                )
                expect(page.locator("#monitor-sources")).to_be_disabled()
                page.goto(origin + "/partners")
                expect(page.get_by_text("Continue with Google", exact=True)).to_be_visible(
                    timeout=30000,
                )
                expect(page.locator("#workspace")).to_be_hidden()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                context.close()
                print(f"PASS: public tool workflows and signed-out partner entry at {width}px")
            no_script_context = browser.new_context(
                viewport={"width": 390, "height": 900},
                java_script_enabled=False,
            )
            no_script_page = no_script_context.new_page()
            no_script_page.goto(origin + "/tasks")
            assert no_script_page.locator("#static-task-directory .task-card").count() >= 22
            expect(
                no_script_page.locator("#static-task-directory a[href='/document-scan']")
            ).to_be_visible()
            expect(no_script_page.locator("#site-nav a[aria-current='page']")).to_have_attribute(
                "href", "/tasks",
            )
            no_script_context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_tool_access.py https://your-app")
    verify_tool_access(sys.argv[1].rstrip("/"))
