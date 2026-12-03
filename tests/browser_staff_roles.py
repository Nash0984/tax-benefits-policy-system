"""Verify real Clerk sessions and staff workflows using approved temporary test users.

Pass the app origin and a mode-0600 fixture containing provider-issued sign-in
tickets. This runner does not create users, forge tokens, or save browser state.
The operator must remove the temporary provider identities after the run.
"""
from __future__ import annotations

import base64
import io
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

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

def document_png(amount: int) -> bytes:
    image = Image.new("RGB", (1600, 500), "white")
    ImageDraw.Draw(image).text(
        (40, 100), f"Gross Pay ${amount}.00 Weekly",
        font=ImageFont.load_default(size=80), fill="black",
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def verify_contextless_document_rechecks(worker, supervisor) -> None:
    """Legacy/contextless API uploads must not stop the staff document list."""
    ids = []
    encoded = base64.b64encode(document_png(250)).decode()
    for _ in range(2):
        response = worker.evaluate(
            """async (encoded) => {
              const token = await window.Clerk.session.getToken();
              const bytes = Uint8Array.from(atob(encoded), item => item.charCodeAt(0));
              const response = await fetch('/api/v1/staff/documents', {
                method: 'POST', headers: {
                  Authorization: 'Bearer ' + token, 'Content-Type': 'image/png'
                }, body: bytes
              });
              return {status: response.status, body: await response.json()};
            }""",
            encoded,
        )
        assert response["status"] == 200, response
        assert response["body"]["verification_context"] is None
        ids.append(response["body"]["document_id"])
    worker.reload()
    expect(worker.locator("#workspace")).to_be_visible(timeout=30000)
    for document_id in ids:
        card = worker.locator("#document-" + document_id)
        expect(card.get_by_text("This document has no rule context.", exact=False)).to_be_visible(
            timeout=30000,
        )
        expect(card.get_by_role("button", name="Rerun the source check")).to_be_visible()
        expect(card.get_by_role("button", name="Confirm reviewed facts")).to_be_visible()
    worker.locator("#staff-create-intake").click()
    intake = worker.locator("#staff-document-intake")
    expect(intake).not_to_have_value("")
    intake_id = intake.input_value()
    worker.locator("#staff-document-program").select_option("SNAP")
    worker.locator("#staff-document-jurisdiction").select_option("pa")
    worker.locator("#staff-document-date").fill("2026-12-03")
    worker.locator("#staff-document-purpose").select_option("gross_nonexempt_income")
    worker.locator("#staff-document-stage").select_option("recertification")
    for document_id in ids:
        card = worker.locator("#document-" + document_id)
        card.get_by_label("Intake for this document", exact=True).select_option(intake_id)
        card.get_by_label("Member number or household reference").fill("member-1")
        card.get_by_label("Fact reference, such as job-1 or home-1").fill("job-1")
        card.get_by_label("Evidence period starts").fill("2026-11-01")
        card.get_by_label("Evidence period ends").fill("2026-11-30")
        with worker.expect_response(
            lambda response, document_id=document_id: response.url.endswith(
                f"/{document_id}/reassess"
            )
        ) as checked:
            card.get_by_role("button", name="Rerun the source check").click()
        assert checked.value.status == 200, checked.value.text()
        expect(card.get_by_label("Did the income source change?")).to_be_visible()
    cleared = request(supervisor, "/api/v1/staff/workspace/clear", "POST")
    assert cleared["status"] == 200, cleared
    for page in (worker, supervisor):
        page.reload()
        expect(page.locator("#workspace")).to_be_visible(timeout=30000)
    print("PASS: contextless and subsequent staff documents render and can be rechecked", flush=True)


def verify_staff_roles(origin: str, fixture_path: Path) -> None:
    fixture = json.loads(fixture_path.read_text())
    assert fixture["purpose"] == "temporary_document_conflict_verification"
    assert fixture_path.stat().st_mode & 0o077 == 0, "Fixture must not be group/world accessible"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        contexts = []
        pages = {}
        workspace_cleared = False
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
                # Development preview proxies rewrite SameSite for iframe use.
                # The application's Strict setting is checked at the server in
                # test_staff_workspace_access; do not weaken it to fit the proxy.
                preview = (urlsplit(origin).hostname or "").endswith(".replit.dev")
                expected_same_site = "None" if preview else "Strict"
                assert workspace_cookie["sameSite"] == expected_same_site, {
                    "sameSite": workspace_cookie["sameSite"], "preview": preview,
                }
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
            # Reset only the explicitly approved test organization's transient
            # workspace, so a failed previous attempt cannot affect this run.
            cleared = request(supervisor, "/api/v1/staff/workspace/clear", "POST")
            assert cleared["status"] == 200, cleared
            for staff_page in (worker, supervisor, reviewer):
                staff_page.reload()
                expect(staff_page.locator("#workspace")).to_be_visible(timeout=30000)
            expect(worker.locator("#document-work")).to_be_visible()
            expect(worker.locator("#review-work")).to_be_hidden()
            expect(reviewer.locator("#upload-form")).to_be_hidden()
            expect(reviewer.locator("#review-work")).to_be_visible()
            rejected_sample = request(
                worker, "/api/v1/staff/review-queue/sample", "POST", {"sample_size": 1},
            )
            assert rejected_sample["status"] == 403

            verify_contextless_document_rechecks(worker, supervisor)

            worker.locator("#document-file").set_input_files({
                "name": "verification-pay.png", "mimeType": "image/png",
                "buffer": document_png(250),
            })
            worker.locator("#staff-create-intake").click()
            expect(worker.locator("#staff-document-intake")).not_to_have_value("")
            worker.locator("#staff-evidence-member").fill("member-1")
            worker.locator("#staff-evidence-reference").fill("job-1")
            worker.locator("#staff-evidence-start").fill("2026-11-01")
            worker.locator("#staff-evidence-end").fill("2026-11-30")
            expect(worker.locator("#staff-document-program option[value='SNAP']")).to_have_count(1)
            worker.locator("#staff-document-program").select_option("SNAP")
            worker.locator("#staff-document-jurisdiction").select_option("pa")
            worker.locator("#staff-document-date").fill("2026-12-03")
            worker.locator("#staff-document-purpose").select_option("gross_nonexempt_income")
            worker.locator("#staff-document-stage").select_option("recertification")
            worker.locator("#upload-button").click()
            source_changed = worker.get_by_label("Did the income source change?")
            expect(source_changed).to_be_visible(timeout=30000)
            source_changed.select_option("false")
            worker.get_by_label("Prior income amount, dollars").fill("1000.00")
            current_income = worker.get_by_label("Current income amount, dollars")
            current_income.fill("1050.01")
            for label in (
                "Is the information incomplete?", "Is the information inaccurate?",
                "Is the information inconsistent?", "Is the information outdated?",
            ):
                worker.get_by_label(label).select_option("false")
            worker.get_by_role("button", name="Rerun the source check").click()
            expect(worker.get_by_text("verification triggered", exact=False)).to_be_visible(
                timeout=30000,
            )
            expect(current_income).to_have_value("1050.01")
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
            original = own_records["body"][0]
            first_id = original["document_id"]
            staff_record_text = json.dumps(own_records["body"])
            assert "case_facts" not in staff_record_text
            assert "105001" not in staff_record_text
            assert request(other, "/api/v1/staff/documents") == {"status": 200, "body": []}
            assert request(reviewer, "/api/v1/staff/documents") == {"status": 200, "body": []}

            worker.locator("#document-file").set_input_files({
                "name": "second-pay-evidence.png", "mimeType": "image/png",
                "buffer": document_png(300),
            })
            worker.locator("#upload-button").click()
            first_card = worker.locator("#document-" + first_id)
            expect(first_card).to_contain_text("Conflicting evidence needs review", timeout=30000)
            expect(worker.locator("#household-evaluation")).to_be_hidden()
            assert "Review-only rule results" not in worker.locator(
                "#evaluation-result",
            ).inner_text()
            after = request(worker, "/api/v1/staff/documents")["body"]
            assert len(after) == 2
            second_id = next(
                item["document_id"] for item in after if item["document_id"] != first_id
            )
            assert all(item["confirmed_pay"] is None for item in after)
            stale = request(worker, f"/api/v1/staff/documents/{first_id}/confirm", "POST", {
                "confirmed": True, "gross_pay_cents": 25000, "pay_frequency": "weekly",
                "evidence_revision": original["evidence_revision"],
                "conflict_review_reason": "Reviewed both originals.",
            })
            assert stale["status"] == 409, stale
            blocked = request(worker, f"/api/v1/staff/documents/{first_id}/evaluate", "POST", {
                "members": [{"person_id": "member-1", "age": 34, "is_primary_applicant": True}],
                "case": {"jurisdiction": "pa", "as_of_date": "2026-12-03"},
                "member_id": "member-1", "confirm_replace_monthly_wages": True,
            })
            assert blocked["status"] == 409, blocked
            expect(first_card.locator("a[href^='/staff#document-']")).to_have_count(2)
            first_card.locator(f"a[href='/staff#document-{second_id}']").focus()
            worker.keyboard.press("Enter")
            expect(worker.locator("#document-" + second_id)).to_be_focused()
            for doc_id in (first_id, second_id):
                card = worker.locator("#document-" + doc_id)
                card.get_by_label("Explain the conflict and the value you are confirming").fill(
                    "Reviewed both originals; retaining this source's value for documented review.",
                )
                card.get_by_role("button", name="Confirm reviewed facts", exact=True).click()
                expect(card).to_contain_text("Conflicting evidence reviewed by staff")
            expect(first_card.get_by_role(
                "button", name="Evaluate household with confirmed pay",
            )).to_be_visible()
            assert worker.evaluate("document.documentElement.scrollWidth <= innerWidth")
            print(
                "PASS: conflicting OCR evidence, source navigation, stale confirmation and "
                "calculation gates, and staff explanations", flush=True,
            )

            supervisor.locator("#sample-size").fill("2")
            supervisor.locator("#sample-form button").click()
            expect(supervisor.locator("#staff-status")).to_contain_text(
                "Selected 2 case(s)", timeout=30000,
            )
            reviewer.reload()
            review_first = reviewer.locator("#document-" + first_id)
            expect(review_first.get_by_label("Review outcome", exact=True)).to_be_visible(
                timeout=30000,
            )
            expect(review_first.locator("a[href^='/staff#document-']")).to_have_count(2)
            review_first.get_by_label("Review outcome", exact=True).select_option("accepted")
            review_first.get_by_role("button", name="Save review decision", exact=True).click()
            expect(reviewer.locator("#review-queue-items")).to_contain_text(
                "Review decision: accepted",
            )
            supervisor.locator("#load-report").click()
            expect(supervisor.locator("#report-result pre")).to_be_visible(timeout=30000)
            report = json.loads(supervisor.locator("#report-result").inner_text())
            assert report["reviewed"] == 1, report
            assert report["documents_with_conflicts"] == 2, report
            assert report["documents_needing_conflict_review"] == 0, report
            review_second = reviewer.locator("#document-" + second_id)
            review_second.get_by_label("Review outcome", exact=True).select_option(
                "correction_required",
            )
            review_second.get_by_role("button", name="Save review decision", exact=True).click()
            expect(review_second).to_contain_text("Review decision: correction_required")
            worker.reload()
            second_card = worker.locator("#document-" + second_id)
            second_card.locator("[id^='recheck-pay-']").fill("250.00")
            second_card.get_by_role("button", name="Rerun the source check", exact=True).click()
            expect(second_card).not_to_contain_text("Conflicting evidence needs review")
            expect(second_card.get_by_role(
                "button", name="Confirm reviewed facts", exact=True,
            )).to_be_visible()
            refreshed = request(worker, "/api/v1/staff/documents")["body"]
            prior_accepted = next(item for item in refreshed if item["document_id"] == first_id)
            assert prior_accepted["review_decision"] is None
            assert prior_accepted["worker_confirmed_by"] is None
            assert all(not item["conflicts"] for item in refreshed)
            print(
                "PASS: independent source review, conflict reporting, returned corrections, "
                "and invalidation of prior acceptance", flush=True,
            )
            supervisor.once("dialog", lambda dialog: dialog.accept())
            supervisor.locator("#end-session").click()
            expect(supervisor.locator("#staff-status")).to_contain_text("new empty workspace")
            assert request(supervisor, "/api/v1/staff/documents") == {"status": 200, "body": []}
            workspace_cleared = True
            print(
                "PASS: local OCR, confirmed-pay household evaluation, organization isolation, "
                "independent review and clearing", flush=True,
            )
        finally:
            supervisor = pages.get(("supervisor", "agency"))
            if supervisor is not None and not workspace_cleared:
                try:
                    cleared = request(supervisor, "/api/v1/staff/workspace/clear", "POST")
                    assert cleared["status"] == 200, "Temporary workspace cleanup failed"
                except Exception:
                    print("ERROR: temporary workspace cleanup needs another attempt", flush=True)
            for context in contexts:
                context.close()
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage: python tests/browser_staff_roles.py APP_ORIGIN PRIVATE_FIXTURE_PATH"
        )
    verify_staff_roles(sys.argv[1].rstrip("/"), Path(sys.argv[2]))
