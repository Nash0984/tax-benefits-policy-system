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
                page.locator("#st-url").fill("http://invalid.example.test")
                page.locator("#btn-check").click()
                expect(page.locator("#error-summary")).to_contain_text("Use an HTTPS source link")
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
                page.goto(origin + "/navigator")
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
                expect(page.get_by_role("region", name="Navigator assistance steps")).to_be_hidden()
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
                assert not errors, errors
                context.close()
                print(f"PASS: public access, Navigator and glossary at {width}px")
        finally:
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_public_access.py https://your-app")
    verify_public_access(sys.argv[1].rstrip("/"))
