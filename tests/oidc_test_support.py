"""Shared fixture for tests that sign in staff with a locally signed OIDC identity provider."""

from __future__ import annotations

import os
import unittest
from dataclasses import dataclass
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from policy_system.connect_software.http_api import PolicyService
from policy_system.sign_in_and_access.authentication import (
    OIDCTokenVerifier,
    export_ec_p256_public_jwk,
    export_rsa_public_jwk,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

ISSUER = "https://idp.policy-system.gov"
AUDIENCE = "tax-benefits-policy-system"


@dataclass(frozen=True)
class OidcTestRuntime:
    repo: SeedSqlMemoryRepository
    rsa_priv: RSAPrivateKey
    ec_priv: EllipticCurvePrivateKey
    oidc: OIDCTokenVerifier
    svc: PolicyService


def install_oidc_test_runtime(case: unittest.TestCase) -> OidcTestRuntime:
    """Sets the sign-in environment, a test key pair and the token verifier for one test case.

    The environment and the verifier patch are undone when the test case finishes.
    """
    env = patch.dict(
        os.environ,
        {
            "OIDC_ISSUER_URL": ISSUER,
            "OIDC_CLIENT_ID": "unit-client",
            "OIDC_CLIENT_SECRET": "unit-client-secret",
            "SESSION_SECRET": "test-session-secret-not-for-deployment",
            "APP_BASE_URL": "https://testserver",
            "OIDC_AUDIENCE": AUDIENCE,
            "PLATFORM_OWNER_ORGANIZATION_ID": "pa_dhs",
        },
    )
    env.start()
    case.addCleanup(env.stop)
    repo = SeedSqlMemoryRepository()
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ec_priv = ec.generate_private_key(ec.SECP256R1())
    oidc = OIDCTokenVerifier(
        expected_issuer=ISSUER,
        expected_audience=AUDIENCE,
        jwks_keys=[
            export_rsa_public_jwk(rsa_priv.public_key(), kid="rsa-k1"),
            export_ec_p256_public_jwk(ec_priv.public_key(), kid="ec-k1"),
        ],
    )
    verifier_patch = patch("policy_system.work_a_case.staff_access._verifier", return_value=oidc)
    verifier_patch.start()
    case.addCleanup(verifier_patch.stop)
    return OidcTestRuntime(repo, rsa_priv, ec_priv, oidc, PolicyService(repo))
