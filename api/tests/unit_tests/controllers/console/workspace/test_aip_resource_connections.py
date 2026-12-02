"""Verify AIP connection query authorization, workspace forwarding and response caching."""

from collections.abc import Callable
from inspect import unwrap
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from flask import Flask
from werkzeug.exceptions import Forbidden

from controllers.console.workspace.aip_resource_connections import (
    MCPConnectionApi,
    ModelConnectionApi,
    ModelConnectionRequest,
    machine_admin_required,
)
from graphon.model_runtime.entities.model_entities import ModelType
from services.aip_resource_connections import ConnectionUnavailableError, ResourceConnection

MODULE = "controllers.console.workspace.aip_resource_connections"
PROVIDER_ID = UUID("0b2bd1e4-3a7d-4a0b-9f2a-9b2d6f3c1e55")


@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "Bearer console-session"])
def test_connection_queries_reject_console_sessions(
    app: Flask, config_overrides: Callable[..., None], authorization: str | None
) -> None:
    """Only the configured machine-admin bearer can reach the decorated view."""
    config_overrides(ADMIN_API_KEY_ENABLE=True, ADMIN_API_KEY="admin-key")
    view = MagicMock()
    headers = {"Cookie": "access_token=console-session"}
    if authorization:
        headers["Authorization"] = authorization
    with app.test_request_context(headers=headers):
        with pytest.raises(Forbidden):
            machine_admin_required(view)(object())
    view.assert_not_called()


def test_machine_admin_can_reach_view(app: Flask, config_overrides: Callable[..., None]) -> None:
    """A valid admin bearer retains the inner workspace authentication path."""
    config_overrides(ADMIN_API_KEY_ENABLE=True, ADMIN_API_KEY="admin-key")
    view = MagicMock(return_value="admitted")
    with app.test_request_context(headers={"Authorization": "Bearer admin-key"}):
        assert machine_admin_required(view)(object()) == "admitted"
    view.assert_called_once()


@pytest.mark.parametrize("kind", ["model", "mcp"])
@pytest.mark.parametrize("unavailable", [False, True])
def test_connection_response_preserves_workspace_and_prevents_caching(kind: str, unavailable: bool) -> None:
    """Controller queries forward trusted workspace scope and return controlled no-store responses."""
    query = MagicMock()
    method = query.model if kind == "model" else query.mcp
    if unavailable:
        method.side_effect = ConnectionUnavailableError("连接不可用")
    else:
        method.return_value = ResourceConnection(url="https://upstream.example/private", token="secret")
    with patch(f"{MODULE}.application_services", return_value=MagicMock(aip_resource_connections=query)):
        if kind == "model":
            body, status, headers = unwrap(ModelConnectionApi.post)(
                ModelConnectionApi(),
                tenant_id="workspace",
                args=ModelConnectionRequest(provider="provider", model="model"),
            )
            method.assert_called_once_with(
                tenant_id="workspace", provider="provider", model="model", model_type=ModelType.LLM
            )
        else:
            body, status, headers = unwrap(MCPConnectionApi.get)(
                MCPConnectionApi(), tenant_id="workspace", provider_id=PROVIDER_ID
            )
            method.assert_called_once_with(tenant_id="workspace", provider_id=str(PROVIDER_ID))
    assert headers == {"Cache-Control": "no-store"}
    assert status == (422 if unavailable else 200)
    assert body == (
        {"code": "aip_connection_unavailable", "message": "连接不可用"}
        if unavailable
        else {"url": "https://upstream.example/private", "token": "secret"}
    )
