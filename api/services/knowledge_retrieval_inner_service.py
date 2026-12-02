"""Service wrapper for the inner knowledge retrieval API.

This service keeps the internal HTTP contract small while reusing the workflow
retrieval stack in ``core.rag.retrieval.dataset_retrieval.DatasetRetrieval``.
All callers must pass the tenant ownership checks. AIP runs traverse every
requested knowledge resource gateway before retrieval starts, and route internal
model invocations through their model gateways.

It intentionally does not check ``dataset.enable_api`` or user-level dataset
permissions. After the caller app and requested datasets pass tenant-scoped
prechecks, dataset availability and "no usable document" cases are delegated to
``DatasetRetrieval`` and may legitimately produce an empty result list instead
of a separate validation error.
"""

from contextlib import closing
from dataclasses import replace

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.model_context import use_model_invocation_router
from core.rag.entities.metadata_entities import Condition, MetadataFilteringCondition
from core.rag.retrieval.dataset_retrieval import DatasetRetrieval
from core.workflow.nodes.knowledge_retrieval.retrieval import KnowledgeRetrievalRequest
from graphon.model_runtime.utils.encoders import jsonable_encoder
from graphon.nodes.llm.entities import ModelConfig
from models.dataset import Dataset
from models.model import App
from services.aip_sso.native_models import AipNativeModelRouter
from services.aip_sso.runtime import AipGatewayError, gateway_headers, gateway_request
from services.aip_sso.service import (
    AipRuntimeAuthorizationUnavailableError,
    AipRuntimeResourceInvocation,
    AipSsoService,
)
from services.entities.knowledge_retrieval_inner import (
    InnerKnowledgeGatewayRequest,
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
    InnerKnowledgeRetrieveGatewayError,
)
from services.web_passport_service import WebPassportAuthenticationRequiredError


class InnerKnowledgeRetrievalService:
    """Validate inner caller scope and delegate to workflow dataset retrieval."""

    def __init__(self, aip_sso: AipSsoService | None = None) -> None:
        """Bind the AIP policy service when the caller provides a Passport reference."""
        self._aip_sso = aip_sso

    def retrieve(
        self,
        request: InnerKnowledgeRetrieveRequest,
        session: Session,
        *,
        routed_dataset_ids: tuple[str, ...] = (),
    ) -> InnerKnowledgeRetrieveResponse:
        """Retrieve once after every requested knowledge gateway accepts the request.

        The HTTP transport authenticates callbacks and validates gateway progress.
        Each entry validates tenant ownership. Full retrieval configuration crosses
        each gateway before the original retrieval executes with model routing.
        Denial, unavailable routing and upstream failure propagate to the caller.
        """
        self._validate_caller_app(tenant_id=request.caller.tenant_id, app_id=request.caller.app_id, session=session)
        self._validate_datasets(tenant_id=request.caller.tenant_id, dataset_ids=request.dataset_ids, session=session)
        rag_request = self._to_rag_request(request)
        authorization = request.authorization
        if authorization is None:
            return self._retrieve(session, rag_request)
        aip_sso = self._aip_sso
        if aip_sso is None:
            raise InnerKnowledgeRetrieveAipUnavailableError()
        invocation = AipRuntimeResourceInvocation(
            session_id=authorization.aip_session_id,
            resource_type="knowledge",
            action="read",
            resource_identity="",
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
        dataset_ids = list(dict.fromkeys(request.dataset_ids))
        try:
            if len(routed_dataset_ids) < len(dataset_ids):
                dataset_id = dataset_ids[len(routed_dataset_ids)]
                route = aip_sso.route_resource_invocation(replace(invocation, resource_identity=dataset_id))
                envelope = InnerKnowledgeGatewayRequest(
                    request=request, routed_dataset_ids=[*routed_dataset_ids, dataset_id]
                )
                with closing(
                    gateway_request(
                        route.method,
                        route.url,
                        headers=gateway_headers(route.headers, authorization.conversation_id or authorization.run_id),
                        json={**route.body, **envelope.model_dump(mode="json", by_alias=True)},
                        timeout=300,
                    )
                ) as response:
                    return InnerKnowledgeRetrieveResponse.model_validate_json(response.content)
            model_router = AipNativeModelRouter(aip_sso, invocation)
            with use_model_invocation_router(model_router):
                try:
                    return self._retrieve(session, rag_request)
                finally:
                    model_router.raise_if_failed()
        except WebPassportAuthenticationRequiredError as exc:
            raise InnerKnowledgeRetrieveAipDeniedError() from exc
        except AipRuntimeAuthorizationUnavailableError as exc:
            raise InnerKnowledgeRetrieveAipUnavailableError() from exc
        except AipGatewayError as exc:
            raise InnerKnowledgeRetrieveGatewayError(exc.error_code, exc.description, exc.status_code) from exc
        except ValidationError as exc:
            raise InnerKnowledgeRetrieveGatewayError(
                "aip_gateway_response_invalid", "Knowledge gateway returned an invalid response.", 502
            ) from exc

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

    def _validate_datasets(self, *, tenant_id: str, dataset_ids: list[str], session: Session) -> None:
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
