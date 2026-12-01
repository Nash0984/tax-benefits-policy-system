from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.main import main
from policy_system.mcp_server import JsonRpcMCPServer
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings
from policy_system.staleness import (
    SourceApiUnavailableError,
    UrllibRegulatoryHttpAdapter,
    audit_parameter_windows,
    check_regulatory_sources,
)


class OfficialApiFixture:
    def __init__(self, payload: dict | None) -> None:
        self.payload = payload
        self.requests: list[str] = []

    def get_json(self, url: str) -> dict:
        self.requests.append(url)
        if self.payload is None:
            raise SourceApiUnavailableError("API unavailable in this test")
        return self.payload


class TestPolicyStaleness(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository()
        self.base = self.repo.list_parameter_versions()[0].model_copy(update={
            "param_id": "current",
            "chapter_id": "independent-test-chapter",
            "effective_from": date(2026, 1, 1),
            "effective_to": date(2027, 1, 1),
            "checked_date": date(2026, 11, 1),
            "citation": "7 CFR 273.9",
            "source_url": "https://www.ecfr.gov/current/title-7/section-273.9",
        })

    def report(self, records: list, when: date = date(2026, 12, 1)):
        with patch.object(self.repo, "list_parameter_versions", return_value=records):
            return audit_parameter_windows(self.repo, when)

    def sources(self, client: OfficialApiFixture, live: bool = True):
        with patch.object(self.repo, "list_parameter_versions", return_value=[self.base]):
            return check_regulatory_sources(
                self.repo, date(2026, 12, 1), live=live, http=client
            )

    def test_current_record_near_end_warns(self) -> None:
        self.assertEqual(self.report([self.base]).parameters[0].status,
                         "EXPIRING_SOON_NO_SUCCESSOR")

    def test_contiguous_verified_successor_prevents_warning(self) -> None:
        successor = self.base.model_copy(update={
            "param_id": "next",
            "effective_from": date(2027, 1, 1),
            "effective_to": date(2028, 1, 1),
        })
        report = self.report([self.base, successor])
        self.assertEqual([p.status for p in report.parameters], ["ACTIVE", "SCHEDULED_FUTURE"])

    def test_unverified_successor_does_not_hide_warning(self) -> None:
        successor = self.base.model_copy(update={
            "param_id": "next",
            "effective_from": date(2027, 1, 1),
            "effective_to": None,
            "quote_sha256": "0" * 64,
        })
        report = self.report([self.base, successor])
        self.assertEqual(report.counts,
                         {"EXPIRING_SOON_NO_SUCCESSOR": 1, "UNVERIFIED": 1})

    def test_end_is_exclusive_and_historical_rows_are_not_false_expiries(self) -> None:
        successor = self.base.model_copy(update={
            "param_id": "next", "effective_from": date(2027, 1, 1), "effective_to": None
        })
        report = self.report([self.base, successor], date(2027, 1, 1))
        self.assertEqual(report.counts, {"HISTORICAL": 1, "ACTIVE": 1})
        self.assertEqual(self.report([self.base], date(2027, 1, 1)).parameters[0].status,
                         "EXPIRED_NO_SUCCESSOR")

    def test_all_stored_parameter_windows_are_included(self) -> None:
        report = audit_parameter_windows(self.repo, date(2026, 12, 1))
        self.assertEqual(len(report.parameters), len(self.repo.list_parameter_versions()))
        self.assertEqual(sum(report.counts.values()), len(report.parameters))

    def test_offline_check_never_contacts_network(self) -> None:
        client = OfficialApiFixture(None)
        report = self.sources(client, live=False)
        self.assertEqual(client.requests, [])
        self.assertEqual(report.live_api_status, "NOT_REQUESTED")
        self.assertEqual(report.findings[0].status, "NOT_CHECKED")

    def test_api_failure_is_not_current(self) -> None:
        report = self.sources(OfficialApiFixture(None))
        self.assertEqual(report.live_api_status, "OFFLINE_SKIPPED")
        self.assertEqual(report.findings[0].status, "UNAVAILABLE")
        self.assertTrue(report.parameter_windows.parameters)

    def test_new_title_amendment_requires_review_not_rule_change(self) -> None:
        report = self.sources(OfficialApiFixture({"titles": [{
            "number": 7, "latest_amended_on": "2026-11-10", "up_to_date_as_of": "2026-11-30"
        }]}))
        self.assertEqual(report.findings[0].status, "REVIEW_REQUIRED")
        self.assertIn("Title-level", report.findings[0].detail)
        self.assertEqual(self.base.checked_date, date(2026, 11, 1))

    def test_api_coverage_older_than_verification_does_not_claim_currency(self) -> None:
        report = self.sources(OfficialApiFixture({"titles": [{
            "number": 7, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-10-31"
        }]}))
        self.assertEqual(report.live_api_status, "PARTIAL")
        self.assertEqual(report.findings[0].status, "UNAVAILABLE")

    def test_missing_title_or_malformed_api_data_is_unavailable(self) -> None:
        report = self.sources(OfficialApiFixture({"titles": "wrong format"}))
        self.assertEqual(report.findings[0].status, "UNAVAILABLE")

    def test_arbitrary_urls_are_rejected_before_network(self) -> None:
        for url in ("http://www.ecfr.gov/api", "https://127.0.0.1/", "https://www.ecfr.gov:443/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                UrllibRegulatoryHttpAdapter().get_json(url)

    def test_federal_register_corrections_and_unmonitored_sources_are_explicit(self) -> None:
        parameter = self.base.model_copy(update={
            "citation": "Federal Register notice",
            "source_url": "https://www.federalregister.gov/documents/2026/10/01/2026-12345/title",
        })
        untracked = self.base.model_copy(update={
            "param_id": "untracked", "citation": "State manual", "source_url": "https://www.pa.gov/"
        })
        api = OfficialApiFixture({
            "publication_date": "2026-10-01",
            "corrections": [{"publication_date": "2026-11-20"}],
        })
        records = [parameter, untracked]
        with patch.object(self.repo, "list_parameter_versions", return_value=records):
            report = check_regulatory_sources(
                self.repo, date(2026, 12, 1), live=True, http=api
            )
        self.assertEqual(report.findings[0].status, "REVIEW_REQUIRED")
        self.assertEqual(report.unmonitored_parameter_ids, ["untracked"])
        self.assertEqual(len(api.requests), 1)

    def test_mcp_monitor_tools_invoke_shared_service(self) -> None:
        svc = PolicyService(self.repo, settings=PolicySystemSettings())
        with patch(
            "policy_system.mcp_tools.create_mcp_server",
            side_effect=lambda name, instructions: JsonRpcMCPServer(name, instructions),
        ):
            _, server = create_app_and_mcp(lambda: svc)
        report = server.call_tool_payload(
            "audit_parameter_windows", {"as_of_date": "2026-12-01", "warn_days": 60}
        )["structuredContent"]
        self.assertEqual(report["as_of_date"], "2026-12-01")
        report = server.call_tool_payload(
            "check_regulatory_sources", {"live": False}
        )["structuredContent"]
        self.assertEqual(report["live_api_status"], "NOT_REQUESTED")

    def test_rest_routes_validate_inputs_and_live_requests_need_auth(self) -> None:
        svc = PolicyService(self.repo, settings=PolicySystemSettings())
        app, _ = create_app_and_mcp(lambda: svc)
        with TestClient(app) as client:
            response = client.get("/api/v1/staleness/windows?as_of_date=2026-12-01")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["as_of_date"], "2026-12-01")
            self.assertEqual(client.get("/api/v1/staleness/windows?warn_days=-1").status_code, 422)
            invalid = client.get("/api/v1/staleness/windows?as_of_date=bad")
            self.assertEqual(invalid.status_code, 422)
            response = client.get("/api/v1/staleness/sources")
            self.assertEqual(response.json()["live_api_status"], "NOT_REQUESTED")
            self.assertIn(client.post("/api/v1/staleness/sources").status_code, (401, 503))

    def test_cli_offline_returns_two_and_valid_json(self) -> None:
        output = io.StringIO()
        with patch("policy_system.main.build_repository", return_value=(self.repo, "test")):
            with redirect_stdout(output):
                code = main(["check-sources", "--offline", "--as-of", "2026-12-01"])
        self.assertEqual(code, 2)
        self.assertIn('"live_api_status": "NOT_REQUESTED"', output.getvalue())


if __name__ == "__main__":
    unittest.main()
