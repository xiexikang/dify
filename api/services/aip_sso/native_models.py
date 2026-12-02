"""Route knowledge retrieval's native model invocations through the resource gateway."""

from __future__ import annotations

import time
from collections.abc import Generator, Mapping
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, Field

from graphon.model_runtime.entities.rerank_entities import RerankDocument, RerankResult
from graphon.model_runtime.entities.text_embedding_entities import EmbeddingResult, EmbeddingUsage
from services.aip_sso.llm import complete_gateway_llm, stream_gateway_llm
from services.aip_sso.runtime import AipGatewayError, gateway_headers, gateway_request
from services.aip_sso.service import AipRuntimeResourceInvocation, AipRuntimeResourceRoute, AipSsoService
from services.entities.agent_llm_inner import AgentLLMInvokeTarget


class _EmbeddingItem(BaseModel):
    index: int = Field(ge=0)
    embedding: list[float]


class _EmbeddingUsage(BaseModel):
    prompt_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class _EmbeddingResponse(BaseModel):
    model: str
    data: list[_EmbeddingItem]
    usage: _EmbeddingUsage


class _RerankItem(BaseModel):
    index: int = Field(ge=0)
    relevance_score: float


class _RerankResponse(BaseModel):
    results: list[_RerankItem]


class AipNativeModelRouter:
    """Use a trusted retrieval identity for every LLM, embedding or rerank network request.

    Unsupported provider protocols fail explicitly. The first transport failure is
    retained so retrieval workers cannot turn a rejected invocation into an empty result.
    """

    def __init__(self, aip_sso: AipSsoService, invocation: AipRuntimeResourceInvocation) -> None:
        self._aip_sso = aip_sso
        self._invocation = invocation
        self._context_id = invocation.conversation_id or invocation.run_id
        self._failure: Exception | None = None

    def __call__(self, provider: str, model_type: str, model: str, method: str, arguments: Mapping[str, Any]) -> Any:
        """Resolve the bound route, execute its supported wire protocol and return native runtime entities."""
        try:
            route = self._aip_sso.route_resource_invocation(
                replace(
                    self._invocation,
                    resource_type="model",
                    action="invoke",
                    resource_identity=f"{provider}/{model}",
                    provider=provider,
                    model_name=model,
                    model_type=model_type,
                )
            )
            match model_type:
                case "llm":
                    target = AgentLLMInvokeTarget(
                        provider=provider,
                        model=model,
                        prompt_messages=[message.model_dump(mode="json") for message in arguments["prompt_messages"]],
                        model_parameters=dict(arguments.get("model_parameters") or {}),
                        tools=list(arguments["tools"]) if arguments.get("tools") is not None else None,
                        stop=list(arguments["stop"]) if arguments.get("stop") is not None else None,
                        stream=arguments.get("stream", True),
                    )
                    if target.stream:
                        return self._stream_llm(route, target)
                    result = complete_gateway_llm(
                        route, target, context_id=self._context_id, user_id=self._invocation.end_user_id
                    )
                    result.prompt_messages = arguments["prompt_messages"]
                    return result
                case "text-embedding" if "texts" in arguments:
                    return self._embedding(route, model, arguments["texts"])
                case "rerank" if method == "invoke":
                    return self._rerank(route, model, arguments)
                case _:
                    raise AipGatewayError(
                        "aip_gateway_model_unsupported",
                        f"AIP gateway has no configured wire protocol for {model_type}/{method}.",
                    )
        except Exception as exc:
            self._failure = self._failure or exc
            raise

    def raise_if_failed(self) -> None:
        """Re-raise an actual model invocation failure retained from a retrieval worker."""
        if self._failure is not None:
            raise self._failure

    def _stream_llm(self, route: AipRuntimeResourceRoute, target: AgentLLMInvokeTarget) -> Generator:
        try:
            yield from stream_gateway_llm(
                route, target, context_id=self._context_id, user_id=self._invocation.end_user_id
            )
        except Exception as exc:
            self._failure = self._failure or exc
            raise

    def _embedding(self, route: AipRuntimeResourceRoute, model: str, texts: list[str]) -> EmbeddingResult:
        started_at = time.perf_counter()
        with closing(
            gateway_request(
                route.method,
                _model_url(route.url, "embeddings"),
                headers=gateway_headers(route.headers, self._context_id),
                json={
                    **route.body,
                    "model": route.model_name or model,
                    "input": texts,
                    "encoding_format": "float",
                    "user": self._invocation.end_user_id,
                    "chat_context_id": self._context_id,
                },
                timeout=httpx.Timeout(300, connect=10),
            )
        ) as response:
            try:
                result = _EmbeddingResponse.model_validate(response.json())
            except ValueError as exc:
                raise AipGatewayError(
                    "aip_gateway_model_protocol_error", "AIP embedding gateway returned an invalid response."
                ) from exc
        ordered = sorted(result.data, key=lambda item: item.index)
        if [item.index for item in ordered] != list(range(len(texts))):
            raise AipGatewayError(
                "aip_gateway_model_protocol_error", "AIP embedding gateway returned incomplete embedding indexes."
            )
        return EmbeddingResult(
            model=result.model,
            embeddings=[item.embedding for item in ordered],
            usage=EmbeddingUsage(
                tokens=result.usage.prompt_tokens,
                total_tokens=result.usage.total_tokens,
                unit_price=Decimal(0),
                price_unit=Decimal(0),
                total_price=Decimal(0),
                currency="USD",
                latency=time.perf_counter() - started_at,
            ),
        )

    def _rerank(self, route: AipRuntimeResourceRoute, model: str, arguments: Mapping[str, Any]) -> RerankResult:
        docs: list[str] = arguments["docs"]
        body = {**route.body, "model": route.model_name or model, "query": arguments["query"], "documents": docs}
        if arguments.get("top_n") is not None:
            body["top_n"] = arguments["top_n"]
        with closing(
            gateway_request(
                route.method,
                _model_url(route.url, "rerank"),
                headers=gateway_headers(route.headers, self._context_id),
                json=body,
                timeout=httpx.Timeout(300, connect=10),
            )
        ) as response:
            try:
                result = _RerankResponse.model_validate(response.json())
            except ValueError as exc:
                raise AipGatewayError(
                    "aip_gateway_model_protocol_error", "AIP rerank gateway returned an invalid response."
                ) from exc
        if any(item.index >= len(docs) for item in result.results):
            raise AipGatewayError("aip_gateway_model_protocol_error", "AIP rerank gateway returned an invalid index.")
        threshold: float | None = arguments.get("score_threshold")
        return RerankResult(
            model=route.model_name or model,
            docs=[
                RerankDocument(index=item.index, text=docs[item.index], score=item.relevance_score)
                for item in result.results
                if threshold is None or item.relevance_score >= threshold
            ],
        )


def _model_url(url: str, operation: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if not path.endswith(f"/{operation}"):
        path += f"/{operation}"
    return urlunsplit(parts._replace(path=path))
