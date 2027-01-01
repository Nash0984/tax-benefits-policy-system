"""Walk the four screening steps by keyboard alone, at a wide and a narrow width.

Run against a live app: python tests/browser_screening_steps.py APP_ORIGIN
Chromium comes from PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH, or from "chromium" on the PATH.
"""

from __future__ import annotations

import os
import shutil
import sys

from playwright.sync_api import Page, expect, sync_playwright


def chromium_path() -> str | None:
    return os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or shutil.which("chromium")


def tab_to(page: Page, selector: str) -> None:
    """Press Tab until the element has focus, and check that the focus shows."""
    for _ in range(80):
        page.keyboard.press("Tab")
        if page.evaluate("s => document.activeElement.matches(s)", selector):
            style = page.evaluate(
                "() => getComputedStyle(document.activeElement).outlineStyle"
                " + ' ' + getComputedStyle(document.activeElement).boxShadow"
            )
            assert not style.startswith("none none"), (selector, "focus is not visible")
            return
    raise AssertionError(f"{selector} cannot be reached with the Tab key")


def fill(page: Page, name: str, text: str) -> None:
    tab_to(page, f"[name='{name}']")
    page.keyboard.type(text)


def no_sideways_scroll(page: Page, width: int) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, page.url)


def submit(page: Page) -> None:
    """Press Enter and wait for the next page to load."""
    with page.expect_navigation():
        page.keyboard.press("Enter")


def walk(page: Page, origin: str, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(origin + "/screener/steps")
    no_sideways_scroll(page, width)
    tab_to(page, "button[value='next']")
    submit(page)
    fill(page, "p1_age", "34")
    no_sideways_scroll(page, width)
    submit(page)
    fill(page, "p1_pay", "2600")
    fill(page, "p1_other_income", "0")
    no_sideways_scroll(page, width)
    submit(page)
    fill(page, "rent", "1100")
    no_sideways_scroll(page, width)
    submit(page)
    expect(page.locator("h1")).to_have_text("Your estimate")
    no_sideways_scroll(page, width)
    tab_to(page, "summary")
    page.keyboard.press("Enter")
    expect(page.locator("details").first).to_have_attribute("open", "")
    no_sideways_scroll(page, width)


def verify(origin: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=chromium_path(), headless=True, args=["--no-sandbox"],
        )
        page = browser.new_page()
        try:
            for width in (1280, 320):
                walk(page, origin, width)
                print(f"PASS: screening by keyboard at {width}px", flush=True)
        finally:
            browser.close()


if __name__ == "__main__":
    verify(sys.argv[1].rstrip("/"))
