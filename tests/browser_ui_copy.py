"""Inspect protected UI wording through genuine, temporary Clerk sessions.

Supply the application origin and a mode-0600 file of provider-issued tickets.
This check never overrides authentication or saves branding or policy revisions.
Remove the temporary provider accounts and organizations after running it.
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright


def inspect_protected_copy(origin: str, fixture_path: Path) -> None:
    assert fixture_path.stat().st_mode & 0o077 == 0
    fixture = json.loads(fixture_path.read_text())
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"),
            headless=True,
            args=["--no-sandbox"],
        )
        try:
            for identity in fixture["users"]:
                role = identity["role"]
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                entry = "/admin/brand-options" if role == "owner" else (
                    "/partners" if role == "partner" else "/staff/documents"
                )
                page.goto(origin + entry)
                page.wait_for_function("window.Clerk && window.Clerk.loaded")
                page.evaluate(
                    """async ({ticket, organization}) => {
                        const result = await Clerk.client.signIn.create({
                            strategy: "ticket", ticket
                        });
                        if (result.status !== "complete") throw new Error("Sign-in incomplete");
                        await Clerk.setActive({
                            session: result.createdSessionId, organization
                        });
                    }""",
                    {"ticket": identity["ticket"], "organization": identity["organization"]},
                )
                me = page.evaluate(
                    """async () => {
                        const token = await Clerk.session.getToken();
                        const response = await fetch("/api/v1/staff/me", {
                            headers: {Authorization: "Bearer " + token}
                        });
                        const body = await response.json();
                        return {
                            status: response.status, role: body.role,
                            activeOrganization: Clerk.organization && Clerk.organization.id,
                            subject: body.subject, detail: body.detail
                        };
                    }"""
                )
                assert (
                    me["status"] == 200
                    and me["role"] == role
                    and me["activeOrganization"] == identity["organization"]
                    and me["subject"] == identity["user_id"]
                ), me

                if role == "supervisor":
                    expect(page.locator("#workspace")).to_be_visible(timeout=30000)
                    session = next(
                        cookie for cookie in context.cookies()
                        if cookie["name"] == "policy_staff_session"
                    )
                    assert session["httpOnly"] and session["secure"]
                    expect(page.locator(".alert-warning").first).to_contain_text(
                        "Signing out clears this page, not the shared organization workspace."
                    )
                    image = Image.new("RGB", (1600, 500), "white")
                    ImageDraw.Draw(image).text(
                        (40, 100), "Gross Pay $250.00 Weekly",
                        font=ImageFont.load_default(size=80), fill="black",
                    )
                    buffer = io.BytesIO()
                    image.save(buffer, format="PNG")
                    page.locator("#document-file").set_input_files({
                        "name": "interface-copy-check.png",
                        "mimeType": "image/png",
                        "buffer": buffer.getvalue(),
                    })
                    page.locator("#upload-button").click()
                    confirm = page.get_by_role("button", name="Confirm reviewed facts", exact=True)
                    expect(confirm).to_be_visible(timeout=30000)
                    page.get_by_label("Gross pay for one pay period, in dollars").fill("250")
                    page.get_by_label("Pay frequency", exact=True).select_option("weekly")
                    confirm.click()
                    page.get_by_role(
                        "button", name="Evaluate household with confirmed pay", exact=True
                    ).click()
                    expect(page.locator("#confirm-replace-wages-label")).to_contain_text(
                        "for this calculation only"
                    )
                    for width in (390, 1280):
                        page.set_viewport_size({"width": width, "height": 900})
                        assert page.evaluate(
                            "document.documentElement.scrollWidth <= innerWidth"
                        )
                    page.screenshot(path=str(Path(tempfile.gettempdir()) / "ui-copy-staff.jpg"))
                    for route, visible in (
                        ("/staff/case-reviews", "#review-work"),
                        ("/staff/qc-exports", "#qc-export-form"),
                        ("/staff", "#document-work"),
                        ("/partners", "#registration-section"),
                    ):
                        page.goto(origin + route)
                        expect(page.locator("#workspace")).to_be_visible(timeout=30000)
                        expect(page.locator(visible)).to_be_visible()
                        if route == "/partners":
                            expect(page.locator("#partner-status")).to_contain_text(
                                "Partner workspace is ready", timeout=30000
                            )
                    cleared = page.evaluate(
                        """async () => {
                            const token = await Clerk.session.getToken();
                            return (await fetch("/api/v1/staff/workspace/clear", {
                                method: "POST", headers: {Authorization: "Bearer " + token}
                            })).status;
                        }"""
                    )
                    assert cleared == 200
                    print(
                        "PASS: signed-in staff document, case, QC-export "
                        "and partner-supervisor copy"
                    )
                elif role == "owner":
                    expect(page.locator("#brand-editor")).to_be_visible(timeout=30000)
                    expect(page.locator("#brand-auth-status")).to_contain_text(
                        "Owner access confirmed"
                    )
                    for width in (390, 1280):
                        page.set_viewport_size({"width": width, "height": 900})
                        assert page.evaluate(
                            "document.documentElement.scrollWidth <= innerWidth"
                        )
                    page.screenshot(path=str(Path(tempfile.gettempdir()) / "ui-copy-brand.jpg"))
                    page.goto(origin + "/studio")
                    expect(page.locator("#owner-auth-status")).to_contain_text(
                        "You can publish policy revisions", timeout=30000
                    )
                    expect(page.locator("#owner-sign-out")).to_be_visible()
                    expect(page.locator("#studio-auth-status")).not_to_contain_text(
                        "Checking model settings.", timeout=30000
                    )
                    page.screenshot(path=str(Path(tempfile.gettempdir()) / "ui-copy-studio.jpg"))
                    print("PASS: signed-in brand administration and policy-publishing copy")
                else:
                    expect(page.locator("#workspace")).to_be_visible(timeout=30000)
                    expect(page.locator("#submission-section")).to_be_visible()
                    expect(page.locator("#submission-section")).to_contain_text(
                        "activity facts that you confirm are accurate"
                    )
                    expect(page.locator("#registration-section")).to_be_hidden()
                    expect(page.locator("#partner-status")).to_contain_text(
                        "Partner workspace is ready", timeout=30000
                    )
                    page.screenshot(path=str(Path(tempfile.gettempdir()) / "ui-copy-partner.jpg"))
                    page.locator("#sign-out").click()
                    expect(page.locator("#partner-status")).to_contain_text(
                        "saved organization records were not deleted", timeout=30000
                    )
                    expect(page.locator("#workspace")).to_be_hidden()
                    print("PASS: signed-in partner submission and actual sign-out wording")
                assert not errors, errors
                context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    inspect_protected_copy(sys.argv[1].rstrip("/"), Path(sys.argv[2]))
