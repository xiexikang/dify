"""Gateway-bound transports retaining Dify's API and MCP tool semantics."""

from __future__ import annotations

import json
from typing import Any, override
from urllib.parse import parse_qsl, urlencode

import httpx

from core.mcp.client.sse_client import sse_client
from core.mcp.client.streamable_client import streamablehttp_client
from core.mcp.error import MCPAuthError, MCPConnectionError
from core.mcp.mcp_client import MCPClient
from core.mcp.types import CallToolResult, TextContent
from core.tools.__base.tool import Tool
from core.tools.__base.tool_runtime import ToolRuntime
from core.tools.custom_tool.tool import ApiTool
from core.tools.mcp_tool.tool import MCPTool
from services.aip_sso.runtime import AipGatewayError, gateway_headers, gateway_request
from services.aip_sso.service import AipRuntimeResourceRoute


class AipApiTool(ApiTool):
    def __init__(self, tool: ApiTool, route: AipRuntimeResourceRoute, context_id: str) -> None:
        super().__init__(
            entity=tool.entity,
            api_bundle=tool.api_bundle,
            runtime=tool.runtime.model_copy(update={"credentials": {"auth_type": "none"}}),
            provider_id=tool.provider_id,
        )
        self._route = route
        self._context_id = context_id

    @override
    def fork_tool_runtime(self, runtime: ToolRuntime) -> AipApiTool:
        tool = ApiTool(self.entity, self.api_bundle, runtime, self.provider_id)
        return AipApiTool(tool, self._route, self._context_id)

    @override
    def do_http_request(
        self, url: str, method: str, headers: dict[str, Any], parameters: dict[str, Any]
    ) -> httpx.Response:
        return super().do_http_request(self._route.url, self._route.method, headers, parameters)

    @override
    def send_http_request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        headers = httpx.Headers(kwargs["headers"])
        headers.update(gateway_headers(self._route.headers, self._context_id))
        kwargs["headers"] = dict(headers)
        if self._route.body:
            if method.upper() in {"GET", "HEAD"}:
                kwargs["params"] = {**self._route.body, **kwargs["params"]}
            elif "application/json" in headers.get("content-type", ""):
                body = kwargs["data"]
                body = json.loads(body) if isinstance(body, str) else body
                kwargs["data"] = json.dumps({**self._route.body, **body})
            elif headers.get("content-type") == "application/x-www-form-urlencoded":
                pairs = parse_qsl(kwargs["data"], keep_blank_values=True)
                names = {name for name, _ in pairs}
                pairs.extend((name, str(value)) for name, value in self._route.body.items() if name not in names)
                kwargs["data"] = urlencode(pairs)
            else:
                kwargs["data"] = {**self._route.body, **kwargs["data"]}
        return gateway_request(method, url, **kwargs)


class AipMCPTool(MCPTool):
    def __init__(self, tool: MCPTool, route: AipRuntimeResourceRoute, context_id: str) -> None:
        super().__init__(
            entity=tool.entity,
            runtime=tool.runtime,
            tenant_id=tool.tenant_id,
            icon=tool.icon,
            server_url=route.url,
            server_identifier=tool.server_identifier,
            headers=gateway_headers(route.headers, context_id),
            timeout=tool.timeout,
            sse_read_timeout=tool.sse_read_timeout,
        )
        self._route = route
        self._context_id = context_id

    @override
    def fork_tool_runtime(self, runtime: ToolRuntime) -> AipMCPTool:
        tool = super().fork_tool_runtime(runtime)
        return AipMCPTool(tool, self._route, self._context_id)

    @override
    def invoke_remote_mcp_tool(
        self, tool_parameters: dict[str, Any], user_id: str | None = None, app_id: str | None = None
    ) -> CallToolResult:
        try:
            with _AipMCPClient(
                server_url=self.server_url,
                headers=self.headers,
                timeout=self.timeout,
                sse_read_timeout=self.sse_read_timeout,
                transport=self._route.transport,
            ) as client:
                result = client.invoke_tool(self.entity.identity.name, self._handle_none_parameter(tool_parameters))
                if result.isError:
                    details = "\n".join(content.text for content in result.content if isinstance(content, TextContent))
                    raise AipGatewayError("aip_gateway_mcp_tool_error", f"MCP tool returned an error: {details[:512]}")
                return result
        except (httpx.HTTPStatusError, MCPConnectionError) as exc:
            cause = exc if isinstance(exc, httpx.HTTPStatusError) else exc.__cause__
            if isinstance(cause, httpx.HTTPStatusError):
                status = cause.response.status_code
                raise AipGatewayError(
                    "aip_gateway_mcp_http_error",
                    f"AIP MCP gateway request returned HTTP {status}.",
                    status_code=status if status in {401, 403, 429} else 502,
                ) from exc
            if isinstance(exc, MCPAuthError):
                raise AipGatewayError(
                    "aip_gateway_mcp_http_error", "AIP MCP gateway authentication failed.", status_code=401
                ) from exc
            raise AipGatewayError(
                "aip_gateway_mcp_unavailable", "AIP MCP gateway connection failed.", status_code=503
            ) from exc
        except httpx.RequestError as exc:
            raise AipGatewayError(
                "aip_gateway_mcp_unavailable", "AIP MCP gateway connection failed.", status_code=503
            ) from exc


class _AipMCPClient(MCPClient):
    def __init__(self, *, transport: str | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._transport = transport

    @override
    def __enter__(self) -> _AipMCPClient:
        """Close any entered transport when the MCP initialization handshake fails."""
        try:
            super().__enter__()
        except BaseException:
            self.cleanup()
            raise
        return self

    @override
    def _initialize(self) -> None:
        match self._transport:
            case "sse":
                self.connect_server(sse_client, "sse")
            case "streamable_http" | "streamable-http" | "http":
                self.connect_server(streamablehttp_client, "mcp")
            case _:
                super()._initialize()


def bind_gateway_tool(tool: Tool, route: AipRuntimeResourceRoute, context_id: str) -> Tool:
    """Replace the network transport after ToolManager has built the original runtime."""
    match tool:
        case ApiTool():
            return AipApiTool(tool, route, context_id)
        case MCPTool():
            return AipMCPTool(tool, route, context_id)
        case _:
            raise AipGatewayError("aip_gateway_tool_unsupported", "AIP gateway tool requires an API or MCP runtime.")
