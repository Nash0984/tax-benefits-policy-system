"""Read-only source report, administrator-only live check, and quote checks in window audits.

Ported from GitHub main's tests/test_policy_staleness.py and staleness.py: the public GET sends
nothing to eCFR or the Federal Register; the live check is a POST for an administrator.
"""

from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.decide_eligibility.rules.staleness import audit_sql_parameter_windows
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()


class StalenessScopeTests(unittest.TestCase):
    def test_get_sources_sends_no_outside_request(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        with patch(
            "policy_system.decide_eligibility.rules.staleness.UrllibRegulatoryHttpAdapter",
            side_effect=AssertionError("The read-only report must not call eCFR."),
        ), TestClient(app) as client:
            response = client.get("/api/v1/staleness/sources")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["live_api_status"], "NOT_REQUESTED")
        self.assertEqual(body["as_of_date"], today_in().isoformat())

    def test_live_check_needs_a_signed_in_administrator(self) -> None:
        app, _ = create_app_and_mcp(lambda: PolicyService(REPO))
        with patch(
            "policy_system.decide_eligibility.rules.staleness.UrllibRegulatoryHttpAdapter",
            side_effect=AssertionError("An anonymous request must not reach eCFR."),
        ), TestClient(app) as client:
            response = client.post("/api/v1/staleness/sources")
        self.assertEqual(response.status_code, 503, response.text)

    def test_window_audit_lists_rows_whose_quote_fails(self) -> None:
        clean = audit_sql_parameter_windows(REPO, date(2026, 12, 1))
        self.assertEqual(clean.unverified_count, 0)
        tampered = SeedSqlMemoryRepository()
        index = next(i for i, row in enumerate(tampered.parameters) if row[4] is None)
        record, *rest = tampered.parameters[index]
        tampered.parameters[index] = (record.model_copy(update={"value_int": 1}), *rest)
        report = audit_sql_parameter_windows(tampered, date(2026, 12, 1))
        self.assertEqual(report.unverified_count, 1)
        self.assertEqual(report.unverified[0].status, "UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
