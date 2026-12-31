"""Runs the official MCP SDK client against the application's MCP server in memory."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from mcp.client.client import Client

from policy_system.connect_software.mcp_protocol import CataloguedMCPServer


@dataclass
class ToolCallResult:
    is_error: bool
    structured: dict[str, Any]
    text: str


def call_mcp_tool(mcp: CataloguedMCPServer, name: str, arguments: dict[str, Any]) -> ToolCallResult:
    async def run() -> ToolCallResult:
        async with Client(mcp.sdk_server) as client:
            result = await client.call_tool(name, arguments)
        text = "".join(getattr(item, "text", "") for item in result.content)
        structured = result.structured_content
        if structured is None and text.startswith("{"):
            structured = json.loads(text)
        return ToolCallResult(bool(result.is_error), dict(structured or {}), text)

    return asyncio.run(run())


def list_mcp_tool_names(mcp: CataloguedMCPServer) -> set[str]:
    async def run() -> set[str]:
        async with Client(mcp.sdk_server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    return asyncio.run(run())


def mcp_server_version(mcp: CataloguedMCPServer) -> str:
    async def run() -> str:
        async with Client(mcp.sdk_server) as client:
            info = client.server_info
            return str(info.version) if info is not None else ""

    return asyncio.run(run())
