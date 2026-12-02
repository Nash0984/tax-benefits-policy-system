"""Verify rendered route layouts, keyboard access, forced colors and brand tokens."""

from __future__ import annotations

import shutil
import sys

from playwright.sync_api import expect, sync_playwright

from policy_system.branding import PALETTES

ROUTES = (
    "/", "/tasks", "/capabilities", "/screener", "/chat", "/navigator", "/rule-map",
    "/analysis", "/glossary", "/staff", "/studio", "/partners", "/developer",
    "/document-scan", "/pay-conversion", "/cliffs", "/notices", "/proration",
    "/denial-proof", "/pre-issuance", "/property-relief", "/admin/brand-options",
)


def verify_layouts(origin: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        context = browser.new_context()
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            for width in (320, 390, 768, 1280):
                page.set_viewport_size({"width": width, "height": 900})
                for route in ROUTES:
                    page.goto(origin + route)
                    expect(page.locator("h1")).to_be_visible()
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= innerWidth"
                    ), (width, route)
                    assert page.locator("#site-nav a[aria-current='page']").count() == 1
                    assert page.locator("h1").evaluate(
                        "e => parseFloat(getComputedStyle(e).fontSize) <= 34"
                    ), (width, route)
                print(f"PASS: all {len(ROUTES)} route layouts and active navigation at {width}px",
                      flush=True)

            page.goto(origin + "/admin/brand-options")
            expect(page.get_by_text("Continue with Google", exact=True)).to_be_visible(
                timeout=30000,
            )
            expect(page.locator("#brand-editor")).to_be_hidden()
            page.keyboard.press("Tab")
            expect(page.locator(".skip-link")).to_be_focused()
            assert page.locator(".skip-link").evaluate(
                "e => getComputedStyle(e).outlineWidth === '3px'"
            )
            page.keyboard.press("Enter")
            expect(page.locator("#main-content")).to_be_focused()
            page.set_viewport_size({"width": 390, "height": 900})
            page.locator("#menu-button").click()
            expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "true")
            page.locator("#site-nav a[href='/tasks']").focus()
            page.keyboard.press("Escape")
            expect(page.locator("#menu-button")).to_be_focused()
            expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "false")
            page.emulate_media(reduced_motion="reduce", forced_colors="active")
            page.locator("#menu-button").focus()
            assert page.locator("#menu-button").evaluate(
                """e => getComputedStyle(e).outlineStyle !== 'none' &&
                  getComputedStyle(e).transitionProperty === 'none' &&
                  matchMedia('(prefers-reduced-motion: reduce)').matches"""
            )
            page.emulate_media(forced_colors="none")
            for key, (_, action, _hover, ink, _muted, bg, _surface) in PALETTES.items():
                # A style-only check, not a simulated sign-in or persistence check.
                page.locator("html").evaluate(
                    "(element, key) => element.dataset.brandPalette = key", key,
                )
                assert page.evaluate(
                    """([action, ink, bg]) => {
                      const style = getComputedStyle(document.documentElement);
                      return style.getPropertyValue('--primary').trim() === action &&
                        style.getPropertyValue('--ink').trim() === ink &&
                        style.getPropertyValue('--bg').trim() === bg;
                    }""", [action, ink, bg],
                ), key
            assert not errors, errors
            print(
                "PASS: signed-out editor, keyboard skip/menu, forced colors, reduced motion, "
                "and all 21 palettes", flush=True,
            )
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_brand_layouts.py APP_ORIGIN")
    verify_layouts(sys.argv[1].rstrip("/"))
