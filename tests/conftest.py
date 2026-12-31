from __future__ import annotations

from datetime import UTC, datetime

import pytest

from policy_system.decide_eligibility.rules import jurisdiction_calendar

# Noon Eastern time on the date the stored rules were last checked. Every test reads "today"
# from this moment, so no result changes with the date the suite runs.
FIXED_TEST_MOMENT = datetime(2026, 11, 29, 17, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def isolate_tests_from_live_oidc_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ordinary tests from using the project's live identity-provider settings."""
    for name in (
        "OIDC_ISSUER_URL",
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET",
        "OIDC_AUDIENCE",
        "OIDC_JWKS_URL",
        "PLATFORM_OWNER_ORGANIZATION_ID",
        "PLATFORM_OWNER_EMAIL",
        "OIDC_STAFF_ROLE_BINDINGS",
        "APP_BASE_URL",
        "SESSION_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def fix_todays_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read "today" in every jurisdiction from one fixed moment."""
    monkeypatch.setattr(jurisdiction_calendar, "_now", lambda: FIXED_TEST_MOMENT)
