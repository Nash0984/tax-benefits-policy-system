"""Exercise the export component in isolation, not as proof of authenticated access."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from test_imported_policy_sources import Authority, pair
from test_source_replacements import FileReader

from policy_system.imported_policy_sources import compare_imports

ROOT = Path(__file__).resolve().parents[1]


def verify() -> None:
    imported, original = pair.__wrapped__()
    candidate = {**original, "id": "moved-record"}
    candidate["notes"] = "<img src=x onerror=alert(1)> Full condition text."
    finding = compare_imports(
        [imported], FileReader(original, {"settings/rules/new.json": [candidate]}),
        Authority(None),
    )["findings"][0]
    lead_finding = compare_imports(
        [imported], FileReader(original, {
            "database/moved.sql": "SELECT '" + imported.source_quote.replace("'", "''") + "';",
        }), Authority(None),
    )["findings"][0]
    before = imported.model_dump_json()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=shutil.which("chromium"), args=["--no-sandbox"],
        )
        page = browser.new_page(accept_downloads=True)
        page.set_content(
            '<html lang="en"><head><title>Isolated source export component</title></head>'
            '<body class="source-comparison-page"><main class="container"></main></body></html>'
        )
        for name in ("styles.css", "source-comparison.css"):
            page.add_style_tag(path=str(ROOT / "src/policy_system/ui/static" / name))
        page.add_script_tag(
            path=str(ROOT / "src/policy_system/ui/static/source-replacements.js")
        )
        render = """finding => {
          window.allowExport = true;
          window.fixtureFinding = finding;
          const element = (tag, text, className) => {
            const node = document.createElement(tag);
            if (text != null) node.textContent = String(text);
            if (className) node.className = className;
            return node;
          };
          const details = (label, record) => {
            const node = element('details');
            node.append(element('summary', label));
            node.append(element('pre', JSON.stringify(record, null, 2), 'record-json'));
            return node;
          };
          document.querySelector('main').replaceChildren(PolicySourceReplacements.render(
            finding, element, details,
            changes => details('Field changes', changes),
            () => window.allowExport
          ));
        }"""
        page.evaluate(render, finding)
        button = page.get_by_role("button", name="Confirm and export proposed reference")
        checkbox = page.get_by_role("checkbox")
        expect(button).to_be_disabled()
        assert not page.locator("img").count(), "Source text must not become executable markup"
        for width in (390, 768, 1280):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            ), f"Overflow at {width}px"
        # Check confirmation with the keyboard; native controls retain focus styling.
        checkbox.focus()
        page.keyboard.press("Space")
        expect(checkbox).to_be_checked()
        expect(button).to_be_enabled()
        page.keyboard.press("Tab")
        expect(button).to_be_focused()
        with page.expect_download() as download:
            page.keyboard.press("Enter")
        proposal = json.loads(Path(download.value.path()).read_text())
        assert proposal["original_reference"] == imported.rule_definition["project_reference"]
        assert proposal["pinned_record"] == original
        assert proposal["candidate_record"] == candidate
        assert proposal["proposed_reference"]["path"] == "settings/rules/new.json"
        assert proposal["proposed_reference"]["source_effective_from"] == (
            candidate["effective"]["from"]
        )
        assert proposal["policy_activation"] is False
        assert proposal["persisted"] is False
        assert proposal["purpose"] == "OWNER_CONFIRMED_PROPOSED_REFERENCE_ONLY"
        expect(page.get_by_role("status")).to_contain_text("No stored reference")
        page.evaluate("window.allowExport = false")
        checkbox.uncheck()
        checkbox.check()
        expect(button).to_be_disabled()
        assert imported.model_dump_json() == before
        page.evaluate(render, lead_finding)
        expect(page.get_by_text(
            "Evidence file lead only. Rule equivalence, dates, units and conditions "
            "remain unresolved.",
            exact=True,
        )).to_be_visible()
        checkbox = page.get_by_role("checkbox")
        button = page.get_by_role("button", name="Confirm and export proposed reference")
        expect(button).to_be_disabled()
        checkbox.check()
        with page.expect_download() as lead_download:
            button.click()
        lead_proposal = json.loads(Path(lead_download.value.path()).read_text())
        assert lead_proposal["candidate_kind"] == "EVIDENCE_FILE_LEAD"
        assert lead_proposal["evidence"]["effective_period"] == "UNRESOLVED"
        assert lead_proposal["proposed_reference"]["reference_kind"] == "EVIDENCE_FILE_ONLY"
        assert "rule_id" not in lead_proposal["proposed_reference"]
        assert lead_proposal["candidate_record"]["file_text"] == (
            lead_finding["replacement_candidates"][0]["record"]["file_text"]
        )
        incomplete = copy.deepcopy(finding)
        incomplete["replacement_candidates"][0]["export_eligible"] = False
        page.evaluate(render, incomplete)
        expect(page.get_by_role("checkbox")).to_be_disabled()
        expect(page.get_by_role(
            "button", name="Confirm and export proposed reference",
        )).to_be_disabled()
        browser.close()
    print("PASS: isolated export, full evidence, keyboard controls, text encoding, "
          "and phone/tablet/desktop layout; authenticated UI not exercised.")


if __name__ == "__main__":
    verify()
