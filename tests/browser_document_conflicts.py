"""Exercise real OCR, comparison, correction, and clearing in the public scanner.

Run with: python tests/browser_document_conflicts.py APP_ORIGIN
No authentication overrides, request interception, stored files, or browser state.
"""

from __future__ import annotations

import io
import shutil
import sys

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright


def upload(page, amount):
    image = Image.new("RGB", (1600, 500), "white")
    ImageDraw.Draw(image).text(
        (40, 100), f"Gross Pay ${amount}.00 Weekly",
        font=ImageFont.load_default(size=80), fill="black",
    )
    data = io.BytesIO()
    image.save(data, format="PNG")
    page.locator("#public-document-file").set_input_files({
        "name": "pay-evidence.png", "mimeType": "image/png", "buffer": data.getvalue(),
    })
    page.locator("#public-scan-button").click()


def verify_conflicts(origin: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        try:
            for width in (390, 768, 1280):
                context = browser.new_context(viewport={"width": width, "height": 900})
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                page.goto(origin + "/document-scan")
                expect(page.locator("#document-program option[value='SNAP']")).to_have_count(
                    1, timeout=30000,
                )
                for selector, value in (
                    ("#public-evidence-scope-member", "member-1"),
                    ("#public-evidence-scope-reference", "job-1"),
                    ("#public-evidence-scope-start", "2026-11-01"),
                    ("#public-evidence-scope-end", "2026-11-30"),
                    ("#document-as-of-date", "2026-12-03"),
                ):
                    page.locator(selector).fill(value)
                page.locator("#document-program").select_option("SNAP")
                page.locator("#document-jurisdiction").select_option("nyc")
                page.locator("#document-purpose").select_option("gross_nonexempt_income")
                page.locator("#document-case-stage").select_option("initial_application")
                upload(page, 250)
                expect(page.locator("#confirmed-pay")).to_have_value("250.00", timeout=30000)
                page.locator("#convert-pay").click()
                expect(page.locator("#apply-pay")).to_be_enabled()
                page.locator("#pay-person").select_option("member-1")
                page.locator("#apply-pay").click()
                expect(page.locator("#member-1-wages")).to_have_value("1075.00")
                upload(page, 300)
                expect(page.locator("#public-scan-result")).to_contain_text(
                    "Conflicting evidence needs review", timeout=30000,
                )
                expect(page.locator("#public-scan-result article")).to_have_count(2)
                links = page.locator("#public-scan-result a[href^='#public-evidence-']")
                expect(links).to_have_count(4)
                links.first.focus()
                page.keyboard.press("Enter")
                assert page.url.split("#")[1].startswith("public-evidence-")
                expect(page.locator("#convert-pay")).to_be_disabled()
                expect(page.locator("#apply-pay")).to_be_disabled()
                expect(page.locator("#member-1-wages")).to_have_value("")
                second = page.locator("#public-scan-result article").nth(1)
                second.locator("[id^='public-recheck-gross-pay-']").fill("250.00")
                second.get_by_role("button", name="Recheck this document").click()
                expect(links).to_have_count(0, timeout=30000)
                expect(page.locator("#public-scan-result")).not_to_contain_text(
                    "Conflicting evidence needs review",
                )
                expect(page.locator("#convert-pay")).to_be_enabled()
                page.locator("#public-scan-result article").first.get_by_role(
                    "button", name="Review this document's pay",
                ).click()
                expect(page.locator("#confirmed-pay")).to_have_value("250")
                assert page.evaluate(
                    "(() => {const ids=[...document.querySelectorAll('[id]')].map(x=>x.id);"
                    "return ids.length === new Set(ids).size})()"
                ), "Duplicate element IDs"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                # An evidence-reference correction separates different jobs, rather
                # than forcing two accurate values to match.
                second = page.locator("#public-scan-result article").nth(1)
                second.locator("[id^='public-recheck-gross-pay-']").fill("300.00")
                second.locator("[id$='-reference']").fill("job-2")
                second.get_by_role("button", name="Recheck this document").click()
                expect(page.locator("#convert-pay")).to_be_enabled(timeout=30000)
                expect(links).to_have_count(0)
                page.locator("#public-scan-clear").click()
                expect(page.locator("#public-scan-result")).to_have_text("")
                expect(page.locator("#confirmed-pay")).to_have_value("")
                expect(page.locator("#apply-pay")).to_be_disabled()
                assert not errors, errors
                context.close()
                print(f"PASS: document conflict workflow at {width}px", flush=True)
        finally:
            browser.close()


if __name__ == "__main__":
    verify_conflicts(sys.argv[1].rstrip("/"))
