from __future__ import annotations

import inspect
from collections.abc import Callable
from functools import wraps
from typing import Any, Protocol, TypeVar, cast

from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

_ToolFn = TypeVar("_ToolFn", bound=Callable[..., Any])
_ResourceFn = TypeVar("_ResourceFn", bound=Callable[..., str])


class MCPServerProtocol(Protocol):
    """The MCP server surface used by registered policy tools."""

    def tool(self) -> Callable[[_ToolFn], _ToolFn]: ...

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]: ...

    def run(self) -> None: ...


class CataloguedMCPServerProtocol(MCPServerProtocol, Protocol):
    """MCP server plus the names registered through the application's decorators."""

    registered_tool_names: list[str]
    registered_resources: list[str]


class CataloguedMCPServer:
    """Collect registered tool names while delegating protocol handling to the SDK."""

    def __init__(self, server: MCPServerProtocol) -> None:
        self._server = server
        self.registered_tool_names: list[str] = []
        self.registered_resources: list[str] = []

    def tool(self) -> Callable[[_ToolFn], _ToolFn]:
        register = self._server.tool()

        def decorate(fn: _ToolFn) -> _ToolFn:
            decorated = register(_without_audit_writes(fn))
            self.registered_tool_names.append(fn.__name__)
            return decorated

        return decorate

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]:
        register = self._server.resource(uri_template)

        def decorate(fn: _ResourceFn) -> _ResourceFn:
            decorated = register(_without_audit_writes(fn))
            self.registered_resources.append(uri_template)
            return decorated

        return decorate

    def run(self) -> None:
        self._server.run()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._server, name)


def _without_audit_writes(fn: _ToolFn) -> _ToolFn:
    """Keep MCP request inputs and results out of the optional audit ledger."""
    from policy_system.settings import suppress_audit_logging

    if inspect.iscoroutinefunction(fn):

        @wraps(fn)
        async def invoke_async(*args: Any, **kwargs: Any) -> Any:
            with suppress_audit_logging():
                return await fn(*args, **kwargs)

        return cast(_ToolFn, invoke_async)

    @wraps(fn)
    def invoke_sync(*args: Any, **kwargs: Any) -> Any:
        with suppress_audit_logging():
            return fn(*args, **kwargs)

    return cast(_ToolFn, invoke_sync)


def create_mcp_server(
    name: str,
    instructions: str,
    *,
    auth: AuthSettings | None = None,
    token_verifier: TokenVerifier | None = None,
) -> MCPServerProtocol:
    """Creates the maintained MCP SDK server with optional resource-server auth."""
    return cast(
        MCPServerProtocol,
        MCPServer(
            name=name,
            instructions=instructions,
            version="2.0.0",
            auth=auth,
            token_verifier=token_verifier,
        ),
    )
