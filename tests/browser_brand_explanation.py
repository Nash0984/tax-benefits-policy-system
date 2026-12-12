"""Check the real configured brand disclosure: python tests/browser_brand_explanation.py ORIGIN."""

from __future__ import annotations

import json
import os
import shutil
import sys
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def verify_brand_explanation(origin: str) -> None:
    with urlopen(origin + "/api/v1/branding", timeout=30) as response:
        configuration = json.load(response)
    assignment = configuration["composition"]["public"]
    identity = configuration["directions"][assignment["direction"]]
    assert identity["acronym"] and identity["expanded_name"]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        try:
            for width in (390, 768, 1280):
                page = browser.new_page(viewport={"width": width, "height": 900})
                page.goto(origin)
                disclosure = page.locator(".site-header [data-brand-explainer]")
                summary = disclosure.locator("summary")
                panel = disclosure.locator(".brand-explanation")
                expect(page.locator(".brand-lockup")).to_contain_text(identity["service_name"])
                expect(panel).to_be_hidden()
                summary.hover()
                expect(panel).to_be_visible()
                expect(panel).to_contain_text(identity["expanded_name"])
                expect(panel).to_contain_text(identity["description"])
                panel.hover()
                expect(panel).to_be_visible()
                # The explanation can be selected and copied, not just shown as an image.
                selected = panel.evaluate("""element => {
                    const range = document.createRange();
                    range.selectNodeContents(element);
                    const selection = window.getSelection();
                    selection.removeAllRanges();
                    selection.addRange(range);
                    return selection.toString();
                }""")
                assert identity["expanded_name"] in selected
                summary.focus()
                summary.press("Escape")
                expect(panel).to_be_hidden()
                expect(summary).to_be_focused()
                page.mouse.move(0, 899)
                page.locator(".site-name").focus()
                page.keyboard.press("Tab")
                expect(summary).to_be_focused()
                expect(panel).to_be_visible()
                summary.press("Escape")
                summary.press("Space")
                expect(panel).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                bounds = panel.bounding_box()
                assert bounds and bounds["x"] >= 0
                assert bounds["x"] + bounds["width"] <= width
                page.close()
                print(f"PASS brand explanation hover, selection and keyboard at {width}px")

            context = browser.new_context(
                viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
            )
            page = context.new_page()
            page.goto(origin)
            summary = page.locator(".site-header [data-brand-explainer] summary")
            panel = page.locator(".site-header .brand-explanation")
            summary.tap()
            expect(panel).to_be_visible()
            summary.tap()
            expect(panel).to_be_hidden()
            context.close()
            print("PASS tap to open and close at phone width")
        finally:
            browser.close()


if __name__ == "__main__":
    verify_brand_explanation(sys.argv[1].rstrip("/"))
