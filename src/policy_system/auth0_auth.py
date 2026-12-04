from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from auth0_fastapi.auth.auth_client import AuthClient
from auth0_fastapi.config import Auth0Config


@dataclass(frozen=True)
class Auth0Runtime:
    client: AuthClient
    domain: str
    issuer: str
    audience: str
    client_id: str
    owner_organization_id: str


def create_auth0_runtime() -> Auth0Runtime | None:
    domain = os.environ.get("AUTH0_DOMAIN", "").strip().lower()
    client_id = os.environ.get("AUTH0_CLIENT_ID", "").strip()
    client_secret = os.environ.get("AUTH0_CLIENT_SECRET", "").strip()
    session_secret = os.environ.get("SESSION_SECRET", "").strip()
    app_base_url = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
    audience = os.environ.get("AUTH0_AUDIENCE", "").strip()
    owner_organization_id = os.environ.get("AUTH0_OWNER_ORGANIZATION_ID", "").strip()
    if not all(
        (
            domain,
            client_id,
            client_secret,
            session_secret,
            app_base_url,
            audience,
            owner_organization_id,
        )
    ):
        return None

    if not re.fullmatch(r"[a-z0-9-]+\.us\.auth0\.com|[a-z0-9-]+\.auth0\.com", domain):
        raise ValueError("AUTH0_DOMAIN must be an Auth0 tenant domain.")
    if len(session_secret) < 32:
        raise ValueError("SESSION_SECRET must contain at least 32 characters.")
    parts = urlsplit(app_base_url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise ValueError("APP_BASE_URL must be the HTTPS origin of the published application.")
    audience_parts = urlsplit(audience)
    if (
        audience_parts.scheme != "https"
        or not audience_parts.hostname
        or audience_parts.username
        or audience_parts.password
        or audience_parts.query
        or audience_parts.fragment
    ):
        raise ValueError("AUTH0_AUDIENCE must be the HTTPS identifier of the application API.")

    issuer = f"https://{domain}/"
    config = Auth0Config(
        domain=domain,
        client_id=client_id,
        client_secret=client_secret,
        app_base_url=app_base_url,
        secret=session_secret,
        audience=audience,
        authorization_params={"scope": "openid profile email"},
    )
    return Auth0Runtime(
        client=AuthClient(config),
        domain=domain,
        issuer=issuer,
        audience=audience,
        client_id=client_id,
        owner_organization_id=owner_organization_id,
    )
