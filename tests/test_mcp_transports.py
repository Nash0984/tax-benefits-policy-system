"""Remote MCP sign-in, streamable HTTP and stdio with the official MCP SDK 2.x client.

Ported from GitHub main's tests/test_mcp_transports.py. Tokens are verified by a stub; no request
leaves the machine.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.client._transport import TransportStreams
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken, TokenVerifier
from pytest import MonkeyPatch

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.connect_software.mcp_sign_in import (
    MCP_RESOURCE_URL_ENV,
    MCPHTTPConfig,
    OIDCOAuthTokenVerifier,
    load_mcp_http_config,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

ROOT = Path(__file__).resolve().parents[1]
RESOURCE_URL = "https://testserver/mcp"
ISSUER_URL = "https://identity.example.test/realms/staff"


class FakeAccessTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        if token not in {"valid", "no-scope"}:
            return None
        return AccessToken(
            token=token,
            client_id="test-client",
            scopes=[] if token == "no-scope" else ["policy:use"],
            expires_at=int(time.time()) + 600,
            resource=RESOURCE_URL,
            subject="test-user",
        )


def _asgi_stream_transport(
    app: FastAPI,
    endpoint: str,
    token: str,
) -> AbstractAsyncContextManager[TransportStreams]:
    @asynccontextmanager
    async def connect() -> AsyncIterator[TransportStreams]:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="https://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            async with streamable_http_client(
                endpoint,
                http_client=client,
                terminate_on_close=False,
            ) as streams:
                yield streams

    return connect()


def test_remote_mcp_is_disabled_until_its_public_resource_is_configured(
    monkeypatch: MonkeyPatch,
) -> None:
    monkeypatch.delenv(MCP_RESOURCE_URL_ENV, raising=False)
    monkeypatch.setenv("OIDC_ISSUER_URL", ISSUER_URL)
    assert load_mcp_http_config() is None

    monkeypatch.setenv(MCP_RESOURCE_URL_ENV, RESOURCE_URL)
    monkeypatch.delenv("OIDC_ISSUER_URL", raising=False)
    try:
        load_mcp_http_config()
    except RuntimeError as exc:
        assert "OIDC_ISSUER_URL is required" in str(exc)
    else:
        raise AssertionError("An endpoint without its issuer must fail closed.")


def test_remote_mcp_rejects_non_https_or_non_mcp_resource_urls() -> None:
    for resource_url in (
        "http://testserver/mcp",
        "https://testserver/other",
        "https://user@testserver/mcp",
        "https://testserver/mcp?debug=true",
    ):
        try:
            MCPHTTPConfig(resource_url, ISSUER_URL, FakeAccessTokenVerifier())
        except ValueError:
            continue
        raise AssertionError(f"Invalid remote MCP URL was accepted: {resource_url}")


def test_remote_resource_metadata_and_scope_checks() -> None:
    app, _ = create_app_and_mcp(
        lambda: PolicyService(SeedSqlMemoryRepository()),
        mcp_http_config=MCPHTTPConfig(
            RESOURCE_URL,
            ISSUER_URL,
            FakeAccessTokenVerifier(),
        ),
    )
    with TestClient(app, base_url="https://testserver") as client:
        metadata = client.get("/.well-known/oauth-protected-resource/mcp")
        assert metadata.status_code == 200
        assert metadata.json()["resource"] == RESOURCE_URL
        assert metadata.json()["scopes_supported"] == ["policy:use"]
        catalog = client.get("/api/v1/integration-catalog").json()
        assert catalog["mcp_transport"] == "stdio and streamable HTTP"
        assert catalog["mcp_http_endpoint"] == RESOURCE_URL
        assert len(catalog["mcp_tools"]) == 44

        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "server/discover",
            "params": {},
        }
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        assert client.post("/mcp", headers=headers, json=request).status_code == 401
        headers["Authorization"] = "Bearer no-scope"
        assert client.post("/mcp", headers=headers, json=request).status_code == 403
        headers["Authorization"] = "Bearer valid"
        headers["Origin"] = "https://attacker.example"
        assert client.post("/mcp", headers=headers, json=request).status_code == 403
        headers.pop("Origin")
        headers["Host"] = "attacker.example"
        assert client.post(
            "/mcp",
            headers=headers,
            json=request,
        ).status_code == 421


def test_oidc_oauth_verifier_checks_signature_issuer_and_resource() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()

    class StubJwksClient:
        def get_signing_key_from_jwt(self, token: str) -> SimpleNamespace:
            return SimpleNamespace(key=public_key)

    verifier = OIDCOAuthTokenVerifier(
        ISSUER_URL,
        RESOURCE_URL,
        jwks_client=StubJwksClient(),  # type: ignore[arg-type]
    )
    claims = {
        "iss": ISSUER_URL,
        "sub": "test-user",
        "client_id": "test-client",
        "aud": RESOURCE_URL,
        "scope": "policy:use",
        "exp": int(time.time()) + 600,
    }
    token = jwt.encode(claims, private_key, algorithm="RS256")
    verified = asyncio.run(verifier.verify_token(token))
    assert verified is not None
    assert verified.subject == "test-user"
    assert verified.scopes == ["policy:use"]
    assert verified.claims == {"iss": ISSUER_URL}

    wrong_audience = jwt.encode(
        {**claims, "aud": "https://other.example/mcp"},
        private_key,
        algorithm="RS256",
    )
    wrong_issuer = jwt.encode(
        {**claims, "iss": "https://other.example"},
        private_key,
        algorithm="RS256",
    )
    expired = jwt.encode(
        {**claims, "exp": int(time.time()) - 1},
        private_key,
        algorithm="RS256",
    )
    assert asyncio.run(verifier.verify_token(wrong_audience)) is None
    assert asyncio.run(verifier.verify_token(wrong_issuer)) is None
    assert asyncio.run(verifier.verify_token(expired)) is None
    assert asyncio.run(verifier.verify_token("not-a-jwt")) is None
    assert asyncio.run(verifier.verify_token("x" * 16_385)) is None


def test_official_mcp_client_uses_current_streamable_http_and_tools() -> None:
    repository = SeedSqlMemoryRepository()
    app, _ = create_app_and_mcp(
        lambda: PolicyService(repository),
        mcp_http_config=MCPHTTPConfig(
            RESOURCE_URL,
            ISSUER_URL,
            FakeAccessTokenVerifier(),
        ),
    )

    async def exercise_client() -> None:
        async with app.router.lifespan_context(app):
            async with Client(
                _asgi_stream_transport(app, RESOURCE_URL, "valid"),
                mode="2026-07-28",
            ) as client:
                tools = await client.list_tools()
                tool_by_name = {tool.name: tool for tool in tools.tools}
                names = set(tool_by_name)
                assert "search_living_policy_manual" in names
                assert "ask_grounded_policy_navigator" in names
                assert "prorate_initial_snap" in names
                assert "check_regulatory_sources" in names
                cliff_schema = tool_by_name["analyze_joint_benefit_cliffs"].input_schema
                payload_schema_name = (
                    cliff_schema["properties"]["payload"]["$ref"].split("/")[-1]
                )
                payload_schema = cliff_schema["$defs"][payload_schema_name]
                assert payload_schema["type"] == "object"
                assert "members" in payload_schema["properties"]
                templates = await client.list_resource_templates()
                assert any(
                    item.uri_template == "policy://manual/{jurisdiction}/{slug}"
                    for item in templates.resource_templates
                )
                chapter = await client.read_resource(
                    "policy://manual/phl/pa-snap-bbce-200"
                )
                assert "SNAP" in chapter.contents[0].text  # type: ignore[union-attr]

                result = await client.call_tool(
                    "ask_grounded_policy_navigator",
                    {
                        "payload": {
                            "message": "What are the SNAP income rules?",
                            "jurisdiction": "pa",
                        }
                    },
                )
                assert not result.is_error

                windows = await client.call_tool(
                    "audit_parameter_windows",
                    {"as_of_date": "2026-12-01", "warn_days": 60},
                )
                assert not windows.is_error
                windows_data = json.loads(windows.content[0].text)  # type: ignore[union-attr]
                assert windows_data["as_of_date"] == "2026-12-01"

                sources = await client.call_tool(
                    "check_regulatory_sources",
                    {"live": False},
                )
                assert not sources.is_error
                sources_data = json.loads(sources.content[0].text)  # type: ignore[union-attr]
                assert sources_data["live_api_status"] == "NOT_REQUESTED"

    asyncio.run(exercise_client())


def test_official_mcp_client_connects_over_stdio() -> None:
    existing_pythonpath = os.environ.get("PYTHONPATH", "")
    child_pythonpath = (
        f"{ROOT / 'src'}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else str(ROOT / "src")
    )
    child_environment = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": child_pythonpath,
        "PYTHONUNBUFFERED": "1",
        "HOME": "/tmp",
    }
    for env_key in ("LD_LIBRARY_PATH", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        if env_key in os.environ:
            child_environment[env_key] = os.environ[env_key]
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "policy_system", "mcp", "--seed-sql-dev"],
        env=child_environment,
        cwd=ROOT,
    )

    async def exercise_client() -> None:
        async with Client(server, mode="2026-07-28") as client:
            tools = await asyncio.wait_for(client.list_tools(), timeout=45)
            assert len(tools.tools) >= 13
            result = await asyncio.wait_for(
                client.call_tool(
                    "search_living_policy_manual",
                    {
                        "query": "SNAP",
                        "jurisdiction": "pa",
                        "audience": "public",
                    },
                ),
                timeout=20,
            )
            assert not result.is_error
            result_data = json.loads(result.content[0].text)  # type: ignore[union-attr]
            assert result_data["status"] == "VERIFIED"

    asyncio.run(exercise_client())
