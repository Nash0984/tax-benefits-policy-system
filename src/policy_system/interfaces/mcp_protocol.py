"""MCP server built on the official MCP Python SDK 2.x (MCPServer).

The application registers its tools and resources through `tool()` and `resource()` and keeps
the list of names it registered, which the integration catalog and tests read. The SDK handles
the protocol: stdio for local clients and, when configured, streamable HTTP behind OAuth.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

from policy_system import __version__

_ToolFn = TypeVar("_ToolFn", bound=Callable[..., Any])
_ResourceFn = TypeVar("_ResourceFn", bound=Callable[..., str])


class MCPServerProtocol(Protocol):
    """The MCP server surface used by registered policy tools."""

    def tool(self) -> Callable[[_ToolFn], _ToolFn]: ...

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]: ...

    def run(self) -> None: ...


class CataloguedMCPServer:
    """Records registered tool and resource names while the SDK server handles the protocol."""

    def __init__(self, server: MCPServer) -> None:
        self.sdk_server = server
        self.registered_tool_names: list[str] = []
        self.registered_resources: list[str] = []

    def tool(self) -> Callable[[_ToolFn], _ToolFn]:
        register = self.sdk_server.tool()

        def decorate(fn: _ToolFn) -> _ToolFn:
            decorated = register(fn)
            self.registered_tool_names.append(fn.__name__)
            return decorated

        return decorate

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]:
        register = self.sdk_server.resource(uri_template)

        def decorate(fn: _ResourceFn) -> _ResourceFn:
            decorated = register(fn)
            self.registered_resources.append(uri_template)
            return decorated

        return decorate

    def run(self) -> None:
        """Serves the MCP protocol over stdio."""
        self.sdk_server.run()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.sdk_server, name)


def create_mcp_server(
    name: str,
    instructions: str,
    *,
    auth: AuthSettings | None = None,
    token_verifier: TokenVerifier | None = None,
) -> CataloguedMCPServer:
    """Creates the SDK server, with OAuth resource-server checks when `auth` is given."""
    return CataloguedMCPServer(
        MCPServer(
            name=name,
            instructions=instructions,
            version=__version__,
            auth=auth,
            token_verifier=token_verifier,
        )
    )
