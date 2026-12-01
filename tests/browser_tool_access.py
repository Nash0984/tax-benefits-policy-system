"""Check public tool wiring against real HTTP endpoints and Chromium, with no auth bypass."""

from __future__ import annotations

import io
import shutil
import sys

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright


def verify_tool_access(origin: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        try:
            for width in (390, 1280):
                context = browser.new_context(viewport={"width": width, "height": 900})
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin + "/")
                page.get_by_role("link", name="Browse all tools and workspaces").click()
                expect(page.get_by_role("heading", name="All tools and workspaces")).to_be_visible()
                expect(page.locator("#task-options .task-list > li")).to_have_count(20)
                page.get_by_role("link", name="Convert pay to monthly income", exact=True).click()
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
                page.locator("#public-scan-clear").click()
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
                expect(page.locator("#confirmed-pay")).to_have_value("250.00")
                expect(page.locator("#confirmed-frequency")).to_have_value("weekly")
                expect(page.locator("#member-1-wages")).to_have_value("1290.00")
                expect(page.locator("#apply-pay")).to_be_disabled()
                page.locator("#public-scan-clear").click()
                expect(page.locator("#public-scan-result")).to_have_text("")
                if width == 390:
                    page.locator("#menu-button").click()
                    expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "true")
                    page.get_by_role("navigation", name="Primary navigation").get_by_role(
                        "link", name="All tools", exact=True,
                    ).focus()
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
                    "OFFLINE_SKIPPED", timeout=30000,
                )
                expect(page.locator("#monitor-sources")).to_be_disabled()
                page.goto(origin + "/partners")
                expect(page.get_by_text("Continue with Google", exact=True)).to_be_visible(timeout=30000)
                expect(page.locator("#workspace")).to_be_hidden()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                context.close()
                print(f"PASS: directory, pay, scan, policy checks and signed-out partner entry at {width}px")
        finally:
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_tool_access.py https://your-app")
    verify_tool_access(sys.argv[1].rstrip("/"))
