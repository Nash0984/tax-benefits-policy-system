"""Run against a running app: python tests/browser_public_access.py https://your-app.

Uses real Chromium and the app's real endpoints; never injects authentication.
Install the project's dev extras and Chromium before running.
"""
from __future__ import annotations

import json
import re
import shutil
import sys

from playwright.sync_api import expect, sync_playwright


def _color_rgb(value: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"#([0-9a-fA-F]{6})", value.strip())
    if not match:
        raise AssertionError(f"Expected a six-digit CSS color, received {value!r}")
    return tuple(int(match.group(1)[index:index + 2], 16) for index in (0, 2, 4))


def _relative_luminance(color: tuple[int, int, int]) -> float:
    channels = [component / 255 for component in color]
    linear = [
        component / 12.92 if component <= 0.04045 else ((component + 0.055) / 1.055) ** 2.4
        for component in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(foreground: str, background: str) -> float:
    light, dark = sorted(
        (_relative_luminance(_color_rgb(foreground)), _relative_luminance(_color_rgb(background))),
        reverse=True,
    )
    return (light + 0.05) / (dark + 0.05)


def verify_public_access(origin: str) -> None:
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
                page.goto(origin + "/")
                page.locator(".home-rule-settings > summary").click()
                expect(page.locator("#ctx-audience")).to_have_value("public")
                if width == 390:
                    default_date = page.locator("#ctx-as-of").input_value()
                    browser_today = page.evaluate(
                        """() => {
                          const now = new Date();
                          return new Date(now.getTime() - now.getTimezoneOffset() * 60000)
                            .toISOString().slice(0, 10);
                        }"""
                    )
                    assert default_date == browser_today, (default_date, browser_today)
                    page.locator("#ctx-as-of").fill("2026-11-30")
                    expect(page.locator("#quote-status")).to_contain_text(
                        "Nov 30, 2026", timeout=60000,
                    )
                    page.locator("#ctx-as-of").fill("2026-11-29")
                    expect(page.locator("#quote-status")).to_contain_text(
                        "Nov 29, 2026", timeout=60000,
                    )
                page.locator("#ctx-audience").select_option("policy_editor")
                page.goto(origin + "/staff")
                expect(page.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
                expect(page.get_by_text("Continue with Google", exact=True)).to_be_visible()
                expect(page.locator("#workspace")).to_be_hidden()
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth"
                ), f"Staff page overflows at {width}px"
                page.goto(origin + "/studio")
                expect(page.get_by_text("Continue with Google", exact=True)).to_be_visible()
                expect(page.locator("#btn-publish")).to_be_disabled()
                if width == 390:
                    page.locator("#monitor-windows").click()
                    expect(page.locator("#monitor-result")).to_contain_text(
                        "Stored policy-date results", timeout=30000,
                    )
                    page.locator("#monitor-days").fill("90")
                    expect(page.locator("#monitor-result")).to_contain_text(
                        "previous result was cleared"
                    )
                    page.locator("#st-url").fill("http://invalid.example.test")
                    page.locator("#btn-check").click()
                    expect(page.locator("#error-summary")).to_contain_text(
                        "Use an HTTPS source link"
                    )
                    page.locator("#st-url").fill("https://example.test/rule")
                    page.locator("#st-candidates").fill("[]")
                    page.locator("#btn-check").click()
                    expect(page.locator("#st-output")).to_contain_text(
                        "The draft passed its checks.", timeout=30000,
                    )
                    candidate = {
                        "jurisdiction_code": page.locator("#st-jur").input_value(),
                        "param_key": "snap_gross_limit_bps",
                        "dimension": "default",
                        "value_int": 9000,
                        "unit": "bps",
                        "effective_from": page.locator("#st-eff-from").input_value(),
                        "effective_to": page.evaluate(
                            "PolicyUI.shiftIsoDate(document.getElementById('st-eff-last').value, 1)"
                        ),
                        "citation": page.locator("#st-cite").input_value(),
                        "source_quote": page.locator("#st-verbatim").input_value(),
                        "source_url": page.locator("#st-url").input_value(),
                    }
                    page.locator("#st-candidates").fill(json.dumps([candidate]))
                    page.locator("#btn-check").click()
                    expect(page.locator("#st-output")).to_contain_text(
                        "The draft did not pass.", timeout=30000,
                    )
                expect(page.locator("#btn-publish")).to_be_disabled()
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth"
                ), f"Policy editor overflows at {width}px"
                if width == 390:
                    page.goto(origin + "/navigator")
                    expect(
                        page.locator("#chapter-list button[data-id]").first
                    ).to_be_visible(timeout=30000)
                    page.locator("#chapter-list button[data-id]").first.click()
                    expect(page.locator("#chapter-detail #rule-heading")).to_be_visible()
                    expect(page.locator("#chapter-detail")).to_contain_text(
                        "Checked for Nov 29, 2026"
                    )
                    page.locator("#ctx-as-of").fill("2026-11-28")
                    expect(page.locator("#chapter-detail")).to_contain_text(
                        "Checked for Nov 28, 2026", timeout=30000
                    )
                    page.locator("#ctx-audience").select_option("navigator")
                    service = page.locator("#ctx-navigator-service")
                    expect(service).to_be_visible()
                    for value, heading in (
                        ("snap_outreach", "SNAP outreach"),
                        ("aca_navigation", "ACA navigation"),
                        ("benefits_access", "Benefits access"),
                        ("vita", "VITA assistance"),
                    ):
                        service.select_option(value)
                        guidance = page.get_by_role("region", name="Navigator assistance steps")
                        expect(guidance).to_be_visible()
                        expect(guidance.get_by_role("heading")).to_have_text(
                            heading + ": assistance steps"
                        )
                        expect(guidance.get_by_role("listitem")).to_have_count(3)
                        expect(guidance.get_by_role("link")).to_have_attribute(
                            "href", re.compile(r"^https://")
                        )
                    page.locator("#ctx-audience").select_option("public")
                    expect(service).to_be_hidden()
                    expect(
                        page.get_by_role("region", name="Navigator assistance steps")
                    ).to_be_hidden()
                    page.goto(origin + "/glossary")
                    expect(
                        page.get_by_role("heading", name="Plain-language program glossary")
                    ).to_be_visible()
                    expect(page.locator("#glossary-status")).to_contain_text(
                        "Showing 20 of", timeout=30000
                    )
                    page.locator("#glossary-jurisdiction").select_option("pr")
                    page.locator("#glossary-query").fill("PAN")
                    page.get_by_role("button", name="Search glossary").click()
                    expect(page.get_by_role(
                        "heading", name="Programa de Asistencia Nutricional (PAN)"
                    )).to_be_visible(timeout=30000)
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth"
                    ), f"Glossary overflows at {width}px"
                    page.goto(origin + "/screener")
                    expect(page.locator("#step-label")).to_contain_text("Step 1 of 5")
                    page.locator("#btn-step-next").click()
                    expect(page.locator("#step-label")).to_contain_text("Step 2 of 5")
                    page.locator("#sc-wages").fill("-1")
                    page.locator("#btn-step-next").click()
                    expect(page.locator("#sc-wages")).to_have_attribute("aria-invalid", "true")
                    expect(page.locator("#sc-rent")).to_be_hidden()
                    page.locator("#sc-wages").fill("3000")
                    page.locator("#btn-step-next").click()
                    page.locator("#btn-step-next").click()
                    page.locator("#btn-step-next").click()
                    expect(
                        page.get_by_role("heading", name="Review before checking programs")
                    ).to_be_visible()
                    expect(page.locator("#screener-review")).to_contain_text("3,000")
                    expect(page.locator("#assumptions-heading")).to_be_visible()
                    expect(page.locator(".assumption-panel")).to_contain_text(
                        "The household buys and prepares food together"
                    )
                    page.get_by_role("button", name="Edit income").click()
                    expect(page.locator("#sc-wages")).to_have_value("3000")
                    page.locator("#sc-wages").fill("3300")
                    for _ in range(3):
                        page.locator("#btn-step-next").click()
                    expect(page.locator("#screener-review")).to_contain_text("3,300")
                    with page.expect_response(
                        lambda response: "/api/v1/evaluate" in response.url
                        and response.request.method == "POST"
                    ) as calculation:
                        page.locator("#btn-run-screener").click()
                    assert calculation.value.url.endswith("/api/v1/evaluate/ephemeral")
                    assert calculation.value.status == 200
                    assert calculation.value.json()["audit_event_id"] is None
                    expect(page.locator("#results")).to_contain_text(
                        "Summary by program", timeout=60000,
                    )
                    expect(page.locator("#results")).to_contain_text("Rules in effect on")
                    source_panels = page.locator("#results details.sources")
                    if source_panels.count():
                        source_panels.first.click()
                        expect(source_panels.first).to_contain_text("Source")
                    else:
                        expect(page.locator("#results")).to_contain_text("No source is on file")
                    page.get_by_role("button", name="Change answers").click()
                    expect(page.locator("#sc-wages")).to_have_value("3300")
                    page.goto(origin + "/chat")
                    page.locator("#chat-provider").select_option("none")
                    page.locator("#chat-input").fill(
                        "What is the Pennsylvania SNAP gross income limit?"
                    )
                    page.locator("#btn-ask").click()
                    expect(page.locator("#answer #answer-heading")).to_be_visible(
                        timeout=60000,
                    )
                    expect(page.locator("#answer")).to_contain_text("Provider: Stored rules only")
                    expect(page.locator("#answer")).to_contain_text("Rules in effect on")
                    expect(
                        page.locator("#answer details").filter(
                            has_text="How the answer was checked"
                        )
                    ).to_be_visible()
                    page.locator("#chat-input").fill("What changed?")
                    expect(page.locator("#answer")).to_contain_text("Previous answer cleared")
                assert not errors, errors
                context.close()
                if width == 390:
                    print(
                        "PASS: public context, policy editing gates, Navigator, glossary, "
                        "screener and chat at 390px"
                    )
                else:
                    print(f"PASS: signed-out access and public layout at {width}px")
            responsive_context = browser.new_context(
                viewport={"width": 390, "height": 900},
                device_scale_factor=1,
            )
            responsive_page = responsive_context.new_page()
            responsive_errors: list[str] = []
            responsive_page.on("pageerror", lambda error: responsive_errors.append(str(error)))
            compact_routes = (
                "/", "/tasks", "/capabilities", "/screener", "/chat", "/navigator", "/rule-map",
                "/analysis", "/glossary", "/staff", "/studio", "/partners", "/developer",
                "/document-scan", "/pay-conversion", "/cliffs", "/notices",
                "/proration", "/denial-proof", "/pre-issuance", "/property-relief",
                "/admin/brand-options",
            )
            for width in (390, 640, 768, 1280):
                responsive_page.set_viewport_size({"width": width, "height": 900})
                for route in compact_routes:
                    responsive_page.goto(
                        origin + route,
                        wait_until="domcontentloaded",
                        timeout=15000,
                    )
                    responsive_page.locator("#main-content").wait_for(
                        state="attached",
                        timeout=10000,
                    )
                    assert responsive_page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth"
                    ), f"{route} overflows at {width} CSS pixels"
                    active_nav_items = responsive_page.locator(
                        "#site-nav a[aria-current='page']"
                    ).count()
                    assert active_nav_items == 1, (
                        f"{route} has {active_nav_items} active primary-navigation items "
                        f"at {width} CSS pixels"
                    )
            responsive_page.set_viewport_size({"width": 1280, "height": 900})
            responsive_page.goto(origin + "/")
            assert responsive_page.locator(
                "#site-nav .workspace-links a"
            ).count() >= 15
            desktop_nav_rows = responsive_page.locator(
                "#site-nav .primary-links > li"
            ).evaluate_all(
                "items => items.map(item => Math.round(item.getBoundingClientRect().top))"
            )
            assert len(set(desktop_nav_rows)) == 1, (
                "desktop primary navigation wraps into multiple rows",
                desktop_nav_rows,
            )
            workspace_summary = responsive_page.locator(
                "#site-nav .workspace-nav summary"
            )
            workspace_summary.focus()
            responsive_page.keyboard.press("Enter")
            assert responsive_page.locator(
                "#site-nav .workspace-nav details"
            ).get_attribute("open") is not None
            responsive_page.keyboard.press("Escape")
            assert responsive_page.locator(
                "#site-nav .workspace-nav details"
            ).get_attribute("open") is None
            expect(workspace_summary).to_be_focused()

            responsive_page.set_viewport_size({"width": 390, "height": 900})
            responsive_page.goto(origin + "/")
            menu_button = responsive_page.locator("#menu-button")
            menu_button.click()
            workspace_summary = responsive_page.locator(
                "#site-nav .workspace-nav summary"
            )
            workspace_summary.click()
            assert responsive_page.locator(
                "#site-nav .workspace-links a[href='/document-scan']"
            ).is_visible()
            responsive_page.keyboard.press("Escape")
            assert responsive_page.locator(
                "#site-nav .workspace-nav details"
            ).get_attribute("open") is None
            expect(workspace_summary).to_be_focused()
            responsive_page.keyboard.press("Escape")
            assert menu_button.get_attribute("aria-expanded") == "false"
            responsive_page.goto(origin + "/tasks")
            responsive_page.emulate_media(reduced_motion="reduce")
            responsive_page.keyboard.press("Tab")
            expect(responsive_page.locator(".skip-link")).to_be_focused()
            focus_style = responsive_page.locator(".skip-link").evaluate(
                "(element) => ({width: getComputedStyle(element).outlineWidth, "
                "style: getComputedStyle(element).outlineStyle, "
                "reduced: matchMedia('(prefers-reduced-motion: reduce)').matches, "
                "transition: getComputedStyle(element).transitionProperty})"
            )
            assert focus_style == {
                "width": "3px",
                "style": "solid",
                "reduced": True,
                "transition": "none",
            }, focus_style
            colors = responsive_page.evaluate(
                """() => {
                  const style = getComputedStyle(document.documentElement);
                  return Object.fromEntries([
                    '--ink', '--ink-muted', '--bg', '--bg-quote', '--primary',
                    '--primary-darker', '--bg-alt', '--focus', '--surface', '--success-ink',
                    '--success-bg', '--warning-ink', '--warning-bg', '--error',
                    '--error-bg', '--header-hint'
                  ].map((key) => [key, style.getPropertyValue(key).trim()]));
                }"""
            )
            contrast_pairs = (
                ("body text", colors["--ink"], colors["--bg"], 4.5),
                ("muted text", colors["--ink-muted"], colors["--bg"], 4.5),
                ("links", colors["--primary"], colors["--bg"], 4.5),
                ("primary navigation links", colors["--primary-darker"], colors["--bg-alt"], 4.5),
                ("primary button", "#ffffff", colors["--primary"], 4.5),
                ("success label", colors["--success-ink"], colors["--success-bg"], 4.5),
                ("warning label", colors["--warning-ink"], colors["--warning-bg"], 4.5),
                ("error indicator", colors["--error"], colors["--error-bg"], 3.0),
                ("quoted-source text", colors["--primary-darker"], colors["--bg-quote"], 4.5),
                ("header tagline", colors["--header-hint"], colors["--primary-darker"], 4.5),
                ("focus ring", colors["--focus"], colors["--surface"], 3.0),
            )
            ratios = {
                label: round(_contrast_ratio(foreground, background), 2)
                for label, foreground, background, _threshold in contrast_pairs
            }
            for label, foreground, background, threshold in contrast_pairs:
                assert _contrast_ratio(foreground, background) >= threshold, (
                    label, ratios[label], threshold,
                )
            assert not responsive_errors, responsive_errors
            responsive_context.close()
            print(
                f"PASS: all {len(compact_routes)} route views fit at 390, 640, 768, and "
                "1280 CSS pixels; these are responsive-width checks, not browser zoom; "
                "focus, reduced motion, and contrast checks passed: " + str(ratios)
            )
        finally:
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_public_access.py https://your-app")
    verify_public_access(sys.argv[1].rstrip("/"))
