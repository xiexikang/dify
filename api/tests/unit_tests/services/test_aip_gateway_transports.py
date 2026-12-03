"""Exercise gateway transports against real HTTPX requests and protocol responses."""

import json
from collections.abc import Callable, Generator
from dataclasses import replace
from unittest.mock import MagicMock

import httpx
import pytest

from core.tools.__base.tool_runtime import ToolRuntime
from core.tools.custom_tool.tool import ApiTool
from core.tools.entities.common_entities import I18nObject
from core.tools.entities.tool_bundle import ApiToolBundle
from core.tools.entities.tool_entities import ToolEntity, ToolIdentity
from core.tools.mcp_tool.tool import MCPTool
from graphon.model_runtime.entities.message_entities import AssistantPromptMessage, UserPromptMessage
from services.aip_sso.llm import complete_gateway_llm, stream_gateway_llm
from services.aip_sso.native_models import AipNativeModelRouter
from services.aip_sso.runtime import AipGatewayError, gateway_headers
from services.aip_sso.service import AipRuntimeResourceInvocation, AipRuntimeResourceRoute
from services.aip_sso.tools import bind_gateway_tool
from services.entities.agent_llm_inner import AgentLLMInvokeTarget

ROUTE = AipRuntimeResourceRoute(
    23,
    "RES-23",
    "llm",
    "",
    "https://gateway.example/v1",
    "POST",
    {"Authorization": "Bearer gateway-application", "AccessToken": "oauth-user"},
    {"fixed": "value"},
    model_name="bound-model",
)
TARGET = AgentLLMInvokeTarget(
    provider="provider", model="model", prompt_messages=[{"role": "user", "content": "hello"}]
)
INVOCATION = AipRuntimeResourceInvocation(
    session_id="session",
    resource_type="knowledge",
    action="retrieve",
    resource_identity="dataset-1",
    provider="",
    model_name="",
    app_id="app",
    tenant_id="tenant",
    end_user_id="end-user",
    invocation_id="invocation",
    conversation_id="conversation",
    run_id="run",
    trace_id=None,
)


def test_gateway_headers_replace_non_ascii_context_placeholder():
    headers = gateway_headers(
        {
            "Authorization": "Bearer gateway-application",
            "chat-context-id": "上下文 ID（请替换为实际值）",
        },
        "conversation",
    )

    assert headers == {
        "Authorization": "Bearer gateway-application",
        "chat-context-id": "conversation",
    }


@pytest.fixture
def attach_transport(monkeypatch):
    clients: list[httpx.Client] = []

    def attach(handler: Callable[[httpx.Request], httpx.Response]) -> None:
        client = httpx.Client(transport=httpx.MockTransport(handler))
        clients.append(client)
        monkeypatch.setattr("core.helper.ssrf_proxy._get_ssrf_client", lambda *_args, **_kwargs: client)

    yield attach
    for client in clients:
        client.close()


def test_model_stream_preserves_reasoning_tool_arguments_usage_and_credentials(attach_transport):
    requests: list[httpx.Request] = []
    responses: list[httpx.Response] = []
    events = [
        {"choices": [{"index": 0, "delta": {"reasoning_content": "reason"}}]},
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "content": "answer",
                        "tool_calls": [
                            {"index": 0, "id": "call-1", "function": {"name": "lookup", "arguments": '{"q":'}}
                        ],
                    },
                }
            ]
        },
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"x"}'}}]}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}},
    ]
    body = "".join(f"data: {json.dumps({'model': 'bound-model', **event})}\n\n" for event in events)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        response = httpx.Response(200, text=body + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
        responses.append(response)
        return response

    attach_transport(handler)
    chunks = list(stream_gateway_llm(ROUTE, TARGET, context_id="conversation", user_id="end-user"))

    assert str(requests[0].url) == "https://gateway.example/v1/chat/completions"
    assert requests[0].headers["Authorization"] == "Bearer gateway-application"
    assert requests[0].headers["AccessToken"] == "oauth-user"
    assert requests[0].headers["chat-context-id"] == "conversation"
    assert json.loads(requests[0].content) == {
        "fixed": "value",
        "model": "bound-model",
        "messages": [{"role": "user", "content": "hello"}],
        "stream": True,
        "stream_options": {"include_usage": True},
        "user": "end-user",
        "chat_context_id": "conversation",
    }
    assert "".join(chunk.delta.message.content for chunk in chunks) == "<think>\nreason\n</think>\nanswer"
    assert chunks[2].delta.message.tool_calls[0].function.arguments == '{"q":"x"}'
    assert chunks[2].delta.message.tool_calls[0].id == "call-1"
    assert chunks[-1].delta.usage.total_tokens == 8
    assert responses[0].is_closed


@pytest.mark.parametrize("stream", [False, True])
def test_model_omits_empty_tool_calls_and_preserves_tool_history(attach_transport, stream):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "completion-1",
                "model": "bound-model",
                "choices": [{"index": 0, "message": {"content": "done"}}],
            },
        )

    attach_transport(handler)
    tool_calls = [{"id": "call-1", "type": "function", "function": {"name": "listPets", "arguments": '{"limit":3}'}}]
    prompts = [
        {"role": "user", "content": "hello"},
        AssistantPromptMessage(content="Previous answer").model_dump(mode="json"),
        {"role": "assistant", "content": None, "tool_calls": tool_calls},
        {"role": "tool", "content": "[]", "tool_call_id": "call-1"},
    ]
    target = TARGET.model_copy(update={"prompt_messages": prompts})
    if stream:
        list(stream_gateway_llm(ROUTE, target, context_id="conversation", user_id="end-user"))
    else:
        complete_gateway_llm(ROUTE, target, context_id="conversation", user_id="end-user")

    messages = json.loads(requests[0].content)["messages"]
    assert messages[1]["content"] == "Previous answer"
    assert "tool_calls" not in messages[1]
    assert messages[2] == {"role": "assistant", "content": None, "tool_calls": tool_calls}
    assert messages[3] == prompts[3]
    assert prompts[1]["tool_calls"] == []


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_gateway_http_status_is_preserved_without_inferring_denial_layer(attach_transport, status):
    responses: list[httpx.Response] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        response = httpx.Response(status, text="upstream response")
        responses.append(response)
        return response

    attach_transport(handler)
    with pytest.raises(AipGatewayError) as error:
        list(stream_gateway_llm(ROUTE, TARGET, context_id="conversation", user_id="end-user"))
    assert error.value.status_code == (status if status in {401, 403, 429} else 502)
    assert f"HTTP {status}" in error.value.description
    assert "upstream response" in error.value.description
    assert responses[0].is_closed


class _OpenStream(httpx.SyncByteStream):
    def __init__(self) -> None:
        self.closed = False

    def __iter__(self) -> Generator[bytes]:
        yield b'data: {"model":"m","choices":[{"index":0,"delta":{"content":"first"}}]}\n\n'
        yield b'data: {"model":"m","choices":[{"index":0,"delta":{"content":"second"}}]}\n\n'

    def close(self) -> None:
        self.closed = True


def test_closing_model_generator_closes_live_response(attach_transport):
    body = _OpenStream()
    attach_transport(lambda _request: httpx.Response(200, stream=body, headers={"content-type": "text/event-stream"}))
    stream = stream_gateway_llm(ROUTE, TARGET, context_id="conversation", user_id="end-user")
    assert next(stream).delta.message.content == "first"
    stream.close()
    assert body.closed


@pytest.mark.parametrize("payload", [{"error": {"message": "denied"}}, {"model": "m", "choices": "invalid"}])
def test_model_reports_error_or_invalid_payload_and_closes_response(attach_transport, payload):
    attach_transport(lambda _request: httpx.Response(200, json=payload))
    with pytest.raises(AipGatewayError):
        complete_gateway_llm(ROUTE, TARGET, context_id="conversation", user_id="end-user")


def test_native_router_preserves_embedding_type_indexes_and_usage(attach_transport):
    requests: list[httpx.Request] = []
    responses: list[httpx.Response] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        response = httpx.Response(
            200,
            json={
                "model": "bound-model",
                "data": [{"index": 1, "embedding": [0.2]}, {"index": 0, "embedding": [0.1]}],
                "usage": {"prompt_tokens": 7, "total_tokens": 7},
            },
        )
        responses.append(response)
        return response

    attach_transport(handler)
    sso = MagicMock()
    sso.route_resource_invocation.return_value = ROUTE
    router = AipNativeModelRouter(sso, INVOCATION)
    result = router("provider", "text-embedding", "embed", "invoke", {"texts": ["first", "second"]})

    assert result.embeddings == [[0.1], [0.2]]
    assert result.usage.tokens == 7
    assert requests[0].url.path == "/v1/embeddings"
    assert json.loads(requests[0].content)["input"] == ["first", "second"]
    invocation = sso.route_resource_invocation.call_args.args[0]
    assert invocation.model_type == "text-embedding"
    assert invocation.resource_type == "model"
    assert invocation.resource_identity == "provider/embed"
    assert responses[0].is_closed


def test_model_downloads_audio_with_real_response_and_closes_it(attach_transport):
    requests: list[httpx.Request] = []
    responses: list[httpx.Response] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == "media.example":
            response = httpx.Response(200, content=b"audio")
        else:
            response = httpx.Response(
                200,
                json={
                    "id": "completion",
                    "model": "bound-model",
                    "choices": [{"index": 0, "message": {"content": "done"}}],
                },
            )
        responses.append(response)
        return response

    attach_transport(handler)
    target = TARGET.model_copy(
        update={
            "prompt_messages": [
                {"role": "user", "content": [{"type": "audio", "url": "https://media.example/audio", "format": "wav"}]}
            ]
        }
    )
    complete_gateway_llm(ROUTE, target, context_id="conversation", user_id="end-user")
    assert json.loads(requests[1].content)["messages"][0]["content"] == [
        {"type": "input_audio", "input_audio": {"data": "YXVkaW8=", "format": "wav"}}
    ]
    assert all(response.is_closed for response in responses)


def test_native_router_returns_non_streaming_llm_and_original_messages(attach_transport):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "completion-1",
                "model": "bound-model",
                "choices": [{"index": 0, "message": {"content": "done", "reasoning_content": "reason"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            },
        )

    attach_transport(handler)
    sso = MagicMock()
    sso.route_resource_invocation.return_value = ROUTE
    prompts = [UserPromptMessage(content="hello")]
    result = AipNativeModelRouter(sso, INVOCATION)(
        "provider", "llm", "model", "invoke", {"prompt_messages": prompts, "stream": False}
    )

    assert result.message.content == "done"
    assert result.reasoning_content == "reason"
    assert result.prompt_messages == prompts
    assert result.usage.total_tokens == 3
    assert json.loads(requests[0].content)["stream"] is False


def test_native_router_rerank_filters_threshold_and_retains_failure(attach_transport):
    attach_transport(lambda _request: httpx.Response(200, json={"results": [{"index": 1, "relevance_score": 0.8}]}))
    sso = MagicMock()
    sso.route_resource_invocation.return_value = ROUTE
    router = AipNativeModelRouter(sso, INVOCATION)
    result = router("provider", "rerank", "rank", "invoke", {"query": "q", "docs": ["a", "b"], "score_threshold": 0.5})
    assert [(doc.index, doc.text, doc.score) for doc in result.docs] == [(1, "b", 0.8)]
    failure = AipGatewayError("aip_gateway_http_error", "HTTP 403", status_code=403)
    sso.route_resource_invocation.side_effect = failure
    with pytest.raises(AipGatewayError) as error:
        router("provider", "rerank", "rank", "invoke", {"query": "q", "docs": ["a"]})
    with pytest.raises(AipGatewayError) as retained:
        router.raise_if_failed()
    assert error.value is failure
    assert retained.value is failure


def _tool_entity() -> ToolEntity:
    return ToolEntity(
        identity=ToolIdentity(author="author", name="lookup", label=I18nObject(en_US="lookup"), provider="provider")
    )


@pytest.mark.parametrize("content_type", ["application/json", "application/x-www-form-urlencoded"])
def test_api_route_keeps_openapi_path_query_cookie_header_and_body(attach_transport, content_type):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"answer": "ok"})

    attach_transport(handler)
    tool = ApiTool(
        entity=_tool_entity(),
        api_bundle=ApiToolBundle(
            server_url="https://direct.example/items/{id}",
            method="POST",
            author="author",
            openapi={
                "parameters": [
                    {"in": "path", "name": "id"},
                    {"in": "query", "name": "q"},
                    {"in": "cookie", "name": "sid"},
                    {"in": "header", "name": "X-Input"},
                    {"in": "header", "name": "Authorization"},
                ],
                "requestBody": {"content": {content_type: {"schema": {"properties": {"value": {"type": "string"}}}}}},
            },
        ),
        runtime=ToolRuntime(tenant_id="tenant", credentials={"auth_type": "api_key_query", "api_key_value": "direct"}),
        provider_id="provider",
    )
    routed = bind_gateway_tool(tool, replace(ROUTE, url="https://gateway.example/items/{id}"), "conversation")
    parameters = {
        "id": "a/b",
        "q": "query",
        "sid": "cookie",
        "X-Input": "header",
        "Authorization": "injected",
        "value": "live",
    }
    headers = routed.assembling_request(parameters)
    response = routed.do_http_request("ignored", "GET", headers, parameters)

    assert response.json() == {"answer": "ok"}
    request = requests[0]
    assert str(request.url) == "https://gateway.example/items/a%2Fb?q=query"
    assert request.headers["Authorization"] == "Bearer gateway-application"
    assert request.headers["AccessToken"] == "oauth-user"
    assert request.headers["X-Input"] == "header"
    assert request.headers["Cookie"] == "sid=cookie"
    if content_type == "application/json":
        assert json.loads(request.content) == {"fixed": "value", "value": "live"}
    else:
        assert request.content == b"value=live&fixed=value"


@pytest.mark.parametrize("is_error", [False, True])
def test_mcp_route_uses_real_jsonrpc_transport_and_reports_tool_error(monkeypatch, is_error):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method != "POST":
            return httpx.Response(405)
        payload = json.loads(request.content)
        if payload["method"] == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "serverInfo": {"name": "test", "version": "1"},
            }
        elif payload["method"] == "tools/call":
            result = {"content": [{"type": "text", "text": "tool-result"}], "isError": is_error}
        else:
            return httpx.Response(202)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"], "result": result})

    monkeypatch.setattr(
        "core.mcp.client.streamable_client.create_ssrf_proxy_mcp_http_client",
        lambda **kwargs: httpx.Client(transport=httpx.MockTransport(handler), **kwargs),
    )
    original = MCPTool(
        entity=_tool_entity(),
        runtime=ToolRuntime(tenant_id="tenant"),
        tenant_id="tenant",
        icon="icon",
        server_url="https://direct.example/mcp",
        server_identifier="original",
        headers={"Authorization": "direct-token"},
        timeout=2,
        sse_read_timeout=2,
    )
    tool = bind_gateway_tool(
        original, replace(ROUTE, url="https://gateway.example/mcp", transport="streamable_http"), "conversation"
    )
    if is_error:
        with pytest.raises(AipGatewayError, match="tool-result") as error:
            tool.invoke_remote_mcp_tool({"query": "hello"})
        assert error.value.error_code == "aip_gateway_mcp_tool_error"
    else:
        result = tool.invoke_remote_mcp_tool({"query": "hello"})
        assert result.content[0].text == "tool-result"
    call = next(
        request
        for request in requests
        if request.method == "POST" and json.loads(request.content)["method"] == "tools/call"
    )
    assert json.loads(call.content)["params"] == {"name": "lookup", "arguments": {"query": "hello"}}
    assert all(str(request.url) == "https://gateway.example/mcp" for request in requests)
    assert call.headers["Authorization"] == "Bearer gateway-application"
    assert call.headers["AccessToken"] == "oauth-user"
    assert call.headers["chat-context-id"] == "conversation"
