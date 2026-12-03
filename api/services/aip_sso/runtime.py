"""HTTP boundary shared by AIP-routed resource invocations."""

from __future__ import annotations

from typing import Any

import httpx

from core.helper import ssrf_proxy
from core.tools.errors import ToolSSRFError


class AipGatewayError(RuntimeError):
    """A transport or response failure from an actual gateway request."""

    def __init__(self, error_code: str, description: str, *, status_code: int = 502) -> None:
        self.error_code = error_code
        self.description = description
        self.status_code = status_code
        super().__init__(description)


def check_gateway_response(response: httpx.Response) -> None:
    """Keep the HTTP result explicit without inferring which proxy hop denied it."""
    if response.status_code >= 400:
        response.read()
        raise AipGatewayError(
            "aip_gateway_http_error",
            f"AIP gateway request returned HTTP {response.status_code}: {response.text[:512]}",
            status_code=response.status_code if response.status_code in {401, 403, 429} else 502,
        )


def gateway_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    """Dispatch once through Dify's SSRF owner and close failed streaming responses."""
    try:
        response = ssrf_proxy.make_request(method, url, max_retries=0, **kwargs)
    except (httpx.RequestError, ToolSSRFError) as exc:
        raise AipGatewayError(
            "aip_gateway_unavailable", "AIP resource gateway is unavailable.", status_code=503
        ) from exc
    try:
        check_gateway_response(response)
    except BaseException:
        response.close()
        raise
    return response


def gateway_headers(headers: dict[str, str], context_id: str) -> dict[str, str]:
    """Attach one stable conversation identifier while retaining server-issued credentials.

    The gateway may return a non-ASCII placeholder for chat-context-id. Remove it
    before HTTP header validation, then attach the trusted context identifier.
    """
    result = {key: value for key, value in headers.items() if key.lower() != "chat-context-id"}
    result["chat-context-id"] = context_id
    return result
