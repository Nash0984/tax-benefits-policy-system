"""Sign-in for the remote MCP endpoint (streamable HTTP at /mcp).

Ported from GitHub main's mcp_auth.py. Remote MCP stays off until POLICY_SYSTEM_MCP_RESOURCE_URL
names the exact public HTTPS /mcp address; then every request needs an Auth0 OAuth access token
issued for that address with the policy:use scope. The local stdio server needs no token.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import jwt
from jwt import PyJWKClient
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl

MCP_RESOURCE_URL_ENV = "POLICY_SYSTEM_MCP_RESOURCE_URL"
MCP_REQUIRED_SCOPE = "policy:use"


@dataclass(frozen=True)
class MCPHTTPConfig:
    """Explicit production URL and Auth0 issuer required to expose remote MCP."""

    resource_url: str
    issuer_url: str
    token_verifier: TokenVerifier | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        _validate_https_url(self.resource_url, required_path="/mcp")
        _validate_https_url(self.issuer_url)

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            issuer_url=AnyHttpUrl(self.issuer_url.rstrip("/")),
            resource_server_url=AnyHttpUrl(self.resource_url),
            required_scopes=[MCP_REQUIRED_SCOPE],
            validate_token_resource=True,
        )

    def verifier(self) -> TokenVerifier:
        return self.token_verifier or Auth0OAuthTokenVerifier(
            issuer_url=self.issuer_url,
            resource_url=self.resource_url,
        )

    def transport_security(self) -> TransportSecuritySettings:
        parts = urlsplit(self.resource_url)
        authority = parts.netloc.lower()
        origin = f"{parts.scheme}://{authority}"
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[authority],
            allowed_origins=[origin],
        )


def load_mcp_http_config() -> MCPHTTPConfig | None:
    """Enables HTTP only when its exact public endpoint is explicitly configured."""
    resource_url = os.environ.get(MCP_RESOURCE_URL_ENV, "").strip()
    if not resource_url:
        return None
    domain = os.environ.get("AUTH0_DOMAIN", "").strip()
    if not domain:
        raise RuntimeError(
            f"AUTH0_DOMAIN is required when {MCP_RESOURCE_URL_ENV} enables remote MCP."
        )
    issuer_url = f"https://{domain}/"
    return MCPHTTPConfig(resource_url=resource_url, issuer_url=issuer_url)


class Auth0OAuthTokenVerifier(TokenVerifier):
    """Verifies Auth0 OAuth JWTs for this MCP resource without storing token data."""

    def __init__(
        self,
        issuer_url: str,
        resource_url: str,
        jwks_client: PyJWKClient | None = None,
    ) -> None:
        self.issuer_url = issuer_url.rstrip("/") + "/"
        self.resource_url = resource_url
        self.jwks_client = jwks_client or PyJWKClient(
            f"{self.issuer_url}.well-known/jwks.json",
            cache_keys=True,
            timeout=5,
            lifespan=3600,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token or len(token) > 16_384:
            return None
        try:
            signing_key = self.jwks_client.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                issuer=self.issuer_url,
                audience=self.resource_url,
                options={"require": ["exp", "iss", "sub", "aud"]},
            )
        except jwt.PyJWTError:
            return None

        subject = claims.get("sub")
        client_id = claims.get("client_id") or claims.get("azp")
        raw_scope = claims.get("scope")
        scopes = (
            raw_scope.split()
            if isinstance(raw_scope, str)
            else [scope for scope in raw_scope if isinstance(scope, str)]
            if isinstance(raw_scope, list)
            else []
        )
        expires_at = claims.get("exp")
        if (
            not isinstance(subject, str)
            or not subject
            or not isinstance(client_id, str)
            or not client_id
            or not isinstance(expires_at, int)
        ):
            return None

        return AccessToken(
            token=token,
            client_id=client_id,
            scopes=scopes,
            expires_at=expires_at,
            resource=self.resource_url,
            subject=subject,
            claims={"iss": self.issuer_url},
        )


def _validate_https_url(value: str, required_path: str | None = None) -> None:
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("MCP URLs must use a valid port.") from exc
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or (required_path is not None and parts.path != required_path)
        or (required_path is None and parts.path not in ("", "/"))
        or (port is not None and not 1 <= port <= 65535)
    ):
        expected = "the exact HTTPS /mcp endpoint" if required_path else "an HTTPS issuer origin"
        raise ValueError(f"Remote MCP requires {expected} without credentials, query, or fragment.")
