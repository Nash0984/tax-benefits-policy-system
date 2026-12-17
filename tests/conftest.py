from __future__ import annotations

import pytest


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
        "OIDC_ENFORCED_WORKSPACE_MFA_AAL",
        "APP_BASE_URL",
        "SESSION_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
