"""Unit tests for the inner knowledge retrieval service."""

from unittest.mock import MagicMock, create_autospec, patch

import pytest
from sqlalchemy.orm import Session

from core.workflow.nodes.knowledge_retrieval.retrieval import Source, SourceMetadata
from models.dataset import Dataset
from models.model import App, AppMode
from services.aip_sso.service import AipRuntimeAuthorizationUnavailableError, AipRuntimeResourceDecision, AipSsoService
from services.entities.knowledge_retrieval_inner import InnerKnowledgeRetrieveRequest, InnerKnowledgeRetrieveUsage
from services.errors.knowledge_retrieval import (
    InnerKnowledgeRetrieveAipDeniedError,
    InnerKnowledgeRetrieveAipUnavailableError,
    InnerKnowledgeRetrieveAppNotFoundError,
    InnerKnowledgeRetrieveAppTenantMismatchError,
    InnerKnowledgeRetrieveDatasetNotFoundError,
    InnerKnowledgeRetrieveDatasetTenantMismatchError,
)
from services.knowledge_retrieval_inner_service import InnerKnowledgeRetrievalService
from tests.helpers.unit.model_factories import make_app, make_dataset

TENANT_ID = "11111111-1111-1111-1111-111111111111"
OTHER_TENANT_ID = "22222222-2222-2222-2222-222222222222"
USER_ID = "33333333-3333-3333-3333-333333333333"
APP_ID = "44444444-4444-4444-4444-444444444444"
DATASET_1_ID = "55555555-5555-5555-5555-555555555555"
DATASET_2_ID = "66666666-6666-6666-6666-666666666666"


def _app(*, tenant_id: str = TENANT_ID) -> App:
    return make_app(
        app_id=APP_ID,
        tenant_id=tenant_id,
        mode=AppMode.WORKFLOW,
        icon_type=None,
        enable_site=False,
        enable_api=False,
    )


def _dataset(
    *,
    dataset_id: str,
    tenant_id: str = TENANT_ID,
    enable_api: bool = True,
    indexing_technique: str | None = None,
    embedding_model: str | None = None,
    embedding_model_provider: str | None = None,
) -> Dataset:
    return make_dataset(
        dataset_id=dataset_id,
        tenant_id=tenant_id,
        name=f"Dataset {dataset_id[-1]}",
        description="",
        created_by=USER_ID,
        enable_api=enable_api,
        indexing_technique=indexing_technique,
        embedding_model=embedding_model,
        embedding_model_provider=embedding_model_provider,
    )


def _persist_state(sqlite_session: Session, *models: App | Dataset) -> None:
    sqlite_session.add_all(models)
    sqlite_session.commit()
    sqlite_session.expunge_all()


def _build_request(**overrides: object) -> InnerKnowledgeRetrieveRequest:
    payload: dict[str, object] = {
        "caller": {
            "tenant_id": TENANT_ID,
            "user_id": USER_ID,
            "app_id": APP_ID,
            "user_from": "account",
            "invoke_from": "workflow",
        },
        "dataset_ids": [DATASET_1_ID, DATASET_2_ID],
        "query": "how to reset password",
        "retrieval": {
            "mode": "multiple",
            "top_k": 4,
            "score_threshold": 0.25,
            "reranking_mode": "reranking_model",
            "reranking_enable": True,
            "reranking_model": {
                "provider": "cohere",
                "model": "rerank-english-v3.0",
            },
        },
        "metadata_filtering": {
            "mode": "manual",
            "conditions": {
                "logical_operator": "and",
                "conditions": [
                    {
                        "name": "category",
                        "comparison_operator": "contains",
                        "value": "pricing",
                    }
                ],
            },
        },
        "attachment_ids": ["attachment-1"],
    }
    payload.update(overrides)
    return InnerKnowledgeRetrieveRequest.model_validate(payload)


def _build_source() -> Source:
    return Source(
        metadata=SourceMetadata(
            dataset_id="dataset-1",
            dataset_name="Docs",
            document_id="document-1",
            document_name="FAQ.md",
            data_source_type="upload_file",
        ),
        title="FAQ.md",
        files=[],
        content="Reset your password from settings.",
        summary=None,
    )


class TestInnerKnowledgeRetrievalService:
    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    @pytest.mark.parametrize(
        ("second_decision", "expected_error", "outcome"),
        [
            (
                AipRuntimeResourceDecision("decision-2", False, "denied"),
                InnerKnowledgeRetrieveAipDeniedError,
                "unknown",
            ),
            (AipRuntimeAuthorizationUnavailableError(), InnerKnowledgeRetrieveAipUnavailableError, "unknown"),
            (AipRuntimeResourceDecision("decision-2", True, None), None, "succeeded"),
        ],
    )
    @patch("services.knowledge_retrieval_inner_service.DatasetRetrieval")
    def test_aip_authorizes_each_dataset_before_query(
        self, rag, sqlite_session, second_decision, expected_error, outcome
    ) -> None:
        _persist_state(
            sqlite_session,
            _app(),
            _dataset(
                dataset_id=DATASET_1_ID,
                indexing_technique="high_quality",
                embedding_model="text-embedding-3-small",
                embedding_model_provider="openai",
            ),
            _dataset(
                dataset_id=DATASET_2_ID,
                indexing_technique="high_quality",
                embedding_model="text-embedding-3-small",
                embedding_model_provider="openai",
            ),
        )
        request = _build_request(authorization={"aip_session_id": "session", "invocation_id": "call", "run_id": "run"})
        aip = create_autospec(AipSsoService, instance=True)
        aip.authorize_resource_invocation.side_effect = [
            AipRuntimeResourceDecision("decision-1", True, None),
            second_decision,
            AipRuntimeResourceDecision("decision-3", True, None),
            AipRuntimeResourceDecision("decision-4", True, None),
            AipRuntimeResourceDecision("decision-5", True, None),
        ]
        rag.return_value.knowledge_retrieval.return_value = []
        rag.return_value.llm_usage = InnerKnowledgeRetrieveUsage(
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            prompt_unit_price="0",
            completion_unit_price="0",
            prompt_price_unit="0",
            completion_price_unit="0",
            prompt_price="0",
            completion_price="0",
            total_price="0",
            latency=0,
        )
        service = InnerKnowledgeRetrievalService(aip)
        if expected_error is None:
            assert service.retrieve(request, sqlite_session).results == []
            rag.return_value.knowledge_retrieval.assert_called_once()
            aip.complete_resource_invocation.assert_any_call("decision-2", "call", outcome)
        else:
            with pytest.raises(expected_error):
                service.retrieve(request, sqlite_session)
            rag.assert_not_called()
        calls = [call.args[0] for call in aip.authorize_resource_invocation.call_args_list]
        expected_calls = [
            ("knowledge", "read", DATASET_1_ID),
            ("knowledge", "read", DATASET_2_ID),
        ]
        if expected_error is None:
            expected_calls.extend(
                [
                    ("model", "invoke", "openai/text-embedding-3-small"),
                    ("model", "invoke", "openai/text-embedding-3-small"),
                    ("model", "invoke", "cohere/rerank-english-v3.0"),
                ]
            )
            assert calls[2].model_type == "text-embedding"
            assert calls[3].model_type == "text-embedding"
            assert calls[4].model_type == "rerank"
            aip.complete_resource_invocation.assert_any_call("decision-3", "call", outcome)
            aip.complete_resource_invocation.assert_any_call("decision-4", "call", outcome)
            aip.complete_resource_invocation.assert_any_call("decision-5", "call", outcome)
        assert [(call.resource_type, call.action, call.resource_identity) for call in calls] == expected_calls
        assert {call.run_id for call in calls} == {"run"}
        aip.complete_resource_invocation.assert_any_call("decision-1", "call", outcome)

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    @pytest.mark.parametrize("search_method", ["semantic_search", "full_text_search", "hybrid_search"])
    @patch("services.knowledge_retrieval_inner_service.DatasetRetrieval")
    def test_single_retrieval_authorizes_dataset_reranker_before_query(
        self, rag, sqlite_session, search_method: str
    ) -> None:
        dataset = _dataset(dataset_id=DATASET_1_ID, indexing_technique="high_quality")
        dataset.retrieval_model = {
            "search_method": search_method,
            "reranking_enable": True,
            "reranking_model": {
                "reranking_provider_name": "cohere",
                "reranking_model_name": "rerank-english-v3.0",
            },
        }
        _persist_state(sqlite_session, _app(), dataset)
        request = _build_request(
            dataset_ids=[DATASET_1_ID],
            retrieval={
                "mode": "single",
                "model": {"provider": "openai", "name": "gpt-4o-mini", "mode": "chat"},
            },
            authorization={"aip_session_id": "session", "invocation_id": "call", "run_id": "run"},
        )
        aip = create_autospec(AipSsoService, instance=True)
        aip.authorize_resource_invocation.side_effect = [
            AipRuntimeResourceDecision("decision-1", True, None),
            AipRuntimeResourceDecision("decision-2", True, None),
            AipRuntimeResourceDecision("decision-3", False, "denied"),
        ]

        with pytest.raises(InnerKnowledgeRetrieveAipDeniedError):
            InnerKnowledgeRetrievalService(aip).retrieve(request, sqlite_session)

        calls = [call.args[0] for call in aip.authorize_resource_invocation.call_args_list]
        assert [(call.resource_type, call.action, call.resource_identity) for call in calls] == [
            ("knowledge", "read", DATASET_1_ID),
            ("model", "invoke", "openai/gpt-4o-mini"),
            ("model", "invoke", "cohere/rerank-english-v3.0"),
        ]
        assert calls[-1].model_type == "rerank"
        rag.assert_not_called()

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    @patch("services.knowledge_retrieval_inner_service.DatasetRetrieval")
    def test_retrieve_maps_multiple_request_and_skips_enable_api_check(
        self,
        mock_rag_cls: MagicMock,
        sqlite_session: Session,
    ) -> None:
        request = _build_request()
        _persist_state(
            sqlite_session,
            _app(),
            _dataset(dataset_id=DATASET_1_ID, enable_api=False),
            _dataset(dataset_id=DATASET_2_ID, enable_api=True),
        )

        rag = MagicMock()
        rag.knowledge_retrieval.return_value = [_build_source()]
        rag.llm_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "prompt_unit_price": "0",
            "completion_unit_price": "0",
            "prompt_price_unit": "0.001",
            "completion_price_unit": "0.001",
            "prompt_price": "0",
            "completion_price": "0",
            "total_price": "0",
            "currency": "USD",
            "latency": 0,
            "time_to_first_token": None,
            "time_to_generate": None,
        }
        mock_rag_cls.return_value = rag

        response = InnerKnowledgeRetrievalService().retrieve(request, sqlite_session)

        rag_request = rag.knowledge_retrieval.call_args.kwargs["request"]
        assert rag_request.tenant_id == TENANT_ID
        assert rag_request.app_id == APP_ID
        assert rag_request.user_id == USER_ID
        assert rag_request.dataset_ids == [DATASET_1_ID, DATASET_2_ID]
        assert rag_request.query == "how to reset password"
        assert rag_request.retrieval_mode == "multiple"
        assert rag_request.top_k == 4
        assert rag_request.score_threshold == 0.25
        assert rag_request.reranking_model == {
            "reranking_provider_name": "cohere",
            "reranking_model_name": "rerank-english-v3.0",
        }
        assert rag_request.metadata_filtering_mode == "manual"
        assert rag_request.metadata_filtering_conditions is not None
        metadata_conditions = rag_request.metadata_filtering_conditions.model_dump(mode="python")
        assert metadata_conditions["logical_operator"] == "and"
        assert metadata_conditions["conditions"] is not None
        assert metadata_conditions["conditions"][0]["name"] == "category"
        assert rag_request.attachment_ids == ["attachment-1"]
        assert response.results[0].title == "FAQ.md"
        assert response.usage.currency == "USD"
        assert rag.knowledge_retrieval.call_args.kwargs["session"] is sqlite_session
        assert sqlite_session.in_transaction()

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    @patch("services.knowledge_retrieval_inner_service.DatasetRetrieval")
    def test_retrieve_maps_single_request(self, mock_rag_cls: MagicMock, sqlite_session: Session) -> None:
        request = _build_request(
            dataset_ids=[DATASET_1_ID],
            retrieval={
                "mode": "single",
                "model": {
                    "provider": "openai",
                    "name": "gpt-4o-mini",
                    "mode": "chat",
                    "completion_params": {"temperature": 0},
                },
            },
            metadata_filtering={
                "mode": "automatic",
                "model_config": {
                    "provider": "openai",
                    "name": "gpt-4o-mini",
                    "mode": "chat",
                    "completion_params": {"temperature": 0},
                },
            },
            attachment_ids=[],
        )
        _persist_state(sqlite_session, _app(), _dataset(dataset_id=DATASET_1_ID))

        rag = MagicMock()
        rag.knowledge_retrieval.return_value = list[object]()
        rag.llm_usage = {
            "prompt_tokens": 1,
            "completion_tokens": 2,
            "total_tokens": 3,
            "prompt_unit_price": "0",
            "completion_unit_price": "0",
            "prompt_price_unit": "0.001",
            "completion_price_unit": "0.001",
            "prompt_price": "0",
            "completion_price": "0",
            "total_price": "0",
            "currency": "USD",
            "latency": 1,
        }
        mock_rag_cls.return_value = rag

        InnerKnowledgeRetrievalService().retrieve(request, sqlite_session)

        rag_request = rag.knowledge_retrieval.call_args.kwargs["request"]
        assert rag_request.retrieval_mode == "single"
        assert rag_request.model_provider == "openai"
        assert rag_request.model_name == "gpt-4o-mini"
        assert rag_request.model_mode == "chat"
        assert rag_request.completion_params == {"temperature": 0}
        assert rag_request.metadata_filtering_mode == "automatic"
        assert rag_request.metadata_model_config is not None
        assert rag_request.metadata_model_config.provider == "openai"
        assert sqlite_session.in_transaction()

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    def test_retrieve_raises_when_app_missing(self, sqlite_session: Session) -> None:
        with pytest.raises(InnerKnowledgeRetrieveAppNotFoundError):
            InnerKnowledgeRetrievalService().retrieve(_build_request(), sqlite_session)
        assert sqlite_session.in_transaction()

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    def test_retrieve_raises_when_app_belongs_to_other_tenant(self, sqlite_session: Session) -> None:
        _persist_state(sqlite_session, _app(tenant_id=OTHER_TENANT_ID))

        with pytest.raises(InnerKnowledgeRetrieveAppTenantMismatchError):
            InnerKnowledgeRetrievalService().retrieve(_build_request(), sqlite_session)
        assert sqlite_session.in_transaction()

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    def test_retrieve_raises_when_dataset_missing(self, sqlite_session: Session) -> None:
        _persist_state(sqlite_session, _app(), _dataset(dataset_id=DATASET_1_ID))

        with pytest.raises(InnerKnowledgeRetrieveDatasetNotFoundError):
            InnerKnowledgeRetrievalService().retrieve(_build_request(), sqlite_session)
        assert sqlite_session.in_transaction()

    @pytest.mark.parametrize("sqlite_session", [(App, Dataset)], indirect=True)
    def test_retrieve_raises_when_dataset_belongs_to_other_tenant(self, sqlite_session: Session) -> None:
        _persist_state(
            sqlite_session,
            _app(),
            _dataset(dataset_id=DATASET_1_ID),
            _dataset(dataset_id=DATASET_2_ID, tenant_id=OTHER_TENANT_ID),
        )

        with pytest.raises(InnerKnowledgeRetrieveDatasetTenantMismatchError):
            InnerKnowledgeRetrievalService().retrieve(_build_request(), sqlite_session)
        assert sqlite_session.in_transaction()
