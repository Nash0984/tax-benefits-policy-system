from __future__ import annotations

import inspect
import json
import re
import sys
from collections.abc import Callable
from typing import Any, Protocol, TextIO, TypeVar, cast, get_type_hints

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

MCP_PROTOCOL_VERSION = "2024-11-05"


_ToolFn = TypeVar("_ToolFn", bound=Callable[..., Any])
_ResourceFn = TypeVar("_ResourceFn", bound=Callable[..., str])


class MCPServerProtocol(Protocol):
    """The MCP server surface this app uses, met by FastMCP and JsonRpcMCPServer."""

    def tool(self) -> Callable[[_ToolFn], _ToolFn]: ...

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]: ...

    def run(self) -> None: ...


class CataloguedMCPServerProtocol(MCPServerProtocol, Protocol):
    """MCP server plus the names registered through the application's decorators."""

    registered_tool_names: list[str]
    registered_resources: list[str]


class CataloguedMCPServer:
    """Collect the actual registered MCP names while delegating to the selected server."""

    def __init__(self, server: MCPServerProtocol) -> None:
        self._server = server
        self.registered_tool_names: list[str] = []
        self.registered_resources: list[str] = []

    def tool(self) -> Callable[[_ToolFn], _ToolFn]:
        register = self._server.tool()

        def decorate(fn: _ToolFn) -> _ToolFn:
            decorated = register(fn)
            self.registered_tool_names.append(fn.__name__)
            return decorated

        return decorate

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]:
        register = self._server.resource(uri_template)

        def decorate(fn: _ResourceFn) -> _ResourceFn:
            decorated = register(fn)
            self.registered_resources.append(uri_template)
            return decorated

        return decorate

    def run(self) -> None:
        self._server.run()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._server, name)


class RegisteredTool:
    def __init__(
        self,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        handler: Callable[..., Any],
        pydantic_param: tuple[str, type[BaseModel]] | None,
    ) -> None:
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self.handler = handler
        self.pydantic_param = pydantic_param


class RegisteredResourceTemplate:
    def __init__(
        self,
        uri_template: str,
        name: str,
        description: str,
        regex: re.Pattern[str],
        handler: Callable[..., str],
    ) -> None:
        self.uri_template = uri_template
        self.name = name
        self.description = description
        self.regex = regex
        self.handler = handler


def _model_json_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    schema_fn = getattr(model_cls, "model_json_schema", None)
    if callable(schema_fn):
        res = schema_fn()
        if isinstance(res, dict):
            return res
    legacy_fn = getattr(model_cls, "schema", None)
    if callable(legacy_fn):
        res_legacy = legacy_fn()
        if isinstance(res_legacy, dict):
            return res_legacy
    return {"type": "object"}


def _build_function_schema(
    fn: Callable[..., Any],
) -> tuple[dict[str, Any], tuple[str, type[BaseModel]] | None]:
    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except (NameError, TypeError):
        hints = fn.__annotations__
    params = list(sig.parameters.values())
    if len(params) == 1:
        p0 = params[0]
        ann0 = hints.get(p0.name)
        if isinstance(ann0, type) and issubclass(ann0, BaseModel):
            return (
                {
                    "type": "object",
                    "properties": {p0.name: _model_json_schema(ann0)},
                    "required": [p0.name],
                },
                (p0.name, ann0),
            )

    props: dict[str, Any] = {}
    required: list[str] = []
    for p in params:
        ann_str = str(hints.get(p.name, "string")).lower()
        if "int" in ann_str:
            jtype = "integer"
        elif "bool" in ann_str:
            jtype = "boolean"
        else:
            jtype = "string"
        props[p.name] = {"type": jtype}
        if p.default is inspect.Parameter.empty:
            required.append(p.name)
    return {"type": "object", "properties": props, "required": required}, None


class JsonRpcMCPServer:
    """
    Complete JSON-RPC 2.0 Model Context Protocol (MCP 2024-11-05) server supporting
    initialize, tools/list, tools/call, resources/list, resources/templates/list,
    and resources/read over stdio streams and direct programmatic dispatch.
    """

    def __init__(self, name: str, instructions: str = "") -> None:
        self.name = name
        self.instructions = instructions
        self._tools: dict[str, RegisteredTool] = {}
        self._resource_templates: list[RegisteredResourceTemplate] = []

    def tool(self) -> Callable[[_ToolFn], _ToolFn]:
        def decorator(fn: _ToolFn) -> _ToolFn:
            schema, pyd_param = _build_function_schema(fn)
            doc = (inspect.getdoc(fn) or fn.__name__).strip()
            self._tools[fn.__name__] = RegisteredTool(
                name=fn.__name__,
                description=doc,
                input_schema=schema,
                handler=fn,
                pydantic_param=pyd_param,
            )
            return fn

        return decorator

    def resource(self, uri_template: str) -> Callable[[_ResourceFn], _ResourceFn]:
        pattern_str = "^" + re.sub(r"\{([a-zA-Z0-9_]+)\}", r"(?P<\1>[^/]+)", uri_template) + "$"
        compiled = re.compile(pattern_str)

        def decorator(fn: _ResourceFn) -> _ResourceFn:
            doc = (inspect.getdoc(fn) or fn.__name__).strip()
            self._resource_templates.append(
                RegisteredResourceTemplate(
                    uri_template=uri_template,
                    name=fn.__name__,
                    description=doc,
                    regex=compiled,
                    handler=fn,
                )
            )
            return fn

        return decorator

    def list_tools_payload(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "inputSchema": t.input_schema,
            }
            for t in self._tools.values()
        ]

    def call_tool_payload(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in self._tools:
            raise KeyError(f"Unknown MCP tool: {name}")
        reg = self._tools[name]
        if reg.pydantic_param is not None:
            param_name, model_cls = reg.pydantic_param
            raw_obj = arguments.get(param_name, arguments)
            parsed = model_cls(**raw_obj) if isinstance(raw_obj, dict) else raw_obj
            out = reg.handler(**{param_name: parsed})
        else:
            out = reg.handler(**arguments)
        encoded = jsonable_encoder(out)
        return {
            "content": [{"type": "text", "text": json.dumps(encoded)}],
            "structuredContent": encoded if isinstance(encoded, dict) else {"result": encoded},
            "isError": False,
        }

    def read_resource_payload(self, uri: str) -> dict[str, Any]:
        for tmpl in self._resource_templates:
            match = tmpl.regex.match(uri)
            if match is not None:
                text = tmpl.handler(**match.groupdict())
                return {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/markdown",
                            "text": text,
                        }
                    ]
                }
        raise KeyError(f"No MCP resource matched URI: {uri}")

    def handle_jsonrpc_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = str(message.get("method", ""))
        req_id = message.get("id")
        params = message.get("params") or {}

        if method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: dict[str, Any] = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {"name": self.name, "version": "2.0.0"},
                    "instructions": self.instructions,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools_payload()}
            elif method == "tools/call":
                t_name = str(params.get("name", ""))
                t_args = params.get("arguments") or {}
                result = self.call_tool_payload(t_name, t_args)
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "resources/templates/list":
                result = {
                    "resourceTemplates": [
                        {
                            "uriTemplate": r.uri_template,
                            "name": r.name,
                            "description": r.description,
                            "mimeType": "text/markdown",
                        }
                        for r in self._resource_templates
                    ]
                }
            elif method == "resources/read":
                uri = str(params.get("uri", ""))
                result = self.read_resource_payload(uri)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": str(exc)},
            }

    def serve_streams(self, in_stream: TextIO, out_stream: TextIO) -> None:
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            msg = json.loads(line)
            resp = self.handle_jsonrpc_message(msg)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()

    def run(self) -> None:
        self.serve_streams(sys.stdin, sys.stdout)


def create_mcp_server(name: str, instructions: str) -> MCPServerProtocol:
    """
    Instantiates FastMCP from mcp>=1.2,<2 when installed, or the complete JSON-RPC 2.0
    JsonRpcMCPServer implementation when running in a standalone minimal environment.
    """
    try:
        from mcp.server.fastmcp import FastMCP

        return cast(MCPServerProtocol, FastMCP(name=name, instructions=instructions))
    except ImportError:
        return JsonRpcMCPServer(name=name, instructions=instructions)
