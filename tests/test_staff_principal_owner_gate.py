"""The stand-in staff sign-in: a verified token becomes a staff member; only the Owner publishes."""

from __future__ import annotations

import time

from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.security.authentication import (
    OIDCTokenVerifier,
    export_ec_p256_public_jwk,
    sign_oidc_jwt,
)
from policy_system.security.staff_principal import StaffPrincipal, can_publish_policy

OWNER_AGENCY = "org_owneragency"


def signed_token(private_key: ec.EllipticCurvePrivateKey, role: str, aal: str) -> str:
    now = int(time.time())
    return sign_oidc_jwt(
        {
            "iss": "https://idp.policy-system.gov",
            "sub": f"{role}-person",
            "aud": "tax-benefits-policy-system",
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


def test_owner_needs_aal3_and_the_owner_organization(monkeypatch):
    monkeypatch.delenv("PLATFORM_OWNER_ORGANIZATION_ID", raising=False)
    aal3_owner = StaffPrincipal("owner", "owner", OWNER_AGENCY, aal_level="AAL3")
    assert not can_publish_policy(aal3_owner)
    monkeypatch.setenv("PLATFORM_OWNER_ORGANIZATION_ID", OWNER_AGENCY)
    assert can_publish_policy(aal3_owner)
    assert not can_publish_policy(
        StaffPrincipal("owner", "owner", OWNER_AGENCY, aal_level="AAL2")
    )
    assert not can_publish_policy(StaffPrincipal("owner", "owner", "other-agency", aal_level="AAL3"))
    assert not can_publish_policy(StaffPrincipal("reviewer", "reviewer", OWNER_AGENCY))


def test_verified_platform_admin_token_at_aal3_reaches_owner_routes(monkeypatch):
    monkeypatch.setenv("PLATFORM_OWNER_ORGANIZATION_ID", OWNER_AGENCY)
    private_key = ec.generate_private_key(ec.SECP256R1())
    verifier = OIDCTokenVerifier(
        jwks_keys=[export_ec_p256_public_jwk(private_key.public_key(), "staff-test-key")],
    )
    service = PolicyService(SeedSqlMemoryRepository(), oidc_verifier=verifier)
    app, _ = create_app_and_mcp(lambda: service)
    path = "/api/v1/studio/axiom-corpus/storage"
    with TestClient(app) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer not-a-token"}).status_code == 401
        worker = signed_token(private_key, "eligibility_worker", "AAL2")
        assert client.get(path, headers={"Authorization": f"Bearer {worker}"}).status_code == 403
        owner = signed_token(private_key, "platform_admin", "AAL3")
        response = client.get(path, headers={"Authorization": f"Bearer {owner}"})
        assert response.status_code == 200, response.text
        assert response.json()["expected_records"] == 3047
        assert response.headers["cache-control"] == "no-store, private"
