"""Verify real Clerk sessions and staff workflows using approved temporary test users.

Pass the app origin and a mode-0600 fixture containing provider-issued sign-in
tickets. This runner does not create users, forge tokens, or save browser state.
The operator must remove the temporary provider identities after the run.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright


def request(page, path: str, method: str = "GET", body=None):
    return page.evaluate(
        """async ({path, method, body}) => {
          const token = await window.Clerk.session.getToken();
          const response = await fetch(path, {
            method,
            headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
            ...(body === null ? {} : {body: JSON.stringify(body)})
          });
          return {status: response.status, body: await response.json()};
        }""", {"path": path, "method": method, "body": body},
    )


def verify_staff_roles(origin: str, fixture_path: Path) -> None:
    fixture = json.loads(fixture_path.read_text())
    assert fixture_path.stat().st_mode & 0o077 == 0, "Fixture must not be group/world accessible"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        contexts = []
        pages = {}
        try:
            for user in fixture["users"]:
                context = browser.new_context(viewport={"width": 390, "height": 900})
                contexts.append(context)
                page = context.new_page()
                page.goto(origin + "/staff")
                page.wait_for_function("window.Clerk && window.Clerk.loaded")
                page.evaluate(
                    """async ({ticket, organization}) => {
                      const attempt = await window.Clerk.client.signIn.create({
                        strategy: 'ticket', ticket
                      });
                      if (attempt.status !== 'complete') {
                        throw new Error('Clerk sign-in is incomplete');
                      }
                      await window.Clerk.setActive({
                        session: attempt.createdSessionId, organization
                      });
                    }""", {"ticket": user["ticket"], "organization": user["organization"]},
                )
                expect(page.locator("#workspace")).to_be_visible(timeout=30000)
                me = request(page, "/api/v1/staff/me")
                assert me["status"] == 200 and me["body"]["role"] == user["role"], me
                cookies = context.cookies()
                workspace_cookie = next(c for c in cookies if c["name"] == "policy_staff_session")
                assert workspace_cookie["secure"] and workspace_cookie["httpOnly"]
                assert workspace_cookie["sameSite"] == "Strict"
                assert not me["body"]["can_publish_policy"]
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                pages[(user["role"], user["label"])] = page
                print(
                    "PASS: genuine Clerk sign-in and server workspace for",
                    user["role"], user["label"], flush=True,
                )

            worker = pages[("caseworker", "agency")]
            supervisor = pages[("supervisor", "agency")]
            reviewer = pages[("reviewer", "agency")]
            other = pages[("caseworker", "otherAgency")]
            expect(worker.locator("#document-work")).to_be_visible()
            expect(worker.locator("#review-work")).to_be_hidden()
            expect(reviewer.locator("#upload-form")).to_be_hidden()
            expect(reviewer.locator("#review-work")).to_be_visible()
            rejected_sample = request(
                worker, "/api/v1/staff/review-queue/sample", "POST", {"sample_size": 1},
            )
            assert rejected_sample["status"] == 403

            image = Image.new("RGB", (1600, 500), "white")
            ImageDraw.Draw(image).text(
                (40, 100), "Gross Pay $250.00 Weekly",
                font=ImageFont.load_default(size=80), fill="black",
            )
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            worker.locator("#document-file").set_input_files({
                "name": "verification-pay.png", "mimeType": "image/png",
                "buffer": buffer.getvalue(),
            })
            worker.locator("#upload-button").click()
            expect(worker.get_by_role("button", name="Confirm reviewed facts")).to_be_visible(
                timeout=30000,
            )
            worker.get_by_role("button", name="Confirm reviewed facts").click()
            worker.get_by_role("button", name="Evaluate household with confirmed pay").click()
            worker.locator("#staff-jurisdiction").select_option("pa")
            worker.locator("#staff-date").fill("2026-12-01")
            worker.locator("#staff-rent").fill("900")
            worker.locator("#staff-utilities").select_option("true")
            worker.locator("#staff-tax-liability").fill("0")
            worker.get_by_label("Age in years", exact=True).fill("34")
            for label in (
                "Monthly wages, in dollars", "Monthly unearned income, in dollars",
                "Annual investment income, in dollars",
                "Annual self-employment net profit, in dollars",
                "Annual self-employment expenses, in dollars",
            ):
                worker.get_by_label(label, exact=True).fill("0")
            worker.get_by_label("Spouse in this roster", exact=True).select_option("__none__")
            worker.locator("[id^=member-parent-status-]").select_option("none")
            worker.get_by_label("Claimed as a dependent by", exact=True).select_option("__none__")
            worker.get_by_label(
                "Purchases and prepares food with this household", exact=True,
            ).select_option("true")
            for label in (
                "Is a student", "Is elderly or disabled",
                "Has self-employment inventory or employees", "Has rental or K-1 income",
            ):
                worker.get_by_label(label, exact=True).select_option("false")
            worker.locator("#staff-primary-applicant").select_option(label="Member 1")
            worker.locator("#confirmed-pay-member").select_option(label="Member 1")
            worker.locator("#confirm-replace-wages").check()
            worker.locator("#evaluate-button").click()
            expect(worker.locator("#evaluation-result")).to_contain_text(
                "Review-only rule results", timeout=60000,
            )
            own_records = request(worker, "/api/v1/staff/documents")
            assert own_records["status"] == 200 and len(own_records["body"]) == 1
            assert request(other, "/api/v1/staff/documents") == {"status": 200, "body": []}
            assert request(reviewer, "/api/v1/staff/documents") == {"status": 200, "body": []}

            supervisor.locator("#sample-size").fill("1")
            supervisor.locator("#sample-form button").click()
            expect(supervisor.locator("#staff-status")).to_contain_text(
                "Selected 1 case(s)", timeout=30000,
            )
            reviewer.reload()
            expect(reviewer.get_by_label("Review outcome", exact=True)).to_be_visible(timeout=30000)
            reviewer.get_by_label("Review outcome", exact=True).select_option("accepted")
            reviewer.get_by_role("button", name="Save review decision", exact=True).click()
            expect(reviewer.locator("#review-queue-items")).to_contain_text(
                "Review decision: accepted",
            )
            supervisor.locator("#load-report").click()
            report = json.loads(supervisor.locator("#report-result").inner_text())
            assert report["reviewed"] == 1, report
            supervisor.once("dialog", lambda dialog: dialog.accept())
            supervisor.locator("#end-session").click()
            expect(supervisor.locator("#staff-status")).to_contain_text("new empty workspace")
            assert request(supervisor, "/api/v1/staff/documents") == {"status": 200, "body": []}
            print(
                "PASS: local OCR, confirmed-pay household evaluation, organization isolation, "
                "independent review and clearing", flush=True,
            )
        finally:
            for context in contexts:
                context.close()
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage: python tests/browser_staff_roles.py APP_ORIGIN PRIVATE_FIXTURE_PATH"
        )
    verify_staff_roles(sys.argv[1].rstrip("/"), Path(sys.argv[2]))
