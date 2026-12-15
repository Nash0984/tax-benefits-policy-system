from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolate_tests_from_live_auth0_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ordinary tests from using the Replit project's live Auth0 settings."""
    for name in (
        "AUTH0_DOMAIN",
        "AUTH0_CLIENT_ID",
        "AUTH0_AUDIENCE",
        "AUTH0_OWNER_ORGANIZATION_ID",
        "APP_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
