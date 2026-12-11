"""Check the live interface: python tests/browser_service_wayfinding.py ORIGIN."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def verify_wayfinding(origin: str) -> None:
    today = date.today().isoformat()
    with urlopen(origin + "/api/v1/service-coverage?as_of=" + today, timeout=60) as response:
        coverage = json.load(response)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        try:
            context = browser.new_context(viewport={"width": 390, "height": 900})
            try:
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error, target=errors: target.append(str(error)))
                page.goto(origin)
                expect(page.locator("h1")).to_have_text(
                    "Find help and know what to do next.",
                )
                expect(page.locator("#coverage .coverage-summary-list > li")).to_have_count(
                    len(coverage["programs"]), timeout=60000,
                )
                assert page.locator("#coverage .coverage-facts").count() == 0
                assert page.locator(".home-goal-list a").count() >= 6
                expect(
                    page.locator(".home-supporting-links a[href='/developer']")
                ).to_be_visible()
                expect(
                    page.locator(".home-supporting-links a[href='/developer']")
                ).to_have_text("Connect software through the API or MCP")
                expect(page.locator(".home-intro")).to_contain_text(
                    "caseworkers, tax preparers, community partners, and policy editors"
                )
                expect(
                    page.locator(".home-supporting-links a[href='/admin/brand-options']"),
                ).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.goto(origin + "/capabilities#service-coverage")
                programs = page.locator("#service-coverage-results .coverage-program")
                expect(programs).to_have_count(len(coverage["programs"]), timeout=60000)
                expect(
                    programs.first.locator(".usa-accordion__button").first
                ).to_have_attribute("aria-expanded", "false")
                programs.first.locator(".usa-accordion__button").first.click()
                expect(programs.first.locator(".coverage-location").first).to_be_visible()
                expect(
                    programs.first.locator(".coverage-location .coverage-facts")
                ).to_be_hidden()
                programs.first.locator(".coverage-location .usa-accordion__button").first.click()
                expect(
                    programs.first.locator(".coverage-location .coverage-facts")
                ).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.locator("#coverage-as-of").fill("2026-12-02")
                page.locator("#coverage-as-of").dispatch_event("change")
                expect(
                    page.locator("#service-coverage-results .coverage-date")
                ).to_contain_text("Dec 2, 2026", timeout=60000)
                page.locator("#coverage-as-of").fill(today)
                page.locator("#coverage-as-of").dispatch_event("change")
                expect(programs).to_have_count(len(coverage["programs"]), timeout=60000)
                assert not errors, errors
                print("PASS purpose, program/location coverage and date selection at 390px")
                page.set_viewport_size({"width": 1280, "height": 900})
                page.goto(origin)
                expect(page.locator("#coverage .coverage-summary-list > li")).to_have_count(
                    len(coverage["programs"]), timeout=60000,
                )
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.goto(origin + "/capabilities#service-coverage")
                expect(page.locator("#service-coverage-results .coverage-program")).to_have_count(
                    len(coverage["programs"]), timeout=60000,
                )
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                print("PASS responsive coverage layout at 1280px")
            finally:
                context.close()

            page = browser.new_page()
            fail = True

            def interrupt_once(route):
                nonlocal fail
                if fail:
                    fail = False
                    route.abort()
                else:
                    route.continue_()

            page.route("**/api/v1/service-coverage?*", interrupt_once)
            page.goto(origin + "/capabilities")
            retry = page.get_by_role("button", name="Retry this date", exact=True)
            expect(retry).to_be_visible()
            retry.click()
            expect(page.locator("#service-coverage-results .coverage-program")).to_have_count(
                len(coverage["programs"]), timeout=60000,
            )
            page.close()
            page = browser.new_page()
            page.route("**/api/v1/manual/provenance?*", lambda route: route.abort())
            page.goto(origin)
            expect(page.locator("#coverage .coverage-summary-list > li")).to_have_count(
                len(coverage["programs"]), timeout=60000,
            )
            page.locator("#technical-details .usa-accordion__button").click()
            expect(page.locator("#quote-status")).to_contain_text("could not be loaded")
            assert page.locator("#coverage .usa-alert--error").count() == 0
            page.close()
            print("PASS coverage retry and independent technical-check failure")
        finally:
            browser.close()


if __name__ == "__main__":
    verify_wayfinding(sys.argv[1].rstrip("/"))
