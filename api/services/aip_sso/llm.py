"""OpenAI-compatible gateway transport for API-owned Agent model calls."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Generator
from contextlib import closing
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from httpx_sse import EventSource
from pydantic import BaseModel, ConfigDict, Field

from core.file import remote_fetcher
from core.tools.errors import ToolSSRFError
from graphon.model_runtime.entities.llm_entities import LLMResult, LLMResultChunk, LLMResultChunkDelta, LLMUsage
from graphon.model_runtime.entities.message_entities import AssistantPromptMessage
from services.aip_sso.runtime import AipGatewayError, gateway_headers, gateway_request
from services.aip_sso.service import AipRuntimeResourceRoute
from services.entities.agent_llm_inner import AgentLLMInvokeTarget


class _CompletionUsage(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class _CompletionMessage(BaseModel):
    content: str | None = None
    reasoning_content: str | None = None
    tool_calls: list[AssistantPromptMessage.ToolCall] | None = None


class _CompletionChoice(BaseModel):
    index: int = Field(ge=0)
    message: _CompletionMessage
    finish_reason: str | None = None


class _Completion(BaseModel):
    id: str
    model: str
    choices: list[_CompletionChoice]
    usage: _CompletionUsage | None = None
    system_fingerprint: str | None = None


class _DeltaFunction(BaseModel):
    name: str | None = None
    arguments: str | None = None


class _DeltaToolCall(BaseModel):
    index: int = Field(ge=0)
    id: str | None = None
    type: str | None = None
    function: _DeltaFunction | None = None


class _CompletionDelta(BaseModel):
    content: str | None = None
    reasoning_content: str | None = None
    tool_calls: list[_DeltaToolCall] | None = None


class _ChunkChoice(BaseModel):
    index: int = Field(ge=0)
    delta: _CompletionDelta
    finish_reason: str | None = None


class _CompletionChunk(BaseModel):
    model: str
    choices: list[_ChunkChoice]
    usage: _CompletionUsage | None = None
    system_fingerprint: str | None = None


def stream_gateway_llm(
    route: AipRuntimeResourceRoute,
    target: AgentLLMInvokeTarget,
    *,
    context_id: str,
    user_id: str,
) -> Generator[LLMResultChunk]:
    """Preserve streamed text, reasoning, cumulative tool calls and final usage."""
    response, started_at = _request_model(route, target, context_id=context_id, user_id=user_id, stream=True)
    try:
        if "text/event-stream" in response.headers.get("content-type", ""):
            yield from _stream_chunks(response, started_at)
        else:
            response.read()
            payload = response.json()
            _check_model_error(payload)
            completion = _Completion.model_validate(payload)
            usage = _usage(completion.usage, started_at)
            for choice in completion.choices:
                message = choice.message
                reasoning = getattr(message, "reasoning_content", None)
                content = (f"<think>\n{reasoning}\n</think>\n" if reasoning else "") + (message.content or "")
                yield _chunk(
                    completion.model,
                    choice.index,
                    content,
                    message.tool_calls or [],
                    usage if choice.index == 0 else None,
                    choice.finish_reason,
                    completion.system_fingerprint,
                )
    except httpx.RequestError as exc:
        raise AipGatewayError("aip_gateway_stream_error", "AIP model gateway stream was interrupted.") from exc
    except ValueError as exc:
        raise AipGatewayError(
            "aip_gateway_model_protocol_error", "AIP model gateway returned an invalid response."
        ) from exc
    finally:
        response.close()


def complete_gateway_llm(
    route: AipRuntimeResourceRoute,
    target: AgentLLMInvokeTarget,
    *,
    context_id: str,
    user_id: str,
) -> LLMResult:
    """Return one native completion for a trusted non-streaming model request and close its response."""
    response, started_at = _request_model(route, target, context_id=context_id, user_id=user_id, stream=False)
    try:
        response.read()
        payload = response.json()
        _check_model_error(payload)
        completion = _Completion.model_validate(payload)
        if not completion.choices:
            raise AipGatewayError("aip_gateway_model_protocol_error", "AIP model gateway returned no completion.")
        message = completion.choices[0].message
        return LLMResult(
            id=completion.id,
            model=completion.model,
            message=AssistantPromptMessage(
                content=message.content or "",
                tool_calls=message.tool_calls or [],
            ),
            reasoning_content=getattr(message, "reasoning_content", None),
            usage=_usage(completion.usage, started_at) or LLMUsage.empty_usage(),
            system_fingerprint=completion.system_fingerprint,
        )
    except httpx.RequestError as exc:
        raise AipGatewayError("aip_gateway_model_unavailable", "AIP model gateway response was interrupted.") from exc
    except ValueError as exc:
        raise AipGatewayError(
            "aip_gateway_model_protocol_error", "AIP model gateway returned an invalid response."
        ) from exc
    finally:
        response.close()


def _request_model(
    route: AipRuntimeResourceRoute,
    target: AgentLLMInvokeTarget,
    *,
    context_id: str,
    user_id: str,
    stream: bool,
) -> tuple[httpx.Response, float]:
    body: dict[str, Any] = {
        **route.body,
        **target.model_parameters,
        "model": route.model_name or target.model,
        "messages": [_openai_message(message) for message in target.prompt_messages],
        "stream": stream,
        "user": user_id,
        "chat_context_id": context_id,
    }
    if stream:
        body["stream_options"] = {**body.get("stream_options", {}), "include_usage": True}
    else:
        body.pop("stream_options", None)
    if target.tools is not None:
        body["tools"] = [{"type": "function", "function": tool.model_dump()} for tool in target.tools]
    if target.stop:
        body["stop"] = target.stop
    started_at = time.perf_counter()
    response = gateway_request(
        route.method,
        _chat_completion_url(route.url),
        headers=gateway_headers(route.headers, context_id),
        json=body,
        stream_response=True,
        timeout=httpx.Timeout(300, connect=10),
    )
    return response, started_at


def _chat_completion_url(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return urlunsplit(parts._replace(path=path))


def _openai_message(message: dict[str, Any]) -> dict[str, Any]:
    """Convert a trusted Dify message to OpenAI format, omitting empty optional tool calls without mutating it."""
    result = {key: value for key, value in message.items() if value is not None or key == "content"}
    if result.get("tool_calls") == []:
        result.pop("tool_calls")
    content = message.get("content")
    if isinstance(content, list):
        result["content"] = [_openai_content(item) for item in content]
    return result


def _openai_content(content: dict[str, Any]) -> dict[str, Any]:
    match content.get("type"):
        case "text" if "data" in content:
            return {"type": "text", "text": content["data"]}
        case "image":
            return {
                "type": "image_url",
                "image_url": {"url": _media_url(content), "detail": content.get("detail", "low")},
            }
        case "video":
            return {"type": "video_url", "video_url": {"url": _media_url(content)}}
        case "audio":
            data = content.get("base64_data", "")
            if not data and content.get("url"):
                data = _download_base64(content["url"])
            return {"type": "input_audio", "input_audio": {"data": data, "format": content["format"]}}
        case "document":
            data = content.get("base64_data") or _download_base64(content["url"])
            return {
                "type": "file",
                "file": {
                    "filename": content.get("filename", "document"),
                    "file_data": f"data:{content['mime_type']};base64,{data}",
                },
            }
        case _:
            return content


def _download_base64(url: str) -> str:
    try:
        with closing(remote_fetcher.make_request("GET", url, max_retries=0)) as response:
            response.raise_for_status()
            return base64.b64encode(response.content).decode()
    except (httpx.HTTPError, ToolSSRFError) as exc:
        raise AipGatewayError("aip_gateway_media_error", "Model input media could not be retrieved.") from exc


def _media_url(content: dict[str, Any]) -> str:
    return content.get("url") or f"data:{content['mime_type']};base64,{content['base64_data']}"


def _check_model_error(payload: Any) -> None:
    if isinstance(payload, dict) and "error" in payload:
        raise AipGatewayError("aip_gateway_model_error", f"AIP model gateway returned an error: {payload['error']}")


def _stream_chunks(response: httpx.Response, started_at: float) -> Generator[LLMResultChunk]:
    calls: dict[tuple[int, int], AssistantPromptMessage.ToolCall] = {}
    thinking: set[int] = set()
    for event in EventSource(response).iter_sse():
        if event.data == "[DONE]":
            return
        if event.data:
            payload = json.loads(event.data)
            _check_model_error(payload)
            chunk = _CompletionChunk.model_validate(payload)
            usage = _usage(chunk.usage, started_at)
            for choice in chunk.choices:
                delta = choice.delta
                reasoning = getattr(delta, "reasoning_content", None)
                content = delta.content or ""
                if reasoning:
                    prefix = "" if choice.index in thinking else "<think>\n"
                    thinking.add(choice.index)
                    reasoning_text = prefix + reasoning
                    if content or delta.tool_calls or choice.finish_reason:
                        thinking.remove(choice.index)
                        content = reasoning_text + "\n</think>\n" + content
                    else:
                        content = reasoning_text
                elif choice.index in thinking and (content or delta.tool_calls or choice.finish_reason):
                    thinking.remove(choice.index)
                    content = "\n</think>\n" + content
                tool_calls = []
                for call in delta.tool_calls or []:
                    key = (choice.index, call.index)
                    previous = calls.get(key)
                    function = call.function
                    accumulated = AssistantPromptMessage.ToolCall(
                        id=call.id or (previous.id if previous else f"gateway-call-{choice.index}-{call.index}"),
                        type=call.type or "function",
                        function=AssistantPromptMessage.ToolCall.ToolCallFunction(
                            name=(previous.function.name if previous else "")
                            + (function.name or "" if function else ""),
                            arguments=(previous.function.arguments if previous else "")
                            + (function.arguments or "" if function else ""),
                        ),
                    )
                    calls[key] = accumulated
                    tool_calls.append(accumulated)
                yield _chunk(
                    chunk.model,
                    choice.index,
                    content,
                    tool_calls,
                    usage if choice.index == 0 else None,
                    choice.finish_reason,
                    chunk.system_fingerprint,
                )
            if not chunk.choices and usage is not None:
                yield _chunk(chunk.model, 0, "", [], usage, None, chunk.system_fingerprint)


def _usage(usage: Any, started_at: float) -> LLMUsage | None:
    if usage is None:
        return None
    return LLMUsage.from_metadata({**usage.model_dump(), "latency": time.perf_counter() - started_at})


def _chunk(
    model: str,
    index: int,
    content: str,
    tool_calls: list[AssistantPromptMessage.ToolCall],
    usage: LLMUsage | None,
    finish_reason: str | None,
    fingerprint: str | None,
) -> LLMResultChunk:
    return LLMResultChunk(
        model=model,
        system_fingerprint=fingerprint,
        delta=LLMResultChunkDelta(
            index=index,
            message=AssistantPromptMessage(content=content, tool_calls=tool_calls),
            usage=usage,
            finish_reason=finish_reason,
        ),
    )
