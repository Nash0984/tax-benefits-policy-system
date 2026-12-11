"""Real Auth0 session and branding checks against disposable local PostgreSQL.

Usage: set PLAYWRIGHT_NODEJS_PATH to the existing node executable, then run:
python tests/browser_brand_options.py PRIVATE_FIXTURE

The mode-0600 fixture must contain private browser-state paths from real logins for three
approved temporary identities: platform_owner, other_owner and caseworker.
It also supplies platform_organization and other_organization IDs, both temporary.
AUTH0_BROWSER_TEST_ORIGIN must be an approved HTTPS origin proxied to local port 5001.
No authentication is mocked, no real database is used, and no browser state is saved.
Provider resources must be removed by the operator after this runner exits.
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

import psycopg
from auth0_browser_session import authenticated_context
from playwright.sync_api import expect, sync_playwright

ORIGIN = os.environ.get("AUTH0_BROWSER_TEST_ORIGIN", "").rstrip("/")
LOCAL_ORIGIN = "http://127.0.0.1:5001"


def request(page, path: str, method: str = "GET", body=None):
    return page.evaluate(
        """async ({path, method, body}) => {
          const response = await fetch(path, {
            method, credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
            ...(body === null ? {} : {body: JSON.stringify(body)})
          });
          return {status: response.status, body: await response.json()};
        }""", {"path": path, "method": method, "body": body},
    )


def start_app(env: dict[str, str], log):
    app = subprocess.Popen(
        [sys.executable, "-m", "policy_system.main", "serve",
         "--host", "127.0.0.1", "--port", "5001"],
        env=env, stdout=log, stderr=log,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if app.poll() is not None:
            raise AssertionError("The isolated app failed to start; inspect its private test log.")
        try:
            with urlopen(LOCAL_ORIGIN + "/api/v1/branding", timeout=2) as response:
                if response.status == 200:
                    return app
        except (URLError, TimeoutError):
            time.sleep(.1)
    app.terminate()
    app.wait(timeout=10)
    raise AssertionError("The isolated application did not become ready.")


def stop_app(app) -> None:
    app.terminate()
    app.wait(timeout=15)


def exercise(fixture: dict, env: dict[str, str], log, conn) -> None:
    app = start_app(env, log)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True, args=["--no-sandbox"],
        )
        contexts = []
        errors: list[str] = []
        pages = {}
        try:
            for user in fixture["users"]:
                # Start the app first, then validate a real Auth0 session for this HTTPS origin.
                context = authenticated_context(
                    browser, user, ORIGIN, viewport={"width": 1280, "height": 900},
                )
                contexts.append(context)
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(ORIGIN + "/admin/brand-options")
                pages[user["label"]] = page
                if user["label"] == "platform_owner":
                    expect(page.locator("#brand-editor")).to_be_visible(timeout=30000)
                else:
                    expect(page.locator("#brand-auth-status")).to_contain_text(
                        "platform-owner", timeout=30000,
                    )
                    expect(page.locator("#brand-editor")).to_be_hidden()
                    assert request(page, "/api/v1/admin/branding")["status"] == 403
                    assert request(page, "/api/v1/admin/branding", "PUT", {})["status"] == 403
                assert request(page, "/api/v1/staff/me")["status"] == 200
            print("PASS: real Auth0 sessions accept only the platform-organization Owner",
                  flush=True)

            owner = pages["platform_owner"]
            expect(owner.locator('[name="directions.jawn.palette"] option')).to_have_count(21)
            for width in (320, 390, 768, 1280):
                owner.set_viewport_size({"width": width, "height": 900})
                assert owner.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                assert owner.locator("h1").evaluate(
                    "e => parseFloat(getComputedStyle(e).fontSize) <= 34"
                )
                owner.locator('[name="directions.jawn.service_name"]').focus()
                assert owner.locator('[name="directions.jawn.service_name"]').evaluate(
                    "e => getComputedStyle(e).outlineStyle === 'solid'"
                )
            owner.locator('[name="composition.analysis.direction"]').select_option("jawn")
            owner.locator('[name="composition.analysis.palette"]').select_option("qc_navy")
            owner.locator('[name="composition.staff.direction"]').select_option("agency")
            owner.locator('[name="composition.staff.palette"]').select_option("harbor")
            owner.locator('[name="composition.staff.typography"]').select_option("editorial")
            owner.locator('[name="composition.staff.treatment"]').select_option("compact")
            owner.locator("#brand-save").click()
            expect(owner.locator("#brand-save-status")).to_contain_text("Brand settings saved.")
            saved = request(owner, "/api/v1/admin/branding")["body"]["configuration"]
            assert saved["revision"] == 1
            assert saved["composition"]["analysis"]["direction"] == "jawn"
            for path, name, palette in (
                ("/", "Tax and Benefits Policy Navigator", "current"),
                ("/pre-issuance", "JAWN", "qc_navy"),
                ("/staff", "Tax and Benefits Policy Navigator", "harbor"),
            ):
                owner.goto(ORIGIN + path)
                expect(owner.locator(".site-name")).to_contain_text(name)
                expect(owner.locator("html")).to_have_attribute("data-brand-palette", palette)
            owner.goto(ORIGIN + "/capabilities")
            expect(owner.locator("#capability-directory .task-card")).to_have_count(23)
            expect(owner.locator("#capability-directory")).to_contain_text("JAWN")
            expect(owner.locator("#capability-directory")).to_contain_text(
                "This public check never authorizes issuance."
            )
            owner.goto(ORIGIN + "/tasks")
            expect(owner.locator("#task-options .brand-directory-identity")).to_have_count(21)
            owner.locator("#task-search").fill("pre-issuance")
            expect(owner.locator("#task-options .brand-directory-identity")).to_contain_text("JAWN")
            print("PASS: saved mixtures appear on landing, focused checks, staff and directories",
                  flush=True)

            stop_app(app)
            app = start_app(env, log)
            owner.goto(ORIGIN + "/pre-issuance")
            expect(owner.locator("html")).to_have_attribute("data-brand-palette", "qc_navy")
            owner.goto(ORIGIN + "/admin/brand-options")
            expect(owner.locator("#brand-editor")).to_be_visible(timeout=30000)
            assert request(owner, "/api/v1/admin/branding")["body"]["configuration"] == saved
            assert request(owner, "/api/v1/admin/branding", "PUT", saved)["status"] == 200
            owner.locator('[name="directions.jawn.tagline"]').fill("Tax and benefit rule sources")
            owner.locator("#brand-save").click()
            expect(owner.locator("#brand-conflict-reload")).to_be_visible()
            expect(owner.locator('[name="directions.jawn.tagline"]')).to_have_value(
                "Tax and benefit rule sources",
            )
            owner.once("dialog", lambda dialog: dialog.dismiss())
            owner.locator("#brand-conflict-reload").click()
            expect(owner.locator('[name="directions.jawn.tagline"]')).to_have_value(
                "Tax and benefit rule sources",
            )
            owner.once("dialog", lambda dialog: dialog.accept())
            owner.locator("#brand-conflict-reload").click()
            expect(owner.locator("#brand-save-status")).to_contain_text(
                "Earlier edits were discarded",
            )
            owner.locator('[name="directions.jawn.tagline"]').fill("Tax and benefit rule sources")
            owner.locator("#brand-save").click()
            expect(owner.locator("#brand-save-status")).to_contain_text("Brand settings saved.")
            print("PASS: process restart preserves settings and stale saves retain unsaved edits",
                  flush=True)

            other_identity = next(
                user for user in fixture["users"] if user["label"] == "other_owner"
            )
            owner.context.clear_cookies()
            owner.context.add_cookies(json.loads(Path(other_identity["storage_state"]).read_text())["cookies"])
            owner.reload()
            expect(owner.locator("#brand-editor")).to_be_hidden(timeout=30000)
            assert request(owner, "/api/v1/admin/branding")["status"] == 403
            assert owner.locator('[name="directions.jawn.tagline"]').count() == 0
            owner_identity = next(
                user for user in fixture["users"] if user["label"] == "platform_owner"
            )
            owner.context.clear_cookies()
            owner.context.add_cookies(json.loads(Path(owner_identity["storage_state"]).read_text())["cookies"])
            owner.reload()
            expect(owner.locator("#brand-editor")).to_be_visible(timeout=30000)
            owner.locator("#brand-sign-out").click()
            owner.wait_for_url(lambda url: not url.startswith(ORIGIN + "/admin/brand-options"))
            owner.goto(ORIGIN + "/admin/brand-options")
            expect(owner.locator("#brand-editor")).to_be_hidden()
            print("PASS: organization switching and sign-out clear the protected editor",
                  flush=True)

            worker = pages["caseworker"]
            worker.goto(ORIGIN + "/staff")
            expect(worker.locator("#workspace")).to_be_visible(timeout=30000)
            assert request(worker, "/api/v1/admin/branding")["status"] == 403
            assert any(c["name"] == "policy_staff_session" for c in worker.context.cookies())
            assert conn.execute("SELECT count(*) FROM audit_events").fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM partner_certifications").fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM product_brand_settings").fetchone() == (1,)
            assert not errors, errors
            print("PASS: genuine staff session still works; branding writes no case or audit rows",
                  flush=True)
        finally:
            for context in contexts:
                context.close()
            browser.close()
            if app.poll() is None:
                stop_app(app)


def main(fixture_path: Path) -> None:
    assert fixture_path.stat().st_mode & 0o077 == 0, "Fixture must be private"
    assert ORIGIN.startswith("https://"), (
        "Set AUTH0_BROWSER_TEST_ORIGIN to an approved HTTPS test origin."
    )
    assert os.environ.get("APP_BASE_URL", "").rstrip("/") == ORIGIN
    fixture = json.loads(fixture_path.read_text())
    with TemporaryDirectory(prefix="brand-browser-pg.") as root:
        data, socket = Path(root) / "data", Path(root) / "socket"
        socket.mkdir()
        subprocess.run(
            ["initdb", "-D", str(data), "-A", "trust", "--encoding=UTF8", "--no-locale"],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["pg_ctl", "-D", str(data), "-l", str(Path(root) / "postgres.log"),
             "-o", f"-k {socket} -p 55441 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True,
        )
        try:
            dsn = f"host={socket} port=55441 dbname=postgres user={getpass.getuser()}"
            with psycopg.connect(dsn, autocommit=True) as conn:
                for name in (
                    "001_schema.sql", "002_seed_programs.sql",
                    "004_partner_certifications.sql", "005_product_brand_settings.sql",
                ):
                    conn.execute((Path("src/policy_system/migrations") / name).read_text())
                env = dict(os.environ)
                for key in ("DATABASE_URL", "POLICY_SYSTEM_DATABASE_URL"):
                    env.pop(key, None)
                env.update({
                    "POLICY_SYSTEM_DATABASE_URL": dsn,
                    "AUTH0_OWNER_ORGANIZATION_ID": fixture["platform_organization"],
                    "POLICY_SYSTEM_AUDIT_LOGGING": "0",
                })
                with (Path(root) / "app.log").open("w") as log:
                    exercise(fixture, env, log, conn)
        finally:
            subprocess.run(
                ["pg_ctl", "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True, capture_output=True,
            )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/browser_brand_options.py PRIVATE_FIXTURE")
    main(Path(sys.argv[1]))
