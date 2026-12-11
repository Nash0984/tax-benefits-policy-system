from __future__ import annotations

import unittest
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.glossary import list_glossary_terms, load_glossary_bundle
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings

REPO = SeedSqlMemoryRepository()


class TestPublicGlossary(unittest.TestCase):
    def test_source_bundle_is_integrity_checked_and_has_bound_sources(self) -> None:
        bundle = load_glossary_bundle(REPO)
        self.assertEqual(bundle["metadata"]["upstream_schema_version"], "3.0.0")
        self.assertEqual(len(bundle["entries"]), 115)
        self.assertEqual(len(bundle["bindings"]), 133)
        self.assertNotIn("parameters", bundle)
        self.assertNotIn("lint_spec", bundle)
        self.assertTrue(
            all(
                "staff_qc_operational_note" not in binding
                for binding in bundle["bindings"]
            )
        )

    def test_a_changed_stored_term_fails_the_checksum(self) -> None:
        repo = SeedSqlMemoryRepository()
        repo.ref_glossary_entries[0][1]["resident_definition"] += " Tampered."
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            load_glossary_bundle(repo)

    def test_puerto_rico_uses_local_terms_instead_of_excluded_snap_terms(self) -> None:
        result = list_glossary_terms(REPO, "pr", query="PAN", limit=100)
        ids = {item["entry_id"] for item in result["items"]}
        self.assertIn("pr-pan-benefit", ids)
        self.assertNotIn("snap-allotment", ids)

    def test_results_show_only_https_government_sources_and_public_fields(self) -> None:
        result = list_glossary_terms(REPO, "phl", limit=100)
        self.assertTrue(result["items"])
        for item in result["items"]:
            self.assertNotIn("staff_qc_operational_note", item)
            self.assertNotIn("ui_code_rule", item)
            self.assertTrue(item["sources"])
            for source in item["sources"]:
                parsed = urlsplit(source["url"])
                self.assertEqual(parsed.scheme, "https")
                self.assertTrue(
                    (parsed.hostname or "").endswith(".gov")
                    or parsed.hostname == "palegis.us"
                    or (parsed.hostname or "").endswith(".palegis.us")
                )

    def test_invalid_jurisdiction_is_not_silently_mapped(self) -> None:
        with self.assertRaises(ValueError):
            list_glossary_terms(REPO, "unknown")

    def test_public_page_and_api_are_reachable_without_sign_in(self) -> None:
        service = PolicyService(SeedSqlMemoryRepository(), settings=PolicySystemSettings())
        app, _ = create_app_and_mcp(lambda: service)
        with TestClient(app) as client:
            page = client.get("/glossary")
            self.assertEqual(page.status_code, 200)
            self.assertIn("Plain-language program glossary", page.text)
            capabilities = client.get("/api/v1/capabilities")
            self.assertEqual(capabilities.status_code, 200)
            self.assertIn("/glossary", {item["href"] for item in capabilities.json()})

            response = client.post(
                "/api/v1/glossary/search",
                json={"jurisdiction": "pr", "q": "PAN"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("pr-pan-benefit", {item["entry_id"] for item in response.json()["items"]})

            missing = client.post(
                "/api/v1/glossary/search",
                json={"jurisdiction": "unknown"},
            )
            self.assertEqual(missing.status_code, 404)
            detail = missing.json()["detail"]
            self.assertIn("'unknown'", detail)
            self.assertIn("not a covered jurisdiction", detail)
            self.assertIn("Pennsylvania (pa)", detail)
            self.assertIn("Federal rules apply as the fallback", detail)
            too_long = client.post(
                "/api/v1/glossary/search",
                json={"jurisdiction": "us", "q": "x" * 101},
            )
            self.assertEqual(too_long.status_code, 422)


if __name__ == "__main__":
    unittest.main()
