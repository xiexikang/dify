"""Verify tenant-scoped connection resolution using persisted MCP configuration."""

import json
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session, sessionmaker

from core.entities.provider_configuration import ProviderConfiguration
from graphon.model_runtime.entities.model_entities import ModelType
from models.tools import MCPToolProvider
from services.aip_resource_connection_gateway import AIPResourceConnectionGateway
from services.aip_resource_connections import ConnectionUnavailableError, ResourceConnection

TENANT_ID = "3f0a1c4e-1f3d-4a4e-9a1f-2a6f8c5d0b11"
OTHER_TENANT_ID = "00000000-0000-4000-8000-000000000003"
PROVIDER_ID = "0b2bd1e4-3a7d-4a0b-9f2a-9b2d6f3c1e55"


@pytest.fixture
def gateway(sqlite_session_factory: sessionmaker[Session]) -> AIPResourceConnectionGateway:
    """Build the real query adapter with the test database session factory."""
    return AIPResourceConnectionGateway(session_factory=sqlite_session_factory)


@pytest.mark.parametrize(
    ("provider", "credentials", "url"),
    [
        ("langgenius/deepseek/deepseek", {"api_key": "secret"}, "https://api.deepseek.com"),
        ("langgenius/openai/openai", {"openai_api_key": "secret"}, "https://api.openai.com/v1"),
        (
            "langgenius/openai_api_compatible/openai_api_compatible",
            {"api_key": "secret", "endpoint_url": "https://models.example/custom/v1"},
            "https://models.example/custom/v1",
        ),
    ],
)
@pytest.mark.parametrize("model_type", [ModelType.LLM, ModelType.TEXT_EMBEDDING, ModelType.RERANK])
def test_model_resolves_runtime_credentials(
    gateway: AIPResourceConnectionGateway,
    provider: str,
    credentials: dict[str, str],
    url: str,
    model_type: ModelType,
) -> None:
    """Configured provider credentials resolve to the gateway URL/token contract."""
    configuration = MagicMock(spec=ProviderConfiguration)
    configuration.provider = MagicMock(provider=provider)
    configuration.get_provider_model_setting.return_value = None
    configuration.get_current_credentials.return_value = credentials
    with patch("services.aip_resource_connection_gateway.create_plugin_provider_manager") as manager:
        manager.return_value.get_configurations.return_value.get.return_value = configuration
        result = gateway.model(tenant_id=TENANT_ID, provider=provider, model="deepseek-v4-flash", model_type=model_type)
    assert result == ResourceConnection(url=url, token="secret")
    manager.assert_called_once_with(tenant_id=TENANT_ID)
    manager.return_value.get_configurations.assert_called_once_with(tenant_id=TENANT_ID)
    configuration.get_current_credentials.assert_called_once_with(model_type=model_type, model="deepseek-v4-flash")
    assert "secret" not in repr(result)
    assert url not in repr(result)


@pytest.mark.parametrize("failure", ["missing", "disabled", "load_balancing", "unsupported", "invalid"])
def test_model_unavailable_is_a_controlled_error(gateway: AIPResourceConnectionGateway, failure: str) -> None:
    """Unsupported or unavailable runtime state fails without exposing provider credentials."""
    configuration = MagicMock(spec=ProviderConfiguration)
    configuration.provider = MagicMock(
        provider="unsupported" if failure == "unsupported" else "langgenius/deepseek/deepseek"
    )
    configuration.get_provider_model_setting.return_value = (
        MagicMock(load_balancing_enabled=True) if failure == "load_balancing" else None
    )
    configuration.get_current_credentials.return_value = {} if failure == "invalid" else {"api_key": "secret"}
    if failure == "disabled":
        configuration.get_current_credentials.side_effect = ValueError("internal secret")
    with patch("services.aip_resource_connection_gateway.create_plugin_provider_manager") as manager:
        manager.return_value.get_configurations.return_value.get.return_value = (
            None if failure == "missing" else configuration
        )
        with pytest.raises(ConnectionUnavailableError) as error:
            gateway.model(tenant_id=TENANT_ID, provider="provider", model="model")
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("authorization", [None, "Bearer static-secret"])
def test_mcp_resolves_owned_provider(
    gateway: AIPResourceConnectionGateway, sqlite_session: Session, authorization: str | None
) -> None:
    """Persisted provider reads retain the full URL and optional static Bearer token."""
    provider = MCPToolProvider(
        name="MCP",
        server_identifier="mcp",
        server_url="https://mcp.example/private?key=url-secret",
        server_url_hash="hash",
        icon="icon",
        tenant_id=TENANT_ID,
        user_id="user-id",
        encrypted_headers=json.dumps({"Authorization": authorization}) if authorization else None,
    )
    provider.id = PROVIDER_ID
    sqlite_session.add(provider)
    sqlite_session.commit()
    with (
        patch("core.helper.encrypter.decrypt_token", side_effect=lambda _tenant, value: value) as decrypt,
        patch("core.tools.utils.encryption.create_provider_encrypter") as factory,
    ):
        factory.return_value = (MagicMock(decrypt=lambda values: values), MagicMock())
        result = gateway.mcp(tenant_id=TENANT_ID, provider_id=PROVIDER_ID)
    assert result.url == "https://mcp.example/private?key=url-secret"
    assert result.token == ("static-secret" if authorization else None)
    decrypt.assert_called_once_with(TENANT_ID, provider.server_url)
    assert "secret" not in repr(result)


def test_mcp_resolves_authenticated_anonymous_provider(
    gateway: AIPResourceConnectionGateway, sqlite_session: Session
) -> None:
    """A successfully-connected keyless MCP provider keeps an empty gateway token."""
    provider = MCPToolProvider(
        name="MCP",
        server_identifier="mcp",
        server_url="https://mcp.example/mcp",
        server_url_hash="hash",
        icon="icon",
        tenant_id=TENANT_ID,
        user_id="user-id",
        authed=True,
        identity_mode="off",
    )
    provider.id = PROVIDER_ID
    sqlite_session.add(provider)
    sqlite_session.commit()
    with (
        patch("core.helper.encrypter.decrypt_token", side_effect=lambda _tenant, value: value) as decrypt,
        patch("core.tools.utils.encryption.create_provider_encrypter") as factory,
    ):
        factory.return_value = (MagicMock(decrypt=lambda values: values), MagicMock())
        result = gateway.mcp(tenant_id=TENANT_ID, provider_id=PROVIDER_ID)
    assert result.url == "https://mcp.example/mcp"
    assert result.token is None
    decrypt.assert_called_once_with(TENANT_ID, provider.server_url)


def test_mcp_rejects_foreign_tenant(gateway: AIPResourceConnectionGateway, sqlite_session: Session) -> None:
    """A provider owned by another workspace cannot expose its connection."""
    provider = MCPToolProvider(
        name="MCP",
        server_identifier="mcp",
        server_url="encrypted",
        server_url_hash="hash",
        icon="icon",
        tenant_id=OTHER_TENANT_ID,
        user_id="user-id",
    )
    provider.id = PROVIDER_ID
    sqlite_session.add(provider)
    sqlite_session.commit()
    with patch("core.helper.encrypter.decrypt_token") as decrypt:
        with pytest.raises(ConnectionUnavailableError, match="不属于当前 Workspace"):
            gateway.mcp(tenant_id=TENANT_ID, provider_id=PROVIDER_ID)
    decrypt.assert_not_called()


@pytest.mark.parametrize(
    ("headers", "authed", "identity_mode", "credentials", "message"),
    [
        ({}, True, "off", {"client_id": "client"}, "OAuth"),
        ({}, False, "idp_token", {}, "身份透传"),
        ({"X-API-Key": "secret"}, False, "off", {}, "自定义请求头"),
        ({"Authorization": "Basic secret"}, False, "off", {}, "Bearer"),
    ],
)
def test_mcp_rejects_unsupported_authentication(
    gateway: AIPResourceConnectionGateway,
    sqlite_session: Session,
    headers: dict[str, str],
    authed: bool,
    identity_mode: str,
    credentials: dict[str, str],
    message: str,
) -> None:
    """Unsupported authentication fails before returning a partial connection."""
    provider = MCPToolProvider(
        name="MCP",
        server_identifier="mcp",
        server_url="https://mcp.example/mcp",
        server_url_hash="hash",
        icon="icon",
        tenant_id=TENANT_ID,
        user_id="user-id",
        authed=authed,
        identity_mode=identity_mode,
        encrypted_headers=json.dumps(headers),
        encrypted_credentials=json.dumps(credentials),
    )
    provider.id = PROVIDER_ID
    sqlite_session.add(provider)
    sqlite_session.commit()
    with patch("core.tools.utils.encryption.create_provider_encrypter") as factory:
        factory.return_value = (MagicMock(decrypt=lambda values: values), MagicMock())
        with pytest.raises(ConnectionUnavailableError, match=message):
            gateway.mcp(tenant_id=TENANT_ID, provider_id=PROVIDER_ID)
