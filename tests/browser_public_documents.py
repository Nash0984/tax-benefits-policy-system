"""Exercise the public document-recognition and recertification recheck flow."""
from __future__ import annotations

import io
import re
import shutil
import sys

from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright


def verify_public_documents(origin: str) -> None:
    image = Image.new("RGB", (1200, 400), "white")
    ImageDraw.Draw(image).text((30, 80), "Income statement", fill="black")
    output = io.BytesIO()
    image.save(output, format="PNG")
    file_bytes = output.getvalue()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"),
            headless=True,
            args=["--no-sandbox"],
        )
        try:
            for width in (390, 768, 1280):
                context = browser.new_context(viewport={"width": width, "height": 900})
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                page.goto(origin + "/document-scan")
                # This helper is UI-only: exercise its absent-context guard without
                # forging a session or claiming authenticated staff flow coverage.
                staff_html = page.request.get(origin + "/staff").text()
                helper = re.search(
                    r"(function appendSnapRecertificationFacts\([\s\S]*?)"
                    r"\n      function householdLabel",
                    staff_html,
                )
                assert helper is not None
                assert page.evaluate(
                    """source => {
                      const build = Function('return (' + source.trim() + ')')();
                      const form = document.createElement('form');
                      return build(form, null, 'contextless', {}) === null &&
                        build(form, undefined, 'contextless', {}) === null &&
                        form.children.length === 0;
                    }""",
                    helper.group(1),
                ), "Contextless staff document must skip recertification fields, not throw"

                program = page.locator("#document-program")
                expect(program.locator("option[value='SNAP']")).to_have_count(1)
                program.select_option("SNAP")
                jurisdiction = page.locator("#document-jurisdiction")
                expect(jurisdiction.locator("option[value='pa']")).to_have_count(1)
                jurisdiction.select_option("pa")
                page.locator("#document-as-of-date").fill("2026-12-03")
                page.locator("#document-purpose").select_option("gross_nonexempt_income")
                page.locator("#document-case-stage").select_option("recertification")
                page.locator("#public-evidence-scope-member").fill("member-1")
                page.locator("#public-evidence-scope-reference").fill("job-1")
                page.locator("#public-evidence-scope-start").fill("2026-11-01")
                page.locator("#public-evidence-scope-end").fill("2026-11-30")
                page.locator("#public-document-file").set_input_files({
                    "name": "income-statement.png",
                    "mimeType": "image/png",
                    "buffer": file_bytes,
                })

                with page.expect_response(
                    lambda response: "/api/v1/documents/analyze?" in response.url
                ) as scan_response:
                    page.locator("#public-scan-button").click()
                assert scan_response.value.status == 200, scan_response.value.text()

                source_changed = page.get_by_label("Did the income source change?")
                prior_income = page.get_by_label("Prior income amount, dollars")
                current_income = page.get_by_label("Current income amount, dollars")
                expect(source_changed).to_be_visible()
                expect(page.get_by_label("Is the information incomplete?")).to_be_visible()
                source_changed.focus()
                page.keyboard.press("Tab")
                expect(prior_income).to_be_focused()

                source_changed.select_option("false")
                prior_income.fill("1000.00")
                current_income.fill("1050.01")
                for label in (
                    "Is the information incomplete?",
                    "Is the information inaccurate?",
                    "Is the information inconsistent?",
                    "Is the information outdated?",
                ):
                    page.get_by_label(label).select_option("false")

                with page.expect_response(
                    lambda response: response.url.endswith(
                        "/api/v1/document-verification/assess"
                    )
                    and response.request.method == "POST"
                ) as recheck_response:
                    page.get_by_role("button", name="Recheck this document").click()
                assert recheck_response.value.status == 200, recheck_response.value.text()
                request_body = recheck_response.value.request.post_data_json
                assert request_body["case_facts"]["prior_income_cents"] == 100_000
                assert request_body["case_facts"]["current_income_cents"] == 105_001
                result = recheck_response.value.json()
                assert result["case_fact_assessments"][0]["status"] == "VERIFICATION_TRIGGERED"
                assert "case_facts" not in result
                expect(page.get_by_text("verification triggered", exact=False)).to_be_visible()
                expect(current_income).to_have_value("1050.01")
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth"
                ), f"Public document screen overflows at {width}px"
                assert not errors, errors
                print(
                    f"PASS: public recertification facts, keyboard order, and layout at {width}px",
                    flush=True,
                )
                context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_public_documents.py APP_ORIGIN")
    verify_public_documents(sys.argv[1].rstrip("/"))
