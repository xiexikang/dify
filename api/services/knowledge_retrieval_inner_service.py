"""Service wrapper for the inner knowledge retrieval API.

This service keeps the internal HTTP contract small while reusing the workflow
retrieval stack in ``core.rag.retrieval.dataset_retrieval.DatasetRetrieval``.
All callers must pass the tenant ownership checks. AIP runs must also receive
authorization for every requested Dataset before retrieval starts.

It intentionally does not check ``dataset.enable_api`` or user-level dataset
permissions. After the caller app and requested datasets pass tenant-scoped
prechecks, dataset availability and "no usable document" cases are delegated to
``DatasetRetrieval`` and may legitimately produce an empty result list instead
of a separate validation error.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.rag.entities.metadata_entities import Condition, MetadataFilteringCondition
from core.rag.retrieval.dataset_retrieval import DatasetRetrieval
from core.workflow.nodes.knowledge_retrieval.retrieval import KnowledgeRetrievalRequest
from graphon.model_runtime.utils.encoders import jsonable_encoder
from graphon.nodes.llm.entities import ModelConfig
from models.dataset import Dataset
from models.model import App
from services.aip_sso.service import (
    AipRuntimeAuthorizationUnavailableError,
    AipRuntimeResourceInvocation,
    AipSsoService,
)
from services.entities.knowledge_retrieval_inner import (
    InnerKnowledgeRetrieveRequest,
    InnerKnowledgeRetrieveResponse,
    InnerKnowledgeRetrieveUsage,
)
from services.errors.knowledge_retrieval import (
    InnerKnowledgeRetrieveAipDeniedError,
    InnerKnowledgeRetrieveAipUnavailableError,
    InnerKnowledgeRetrieveAppNotFoundError,
    InnerKnowledgeRetrieveAppTenantMismatchError,
    InnerKnowledgeRetrieveDatasetNotFoundError,
    InnerKnowledgeRetrieveDatasetTenantMismatchError,
)
from services.web_passport_service import WebPassportAuthenticationRequiredError

logger = logging.getLogger(__name__)


class InnerKnowledgeRetrievalService:
    """Validate inner caller scope and delegate to workflow dataset retrieval."""

    def __init__(self, aip_sso: AipSsoService | None = None) -> None:
        """Bind the AIP policy service when the caller provides a Passport reference."""
        self._aip_sso = aip_sso

    def retrieve(
        self,
        request: InnerKnowledgeRetrieveRequest,
        session: Session,
    ) -> InnerKnowledgeRetrieveResponse:
        """Run tenant-scoped retrieval for a trusted internal caller.

        AIP runs require an allow decision for every Dataset. This leaves
        ``dataset.enable_api``, user-level dataset permissions, and
        availability/no-usable-document handling to ``DatasetRetrieval`` so the
        inner API stays aligned with workflow retrieval semantics, including
        returning ``[]`` when datasets are present but yield no retrievable
        content.

        Raises:
            InnerKnowledgeRetrieveAppNotFoundError: The caller app does not exist.
            InnerKnowledgeRetrieveAppTenantMismatchError: The caller app is outside the caller tenant.
            InnerKnowledgeRetrieveDatasetNotFoundError: At least one requested dataset does not exist.
            InnerKnowledgeRetrieveDatasetTenantMismatchError:
                At least one requested dataset is outside the caller tenant.
        """
        self._validate_caller_app(tenant_id=request.caller.tenant_id, app_id=request.caller.app_id, session=session)
        datasets = self._validate_datasets(
            tenant_id=request.caller.tenant_id, dataset_ids=request.dataset_ids, session=session
        )

        rag_request = self._to_rag_request(request)
        authorization = request.authorization
        if authorization is None:
            return self._retrieve(session, rag_request)

        aip_sso = self._aip_sso
        if aip_sso is None:
            raise InnerKnowledgeRetrieveAipUnavailableError()
        decisions: list[str] = []
        outcome = "unknown"
        try:
            for dataset_id in dict.fromkeys(request.dataset_ids):
                decision = aip_sso.authorize_resource_invocation(
                    AipRuntimeResourceInvocation(
                        session_id=authorization.aip_session_id,
                        resource_type="knowledge",
                        action="read",
                        resource_identity=dataset_id,
                        provider=None,
                        model_name=None,
                        app_id=request.caller.app_id,
                        tenant_id=request.caller.tenant_id,
                        end_user_id=request.caller.user_id,
                        invocation_id=authorization.invocation_id,
                        conversation_id=authorization.conversation_id,
                        run_id=authorization.run_id,
                        trace_id=authorization.trace_id,
                    )
                )
                if not decision.allowed:
                    raise InnerKnowledgeRetrieveAipDeniedError()
                decisions.append(decision.decision_id)
            model_calls = self._resolved_model_calls(request, datasets)
            for model_type, provider, model_name in model_calls:
                decision = aip_sso.authorize_resource_invocation(
                    AipRuntimeResourceInvocation(
                        session_id=authorization.aip_session_id,
                        resource_type="model",
                        action="invoke",
                        resource_identity=f"{provider}/{model_name}",
                        provider=provider,
                        model_name=model_name,
                        app_id=request.caller.app_id,
                        tenant_id=request.caller.tenant_id,
                        end_user_id=request.caller.user_id,
                        invocation_id=authorization.invocation_id,
                        conversation_id=authorization.conversation_id,
                        run_id=authorization.run_id,
                        trace_id=authorization.trace_id,
                        model_type=model_type,
                    )
                )
                if not decision.allowed:
                    raise InnerKnowledgeRetrieveAipDeniedError()
                decisions.append(decision.decision_id)
        except WebPassportAuthenticationRequiredError as exc:
            raise InnerKnowledgeRetrieveAipDeniedError() from exc
        except AipRuntimeAuthorizationUnavailableError as exc:
            raise InnerKnowledgeRetrieveAipUnavailableError() from exc
        else:
            outcome = "upstream_error"
            response = self._retrieve(session, rag_request)
            outcome = "succeeded"
            return response
        finally:
            for decision_id in decisions:
                try:
                    aip_sso.complete_resource_invocation(decision_id, authorization.invocation_id, outcome)
                except Exception:
                    logger.exception("Could not complete AIP Dataset audit for %s", authorization.invocation_id)

    @staticmethod
    def _retrieve(session: Session, request: KnowledgeRetrievalRequest) -> InnerKnowledgeRetrieveResponse:
        """Run the prepared query after its tenant and resource checks pass."""
        rag = DatasetRetrieval()
        results = rag.knowledge_retrieval(session=session, request=request)
        return InnerKnowledgeRetrieveResponse(
            results=results,
            usage=InnerKnowledgeRetrieveUsage.model_validate(jsonable_encoder(rag.llm_usage)),
        )

    def _validate_caller_app(self, *, tenant_id: str, app_id: str, session: Session) -> None:
        app = session.scalar(select(App).where(App.id == app_id).limit(1))
        if app is None:
            raise InnerKnowledgeRetrieveAppNotFoundError(f"App '{app_id}' not found")
        if app.tenant_id != tenant_id:
            raise InnerKnowledgeRetrieveAppTenantMismatchError(
                f"App '{app_id}' does not belong to tenant '{tenant_id}'"
            )

    def _validate_datasets(self, *, tenant_id: str, dataset_ids: list[str], session: Session) -> list[Dataset]:
        datasets = session.scalars(select(Dataset).where(Dataset.id.in_(dataset_ids))).all()

        found_ids = {dataset.id for dataset in datasets}
        missing_ids = sorted(set(dataset_ids) - found_ids)
        if missing_ids:
            raise InnerKnowledgeRetrieveDatasetNotFoundError(f"Datasets not found: {', '.join(missing_ids)}")

        mismatched_ids = sorted(dataset.id for dataset in datasets if dataset.tenant_id != tenant_id)
        if mismatched_ids:
            raise InnerKnowledgeRetrieveDatasetTenantMismatchError(
                f"Datasets do not belong to tenant '{tenant_id}': {', '.join(mismatched_ids)}"
            )
        return datasets

    @staticmethod
    def _resolved_model_calls(
        request: InnerKnowledgeRetrieveRequest, datasets: list[Dataset]
    ) -> list[tuple[str, str, str]]:
        calls: list[tuple[str, str, str]] = []
        if request.retrieval.mode == "single" and request.retrieval.model is not None:
            calls.append(("llm", request.retrieval.model.provider, request.retrieval.model.name))
        if request.metadata_filtering.mode == "automatic" and request.metadata_filtering.metadata_model_config:
            model = request.metadata_filtering.metadata_model_config
            calls.append(("llm", model.provider, model.name))
        if request.retrieval.mode == "single":
            for dataset in datasets:
                if dataset.provider == "external" or dataset.indexing_technique == "economy":
                    continue
                retrieval_model = dataset.retrieval_model or {}
                reranking_model = retrieval_model.get("reranking_model") or {}
                if (
                    retrieval_model.get("reranking_enable")
                    and (retrieval_model.get("reranking_mode") or "reranking_model") == "reranking_model"
                    and retrieval_model.get("search_method") in {"semantic_search", "full_text_search", "hybrid_search"}
                    and reranking_model.get("reranking_provider_name")
                    and reranking_model.get("reranking_model_name")
                ):
                    calls.append(
                        (
                            "rerank",
                            reranking_model["reranking_provider_name"],
                            reranking_model["reranking_model_name"],
                        )
                    )
        if request.retrieval.mode == "multiple":
            for dataset in datasets:
                if (
                    dataset.provider == "vendor"
                    and dataset.indexing_technique == "high_quality"
                    and dataset.embedding_model_provider
                    and dataset.embedding_model
                ):
                    calls.append(("text-embedding", dataset.embedding_model_provider, dataset.embedding_model))
            model = request.retrieval.reranking_model
            if (
                request.retrieval.reranking_enable
                and request.retrieval.reranking_mode == "reranking_model"
                and model is not None
            ):
                calls.append(("rerank", model.provider, model.model))
        return calls

    def _to_rag_request(self, request: InnerKnowledgeRetrieveRequest) -> KnowledgeRetrievalRequest:
        metadata_model_config = request.metadata_filtering.metadata_model_config
        metadata_conditions = request.metadata_filtering.conditions

        return KnowledgeRetrievalRequest(
            tenant_id=request.caller.tenant_id,
            user_id=request.caller.user_id,
            app_id=request.caller.app_id,
            user_from=request.caller.user_from,
            dataset_ids=request.dataset_ids,
            query=request.query,
            retrieval_mode=request.retrieval.mode,
            model_provider=request.retrieval.model.provider if request.retrieval.model else None,
            completion_params=request.retrieval.model.completion_params if request.retrieval.model else None,
            model_mode=request.retrieval.model.mode if request.retrieval.model else None,
            model_name=request.retrieval.model.name if request.retrieval.model else None,
            metadata_model_config=ModelConfig.model_validate(metadata_model_config.model_dump(mode="python"))
            if metadata_model_config
            else None,
            metadata_filtering_conditions=(
                MetadataFilteringCondition(
                    logical_operator=metadata_conditions.logical_operator,
                    conditions=(
                        [
                            Condition(
                                name=condition.name,
                                comparison_operator=condition.comparison_operator,
                                value=condition.value,
                            )
                            for condition in metadata_conditions.conditions
                        ]
                        if metadata_conditions.conditions is not None
                        else None
                    ),
                )
                if metadata_conditions is not None
                else None
            ),
            metadata_filtering_mode=request.metadata_filtering.mode,
            top_k=request.retrieval.top_k or 0,
            score_threshold=request.retrieval.score_threshold,
            reranking_mode=request.retrieval.reranking_mode,
            reranking_model=(
                {
                    "reranking_provider_name": request.retrieval.reranking_model.provider,
                    "reranking_model_name": request.retrieval.reranking_model.model,
                }
                if request.retrieval.reranking_model is not None
                else None
            ),
            weights=request.retrieval.weights,
            reranking_enable=request.retrieval.reranking_enable,
            attachment_ids=request.attachment_ids or None,
        )
