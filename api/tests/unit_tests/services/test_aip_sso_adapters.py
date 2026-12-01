"""Validate AIP SSO responses against their transport schemas."""

import pytest

from services.aip_sso.adapters import AipSsoInfrastructure, ClientResponse
from services.aip_sso.service import AipRuntimeResourceInvocation
from services.web_passport_service import WebPassportAuthenticationRequiredError


def test_unmanaged_client_accepts_explicit_null_binding_fields():
    response = ClientResponse.model_validate(
        {
            "managed": False,
            "agentId": None,
            "clientId": None,
            "clientSecret": None,
            "appId": None,
            "appCode": None,
            "redirectUri": None,
            "publishedUrl": None,
        }
    )

    assert response.managed is False
    assert response.client_id is None
    assert response.client_secret is None
    assert response.app_id is None
    assert response.app_code is None
    assert response.redirect_uri is None


def test_runtime_resource_access_maps_invocation_to_aip_contract(mocker):
    infrastructure = object.__new__(AipSsoInfrastructure)
    infrastructure._base_url = "https://iam.example"
    infrastructure._secret = "service-secret"
    response = mocker.Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"code": 0, "data": {"allowed": True, "decisionId": "decision-1"}}
    request = mocker.patch("services.aip_sso.adapters.ssrf_proxy.make_request", return_value=response)
    invocation = AipRuntimeResourceInvocation(
        session_id="opaque-session",
        resource_type="model",
        action="invoke",
        resource_identity="provider/model-runtime/gpt-test",
        provider="provider/model-runtime",
        model_name="gpt-test",
        app_id="app-1",
        tenant_id="tenant-1",
        end_user_id="end-user-1",
        invocation_id="invocation-1",
        conversation_id="conversation-1",
        run_id="run-1",
        trace_id="trace-1",
        model_type="text-embedding",
    )

    decision = infrastructure.runtime_resource_access("oauth-token", invocation, app_code="agent-app")

    assert decision.allowed is True
    assert decision.decision_id == "decision-1"
    args, kwargs = request.call_args
    assert args == ("POST", "https://iam.example/agent/oauth2/runtime-resource-access")
    assert kwargs["headers"] == {
        "Authorization": "Bearer oauth-token",
        "X-AIP-Dify-Secret": "service-secret",
    }
    assert kwargs["json"] == {
        "resourceType": "model",
        "action": "invoke",
        "resourceIdentity": "provider/model-runtime/gpt-test",
        "provider": "provider/model-runtime",
        "modelName": "gpt-test",
        "modelType": "text-embedding",
        "appId": "app-1",
        "appCode": "agent-app",
        "tenantId": "tenant-1",
        "endUserId": "end-user-1",
        "conversationId": "conversation-1",
        "runId": "run-1",
        "invocationId": "invocation-1",
        "traceId": "trace-1",
    }


def test_aip_business_error_logs_only_response_code_and_message(mocker, caplog):
    infrastructure = object.__new__(AipSsoInfrastructure)
    infrastructure._base_url = "https://iam.example"
    response = mocker.Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"code": 401, "msg": "账号未登录"}
    mocker.patch("services.aip_sso.adapters.ssrf_proxy.make_request", return_value=response)

    with pytest.raises(WebPassportAuthenticationRequiredError):
        infrastructure._request("POST", "/runtime-resource-access", response_type=ClientResponse)

    assert "path=/runtime-resource-access code=401 message=账号未登录" in caplog.text
    assert "Authorization" not in caplog.text
    assert "service-secret" not in caplog.text
