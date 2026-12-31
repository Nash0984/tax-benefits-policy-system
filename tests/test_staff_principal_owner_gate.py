"""The stand-in staff sign-in: a verified token becomes a staff member; only the Owner publishes."""

from __future__ import annotations

import time

from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.sign_in_and_access.authentication import (
    OIDCTokenVerifier,
    export_ec_p256_public_jwk,
    sign_oidc_jwt,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.staff_principal import StaffPrincipal, can_publish_policy

OWNER_AGENCY = "org_owneragency"


def signed_token(
    private_key: ec.EllipticCurvePrivateKey,
    role: str,
    aal: str,
    *,
    issuer: str = "https://identity.example.test/realms/staff",
    audience: str = "https://testserver/api",
) -> str:
    now = int(time.time())
    return sign_oidc_jwt(
        {
            "iss": issuer,
            "sub": f"{role}-person",
            "aud": audience,
            "agency_id": OWNER_AGENCY,
            "role_code": role,
            "acr": aal,
            "amr": ["pwd", "fido2_hw"],
            "irc_authorities": [],
            "auth_time": now - 10,
            "iat": now - 10,
            "exp": now + 1800,
            "nonce": f"staff-{role}-{time.time_ns()}",
        },
        private_key,
        kid="staff-test-key",
        alg="ES256",
    )


def test_owner_needs_mfa_and_the_owner_organization(monkeypatch):
    monkeypatch.delenv("PLATFORM_OWNER_ORGANIZATION_ID", raising=False)
    aal3_owner = StaffPrincipal("owner", "owner", OWNER_AGENCY, aal_level="AAL3")
    aal2_owner = StaffPrincipal("owner", "owner", OWNER_AGENCY, aal_level="AAL2")
    assert not can_publish_policy(aal3_owner)
    assert not can_publish_policy(aal2_owner)
    monkeypatch.setenv("PLATFORM_OWNER_ORGANIZATION_ID", OWNER_AGENCY)
    assert can_publish_policy(aal3_owner)
    assert can_publish_policy(aal2_owner)
    assert not can_publish_policy(
        StaffPrincipal("owner", "owner", OWNER_AGENCY, aal_level="AAL1")
    )
    assert not can_publish_policy(StaffPrincipal("owner", "owner", "other-agency", aal_level="AAL3"))
    assert not can_publish_policy(StaffPrincipal("reviewer", "reviewer", OWNER_AGENCY))


def test_verified_platform_admin_token_at_aal3_reaches_owner_routes(monkeypatch):
    issuer = "https://identity.example.test/realms/staff"
    audience = "https://testserver/api"
    monkeypatch.setenv("OIDC_ISSUER_URL", issuer)
    monkeypatch.setenv("OIDC_CLIENT_ID", "unit-client")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "unit-client-secret")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-not-for-deployment")
    monkeypatch.setenv("APP_BASE_URL", "https://testserver")
    monkeypatch.setenv("OIDC_AUDIENCE", audience)
    monkeypatch.setenv("PLATFORM_OWNER_ORGANIZATION_ID", OWNER_AGENCY)
    private_key = ec.generate_private_key(ec.SECP256R1())
    verifier = OIDCTokenVerifier(
        expected_issuer=issuer,
        expected_audience=audience,
        jwks_keys=[export_ec_p256_public_jwk(private_key.public_key(), "staff-test-key")],
    )
    monkeypatch.setattr("policy_system.work_a_case.staff_access._verifier", lambda *_args: verifier)
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    app.state.oidc_runtime._metadata = {
        "issuer": issuer,
        "jwks_uri": f"{issuer}/jwks.json",
    }
    path = "/api/v1/studio/axiom-corpus/storage"
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer not-a-token"}).status_code == 401
        worker = signed_token(private_key, "eligibility_worker", "AAL2", issuer=issuer, audience=audience)
        assert client.get(path, headers={"Authorization": f"Bearer {worker}"}).status_code == 403
        owner = signed_token(private_key, "platform_admin", "AAL3", issuer=issuer, audience=audience)
        response = client.get(path, headers={"Authorization": f"Bearer {owner}"})
        assert response.status_code == 200, response.text
        assert response.json()["expected_records"] == 3047
        assert response.headers["cache-control"] == "no-store, private"
