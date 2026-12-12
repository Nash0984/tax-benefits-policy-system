from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import OrderedDict
from typing import Any, Literal

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, utils
from pydantic import BaseModel, Field

AALLevel = Literal["AAL1", "AAL2", "AAL3"]
PKCEMethod = Literal["S256"]

# NIST SP 800-63B-4 & RBAC_MATRIX.md session lifetimes (seconds)
AAL1_MAX_SESSION_SECONDS = 24 * 3600
AAL2_STAFF_MAX_SESSION_SECONDS = 12 * 3600
AAL2_ADMIN_MAX_SESSION_SECONDS = 4 * 3600
AAL2_INACTIVITY_TIMEOUT_SECONDS = 3600  # 60 minutes max inactivity
AAL3_MAX_SESSION_SECONDS = 8 * 3600
AAL3_INACTIVITY_TIMEOUT_SECONDS = 15 * 60  # 15 minutes max inactivity

HARDWARE_AMR_VALUES: frozenset[str] = frozenset({"hwk", "fido2_hw", "piv", "webauthn_hw"})
PROHIBITED_AAL3_SYNC_AMR: frozenset[str] = frozenset({"passkey_synced", "sms", "otp_email"})


class PKCEChallengePair(BaseModel):
    """RFC 7636 PKCE S256 verifier and challenge pair."""

    code_verifier: str
    code_challenge: str
    code_challenge_method: PKCEMethod = "S256"


class OIDCPrincipal(BaseModel):
    """Cryptographically verified OpenID Connect Core 1.0 + NIST SP 800-63B Principal."""

    iss: str
    sub: str
    aud: str
    agency_id: str
    role_code: str
    aal_level: AALLevel
    amr: list[str] = Field(default_factory=list)
    irc_authorities: list[str] = Field(default_factory=list)
    auth_time: int
    iat: int
    exp: int
    nonce: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    rem = len(segment) % 4
    padded = segment + ("=" * (4 - rem if rem else 0))
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def generate_pkce_pair(length: int = 64) -> PKCEChallengePair:
    """Generates a 256-bit+ entropy RFC 7636 code_verifier (43..128 chars) and S256 challenge."""
    if length < 43 or length > 128:
        raise ValueError("RFC 7636 requires code_verifier length between 43 and 128 characters.")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    verifier = "".join(secrets.choice(alphabet) for _ in range(length))
    challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return PKCEChallengePair(
        code_verifier=verifier,
        code_challenge=challenge,
        code_challenge_method="S256",
    )


def verify_pkce_s256(code_verifier: str, expected_challenge: str, method: str = "S256") -> bool:
    """Enforces RFC 7636 Section 4.6 S256 verification and rejects 'plain' downgrades."""
    if method != "S256":
        raise PermissionError(f"PKCE downgrade rejected: method={method!r}; S256 is mandatory.")
    if not (43 <= len(code_verifier) <= 128):
        raise PermissionError("PKCE code_verifier length must be 43..128 ASCII characters.")
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
    if any(ch not in allowed for ch in code_verifier):
        raise PermissionError("PKCE code_verifier contains invalid RFC 7636 characters.")
    computed = _b64url_encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
    if not hmac.compare_digest(computed, expected_challenge):
        raise PermissionError("PKCE S256 code_verifier does not match authorization code_challenge.")
    return True


def export_rsa_public_jwk(pub_key: rsa.RSAPublicKey, kid: str) -> dict[str, Any]:
    nums = pub_key.public_numbers()
    n_bytes = nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")
    e_bytes = nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")
    return {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _b64url_encode(n_bytes),
        "e": _b64url_encode(e_bytes),
    }


def export_ec_p256_public_jwk(pub_key: ec.EllipticCurvePublicKey, kid: str) -> dict[str, Any]:
    nums = pub_key.public_numbers()
    x_bytes = nums.x.to_bytes(32, "big")
    y_bytes = nums.y.to_bytes(32, "big")
    return {
        "kty": "EC",
        "crv": "P-256",
        "use": "sig",
        "alg": "ES256",
        "kid": kid,
        "x": _b64url_encode(x_bytes),
        "y": _b64url_encode(y_bytes),
    }


def sign_oidc_jwt(
    claims: dict[str, Any],
    private_key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey,
    *,
    kid: str,
    alg: Literal["RS256", "ES256"] = "RS256",
) -> str:
    """Signs a standards-compliant JWS ID/Access token (RS256 or ES256) for tests and local OIDC."""
    header = {"alg": alg, "typ": "JWT", "kid": kid}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")

    if alg == "RS256":
        if not isinstance(private_key, rsa.RSAPrivateKey):
            raise TypeError("RS256 signing requires RSAPrivateKey.")
        sig = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    elif alg == "ES256":
        if not isinstance(private_key, ec.EllipticCurvePrivateKey):
            raise TypeError("ES256 signing requires EllipticCurvePrivateKey.")
        der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r_int, s_int = utils.decode_dss_signature(der_sig)
        sig = r_int.to_bytes(32, "big") + s_int.to_bytes(32, "big")
    else:
        raise ValueError(f"Unsupported JWS alg: {alg}")

    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


class OIDCTokenVerifier:
    """
    Verifies OpenID Connect Core 1.0 ID/Access tokens against a pinned JWKS keyset (RS256 / ES256),
    enforces nonce anti-replay, and validates NIST SP 800-63B-4 AAL1 / AAL2 / AAL3 assurance rules.
    """

    MAX_TRACKED_NONCES = 10_000

    def __init__(
        self,
        *,
        expected_issuer: str | None = None,
        expected_audience: str | None = None,
        jwks_keys: list[dict[str, Any]] | None = None,
        jwks_url: str | None = None,
        http_client: httpx.Client | None = None,
        jwks_cache_ttl_seconds: int = 300,
    ) -> None:
        self.expected_issuer = (
            expected_issuer
            or os.environ.get("OIDC_ISSUER_URL", "").strip()
            or "https://idp.policy-system.gov"
        )
        self.expected_audience = (
            expected_audience
            or os.environ.get("OIDC_AUDIENCE", "").strip()
            or "tax-benefits-policy-system"
        )
        resolved_jwks_url = (
            jwks_url
            if jwks_url is not None
            else (
                os.environ.get("OIDC_JWKS_URL", "").strip()
                or os.environ.get("CLERK_JWKS_URL", "").strip()
                or None
            )
        )
        self.jwks_url: str | None = resolved_jwks_url
        self._http_client = http_client
        self._jwks_ttl_s = max(10, jwks_cache_ttl_seconds)
        # None until the first successful key fetch, so "never fetched" needs no float comparison.
        self._last_jwks_fetch_monotonic: float | None = None
        self._jwks_by_kid: dict[str, dict[str, Any]] = {
            str(k["kid"]): dict(k) for k in (jwks_keys or []) if "kid" in k
        }
        self._consumed_nonces: OrderedDict[str, None] = OrderedDict()

    def register_jwk(self, jwk: dict[str, Any]) -> None:
        if "kid" not in jwk:
            raise ValueError("JWK must include a 'kid' identifier.")
        self._jwks_by_kid[str(jwk["kid"])] = dict(jwk)

    def unregister_jwk(self, kid: str) -> None:
        self._jwks_by_kid.pop(kid, None)

    def has_jwk(self, kid: str) -> bool:
        return kid in self._jwks_by_kid

    def refresh_remote_jwks(self, *, force: bool = False) -> int:
        if not self.jwks_url:
            return 0
        now_m = time.monotonic()
        last_fetch = self._last_jwks_fetch_monotonic
        if not force and last_fetch is not None and (now_m - last_fetch) < 10.0:
            return 0
        client = self._http_client or httpx.Client(timeout=5.0)
        close_after = self._http_client is None
        try:
            resp = client.get(self.jwks_url)
            if resp.status_code != 200:
                raise PermissionError(f"OIDC JWKS discovery returned HTTP {resp.status_code}.")
            payload = resp.json()
        except PermissionError:
            raise
        except Exception as exc:
            raise PermissionError(f"OIDC JWKS discovery failed: {exc}") from exc
        finally:
            if close_after:
                client.close()

        keys = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(keys, list):
            raise PermissionError("Malformed OIDC JWKS document: missing 'keys' array.")
        loaded = 0
        for item in keys:
            if isinstance(item, dict) and "kid" in item and item.get("kty") in {"RSA", "EC"}:
                self._jwks_by_kid[str(item["kid"])] = dict(item)
                loaded += 1
        self._last_jwks_fetch_monotonic = now_m
        return loaded

    def _verify_signature(self, header: dict[str, Any], signing_input: bytes, sig: bytes) -> None:
        alg = header.get("alg")
        kid = str(header.get("kid", ""))
        if alg not in {"RS256", "ES256"}:
            raise PermissionError(f"Disallowed JWT alg {alg!r}; only RS256 and ES256 are accepted.")
        if kid == WalkthroughSessionSigner.KID and os.environ.get("POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH", "").strip() != "1":
            self.unregister_jwk(WalkthroughSessionSigner.KID)
            raise PermissionError("Walkthrough session tokens are disabled in this environment.")
        now_m = time.monotonic()
        last_fetch = self._last_jwks_fetch_monotonic
        ttl_expired = (
            self.jwks_url is not None
            and last_fetch is not None
            and (now_m - last_fetch) >= self._jwks_ttl_s
        )
        if (kid not in self._jwks_by_kid or ttl_expired) and self.jwks_url:
            self.refresh_remote_jwks(force=(last_fetch is None))
        if kid not in self._jwks_by_kid:
            raise PermissionError(f"Unknown JWKS key ID kid={kid!r}.")
        jwk = self._jwks_by_kid[kid]

        try:
            if alg == "RS256":
                if jwk.get("kty") != "RSA":
                    raise PermissionError("JWK kty mismatch for RS256.")
                n_int = int.from_bytes(_b64url_decode(jwk["n"]), "big")
                e_int = int.from_bytes(_b64url_decode(jwk["e"]), "big")
                pub_rsa = rsa.RSAPublicNumbers(e_int, n_int).public_key()
                pub_rsa.verify(sig, signing_input, padding.PKCS1v15(), hashes.SHA256())
            else:
                if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256" or len(sig) != 64:
                    raise PermissionError("Invalid EC P-256 JWK or ES256 signature length.")
                x_int = int.from_bytes(_b64url_decode(jwk["x"]), "big")
                y_int = int.from_bytes(_b64url_decode(jwk["y"]), "big")
                pub_ec = ec.EllipticCurvePublicNumbers(x_int, y_int, ec.SECP256R1()).public_key()
                r_int = int.from_bytes(sig[:32], "big")
                s_int = int.from_bytes(sig[32:], "big")
                der_sig = utils.encode_dss_signature(r_int, s_int)
                pub_ec.verify(der_sig, signing_input, ec.ECDSA(hashes.SHA256()))
        except PermissionError:
            raise
        except Exception as exc:
            raise PermissionError(f"Cryptographic JWS signature verification failed: {exc}") from exc

    def verify_token(
        self,
        raw_jwt: str,
        *,
        now_epoch: int | None = None,
        last_activity_epoch: int | None = None,
        enforce_nonce_single_use: bool = False,
    ) -> OIDCPrincipal:
        parts = raw_jwt.strip().split(".")
        if len(parts) != 3:
            raise PermissionError("Malformed JWT: expected 3 dot-separated JWS segments.")
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        claims = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        sig = _b64url_decode(parts[2])
        self._verify_signature(header, f"{parts[0]}.{parts[1]}".encode("ascii"), sig)

        now = int(time.time()) if now_epoch is None else now_epoch
        if claims.get("iss") != self.expected_issuer:
            raise PermissionError(f"OIDC issuer mismatch: got {claims.get('iss')!r}.")
        aud_claim = claims.get("aud")
        aud_ok = (
            aud_claim == self.expected_audience
            or (isinstance(aud_claim, list) and self.expected_audience in aud_claim)
        )
        if not aud_ok:
            raise PermissionError(f"OIDC audience mismatch: got {aud_claim!r}.")

        exp = int(claims.get("exp", 0))
        iat = int(claims.get("iat", 0))
        auth_time = int(claims.get("auth_time", iat))
        if now >= exp:
            raise PermissionError("OIDC token is expired.")
        if iat > now + 60:
            raise PermissionError("OIDC token issued in the future (clock skew > 60s).")

        nonce = str(claims.get("nonce", "")).strip()
        if not nonce:
            raise PermissionError("OIDC token missing required 'nonce' claim.")
        if enforce_nonce_single_use:
            if nonce in self._consumed_nonces:
                raise PermissionError("OIDC nonce replay detected.")
            self._consumed_nonces[nonce] = None
            while len(self._consumed_nonces) > self.MAX_TRACKED_NONCES:
                self._consumed_nonces.popitem(last=False)

        acr_raw = str(claims.get("acr", "AAL1")).upper()
        if acr_raw not in {"AAL1", "AAL2", "AAL3"}:
            raise PermissionError(f"Unsupported NIST assurance level acr={acr_raw!r}.")
        aal: AALLevel = acr_raw  # type: ignore[assignment]
        amr_list = [str(x) for x in claims.get("amr", [])]
        role_code = str(claims.get("role_code", "applicant"))
        agency_id = str(claims.get("agency_id", "")).strip()
        if not agency_id:
            raise PermissionError("OIDC token missing required multi-agency 'agency_id' claim.")

        # Enforce NIST SP 800-63B-4 AAL factor & session duration gates
        session_age = max(0, now - auth_time)
        idle_age = 0 if last_activity_epoch is None else max(0, now - last_activity_epoch)

        if aal == "AAL2":
            if len(amr_list) < 2 and not (set(amr_list) & HARDWARE_AMR_VALUES):
                raise PermissionError(
                    "NIST AAL2 requires two distinct authentication factors or a phishing-resistant hardware key."
                )
            max_age = (
                AAL2_ADMIN_MAX_SESSION_SECONDS
                if role_code in {"program_admin", "agency_director", "platform_admin"}
                else AAL2_STAFF_MAX_SESSION_SECONDS
            )
            if session_age > max_age:
                raise PermissionError(f"AAL2 session age ({session_age}s) exceeds limit ({max_age}s).")
            if idle_age > AAL2_INACTIVITY_TIMEOUT_SECONDS:
                raise PermissionError("AAL2 inactivity timeout (60m) exceeded.")
        elif aal == "AAL3":
            if set(amr_list) & PROHIBITED_AAL3_SYNC_AMR:
                raise PermissionError(
                    "NIST SP 800-63B-4 prohibits syncable passkeys, SMS, or email OTP at AAL3."
                )
            if not (set(amr_list) & HARDWARE_AMR_VALUES):
                raise PermissionError(
                    "NIST SP 800-63B-4 AAL3 requires a hardware-backed non-exportable cryptographic key."
                )
            if session_age > AAL3_MAX_SESSION_SECONDS:
                raise PermissionError(
                    f"AAL3 hardware-key session age ({session_age}s) exceeds 8h maximum."
                )
            if idle_age > AAL3_INACTIVITY_TIMEOUT_SECONDS:
                raise PermissionError("AAL3 inactivity timeout (15m) exceeded.")
        else:
            if session_age > AAL1_MAX_SESSION_SECONDS:
                raise PermissionError("AAL1 session age exceeds 24h maximum.")

        return OIDCPrincipal(
            iss=str(claims["iss"]),
            sub=str(claims["sub"]),
            aud=self.expected_audience,
            agency_id=agency_id,
            role_code=role_code,
            aal_level=aal,
            amr=amr_list,
            irc_authorities=[str(a) for a in claims.get("irc_authorities", [])],
            auth_time=auth_time,
            iat=iat,
            exp=exp,
            nonce=nonce,
        )

    @staticmethod
    def build_cookie_header(session_token: str, max_age_seconds: int = 3600) -> dict[str, str]:
        return {
            "Set-Cookie": (
                f"policy_oidc_session={session_token}; Max-Age={max_age_seconds}; "
                "Path=/; HttpOnly; Secure; SameSite=Lax"
            ),
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
        }


class WalkthroughAccountProfile(BaseModel):
    """Agency-isolated synthetic-data walkthrough persona for live evaluation without real PII."""

    profile_id: str
    display_name: str
    agency_id: str
    agency_label: str
    default_jurisdiction: str
    role_code: str
    aal_level: AALLevel = "AAL2"
    irc_authorities: list[str] = Field(default_factory=list)
    default_destination: str = "/staff"
    summary: str


WALKTHROUGH_ACCOUNT_PROFILES: tuple[WalkthroughAccountProfile, ...] = (
    WalkthroughAccountProfile(
        profile_id="pa_caseworker",
        display_name="Philadelphia County Caseworker (Synthetic Data)",
        agency_id="pa-dhs-cao-phl",
        agency_label="PA DHS - Philadelphia County Assistance Office",
        default_jurisdiction="phl",
        role_code="eligibility_worker",
        aal_level="AAL2",
        default_destination="/staff",
        summary="Review held documents, run pre-issuance SNAP QC checks, and inspect PA/PHL household determinations.",
    ),
    WalkthroughAccountProfile(
        profile_id="tx_renewal_specialist",
        display_name="Texas Medicaid & SNAP Renewal Specialist (Synthetic Data)",
        agency_id="tx-hhsc-renewals",
        agency_label="Texas HHSC - Eligibility & Renewal Operations",
        default_jurisdiction="tx",
        role_code="case_specialist",
        aal_level="AAL2",
        default_destination="/staff",
        summary="Run individual-level MAGI and Non-MAGI ABD ex parte renewals, AVS checks, and Grade-6 bilingual notices.",
    ),
    WalkthroughAccountProfile(
        profile_id="vita_quality_reviewer",
        display_name="VITA Site Quality Reviewer (Sec. 7216 Bridge)",
        agency_id="phl-vita-coalition",
        agency_label="Philadelphia VITA & Tax-to-Benefits Coalition",
        default_jurisdiction="phl",
        role_code="vita_quality_reviewer",
        aal_level="AAL2",
        irc_authorities=["7216_vita"],
        default_destination="/tax-consent",
        summary="Issue Rev. Proc. 2013-14 sec. 7216 tokens and bridge W-2 / Form 1040 intake into 40-program benefits screening.",
    ),
    WalkthroughAccountProfile(
        profile_id="partner_navigator",
        display_name="Community Partner Navigator (80-Hr Certifications)",
        agency_id="phl-community-works",
        agency_label="Community Workforce & Health Navigation Partner",
        default_jurisdiction="pa",
        role_code="community_navigator",
        aal_level="AAL2",
        default_destination="/partners",
        summary="Submit verified 80-hour work/training certifications and export non-submitting 61-portal application packets.",
    ),
)


class WalkthroughSessionSigner:
    """
    Issues standards-compliant RS256 OIDC JWT cookies for agency-isolated walkthrough accounts.
    Never registers its JWK in OIDCTokenVerifier unless POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH=1,
    and supports POLICY_WALKTHROUGH_RSA_PRIVATE_KEY_PEM for multi-replica demo consistency.
    """

    KID = "walkthrough-rs256-v1"

    def __init__(self, verifier: OIDCTokenVerifier) -> None:
        self._verifier = verifier
        pem_env = os.environ.get("POLICY_WALKTHROUGH_RSA_PRIVATE_KEY_PEM", "").strip()
        if pem_env:
            loaded_key = serialization.load_pem_private_key(
                pem_env.replace("\\n", "\n").encode("utf-8"),
                password=None,
            )
            if not isinstance(loaded_key, rsa.RSAPrivateKey):
                raise TypeError("POLICY_WALKTHROUGH_RSA_PRIVATE_KEY_PEM must be an RSA private key.")
            self._private_key = loaded_key
        else:
            self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self._jwk = export_rsa_public_jwk(self._private_key.public_key(), self.KID)
        if os.environ.get("POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH", "").strip() == "1":
            self._verifier.register_jwk(self._jwk)
        self._profiles = {p.profile_id: p for p in WALKTHROUGH_ACCOUNT_PROFILES}

    def sync_registration_with_env(self) -> bool:
        enabled = os.environ.get("POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH", "").strip() == "1"
        if enabled:
            self._verifier.register_jwk(self._jwk)
        else:
            self._verifier.unregister_jwk(self.KID)
        return enabled

    def list_profiles(self) -> list[WalkthroughAccountProfile]:
        return list(WALKTHROUGH_ACCOUNT_PROFILES)

    def get_profile(self, profile_id: str) -> WalkthroughAccountProfile | None:
        return self._profiles.get(profile_id)

    def issue_session_jwt(
        self,
        profile_id: str,
        *,
        ttl_seconds: int = 3600,
    ) -> tuple[str, WalkthroughAccountProfile]:
        if not self.sync_registration_with_env():
            raise PermissionError(
                "Walkthrough session signing is disabled unless POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH=1."
            )
        profile = self._profiles.get(profile_id)
        if profile is None:
            raise KeyError(f"Unknown walkthrough profile_id: {profile_id!r}")
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": self._verifier.expected_issuer,
            "sub": f"walkthrough:{profile.profile_id}",
            "aud": self._verifier.expected_audience,
            "agency_id": profile.agency_id,
            "role_code": profile.role_code,
            "acr": profile.aal_level,
            "aal_level": profile.aal_level,
            "amr": ["pwd", "totp"],
            "irc_authorities": list(profile.irc_authorities),
            "auth_time": now,
            "iat": now,
            "exp": now + ttl_seconds,
            "nonce": f"wt_{secrets.token_hex(12)}",
        }
        token = sign_oidc_jwt(claims, self._private_key, kid=self.KID, alg="RS256")
        return token, profile
