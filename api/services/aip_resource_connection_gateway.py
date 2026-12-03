"""Resolve runtime credentials into the URL/token contract supported by the AIP gateway."""

from urllib.parse import urlsplit

from pydantic import BaseModel, Field, HttpUrl, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from core.entities.mcp_provider import IdentityMode
from core.plugin.impl.model_runtime_factory import create_plugin_provider_manager
from graphon.model_runtime.entities.model_entities import ModelType
from services.aip_resource_connections import ConnectionUnavailableError, ResourceConnection
from services.tools.mcp_tools_manage_service import MCPToolManageService


class _ModelCredentials(BaseModel):
    api_key: str = Field(min_length=1, repr=False)
    endpoint_url: str = ""


class AIPResourceConnectionGateway:
    """Read tenant-scoped runtime configuration without modifying credentials or provider state."""

    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        """Accept the application session factory and retain it for scoped MCP reads."""
        self._session_factory = session_factory

    def model(
        self, *, tenant_id: str, provider: str, model: str, model_type: ModelType = ModelType.LLM
    ) -> ResourceConnection:
        """Resolve a configured model's current credentials; reject unsupported runtime semantics."""
        manager = create_plugin_provider_manager(tenant_id=tenant_id)
        configuration = manager.get_configurations(tenant_id=tenant_id).get(provider)
        if configuration is None:
            raise ConnectionUnavailableError("Dify 模型提供商未配置")
        setting = configuration.get_provider_model_setting(model_type=model_type, model=model)
        if setting and setting.load_balancing_enabled:
            raise ConnectionUnavailableError("当前网关连接协议暂不支持 Dify 模型多凭据负载均衡")
        try:
            credentials = configuration.get_current_credentials(model_type=model_type, model=model)
        except ValueError:
            raise ConnectionUnavailableError("Dify 模型当前凭据不可用，请检查模型状态与凭据策略") from None
        provider_name = configuration.provider.provider
        if provider_name == "langgenius/deepseek/deepseek":
            values = credentials or {}
            default_url = "https://api.deepseek.com"
        elif provider_name == "langgenius/openai/openai":
            values = {
                "api_key": (credentials or {}).get("openai_api_key"),
                "endpoint_url": (credentials or {}).get("openai_api_base") or "",
            }
            default_url = "https://api.openai.com/v1"
        elif provider_name == "langgenius/openai_api_compatible/openai_api_compatible":
            values = credentials or {}
            default_url = ""
        else:
            raise ConnectionUnavailableError("当前模型插件尚未适配网关连接配置")
        try:
            resolved = _ModelCredentials.model_validate(values)
            url = resolved.endpoint_url.strip() or default_url
            HttpUrl(url)
        except ValidationError:
            raise ConnectionUnavailableError("Dify 模型缺少有效的上游地址或 API Key") from None
        return ResourceConnection(url=url, token=resolved.api_key)

    def mcp(self, *, tenant_id: str, provider_id: str) -> ResourceConnection:
        """Read an owned MCP provider; support anonymous and static Bearer authentication."""
        with self._session_factory() as session:
            try:
                provider = MCPToolManageService(session).get_provider_entity_by_id(
                    provider_id=provider_id, tenant_id=tenant_id
                )
            except ValueError:
                raise ConnectionUnavailableError("Dify MCP 服务不存在或不属于当前 Workspace") from None
        if provider.identity_mode != IdentityMode.OFF:
            raise ConnectionUnavailableError("当前网关连接协议暂不支持 MCP 用户身份透传")
        headers = provider.decrypt_headers()
        credentials = provider.decrypt_credentials()
        if not headers and provider.authed and credentials:
            raise ConnectionUnavailableError("当前网关连接协议暂不支持 MCP OAuth 令牌续期，请配置静态 Bearer 认证")
        normalized = {key.lower(): value for key, value in headers.items()}
        if set(normalized) - {"authorization"}:
            raise ConnectionUnavailableError("当前网关连接协议暂不支持 MCP 自定义请求头")
        authorization = normalized.get("authorization", "")
        token = None
        if authorization:
            scheme, _, token = authorization.partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                raise ConnectionUnavailableError("当前网关连接协议仅支持 MCP 静态 Bearer 认证")
            token = token.strip()
        url = provider.decrypt_server_url()
        try:
            HttpUrl(url)
        except ValidationError:
            raise ConnectionUnavailableError("Dify MCP 服务地址无效") from None
        if urlsplit(url).username:
            raise ConnectionUnavailableError("当前网关连接协议暂不支持 MCP URL 用户认证")
        return ResourceConnection(url=url, token=token)
