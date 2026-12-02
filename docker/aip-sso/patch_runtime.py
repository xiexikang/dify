"""Apply AIP runtime hooks to the selected API image.

The image retains its existing application service assembly. Missing or changed
anchors fail the build so an upgraded image cannot silently omit SSO checks.
"""

import importlib.util
import sys
from pathlib import Path


def replace_once(source: str, before: str, after: str) -> str:
    if source.count(before) != 1:
        raise RuntimeError(f"Expected exactly one runtime anchor: {before!r}")
    return source.replace(before, after, 1)


def patch(root: Path) -> None:
    provider_spec = importlib.util.find_spec("dify_agent.adapters.llm.provider")
    if provider_spec is None or provider_spec.origin is None:
        raise RuntimeError("Could not locate the Agent LLM provider")
    provider_source = Path(__file__).with_name("aip_agent_llm_provider.py")
    Path(provider_spec.origin).write_text(
        provider_source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )

    execution_context_spec = importlib.util.find_spec(
        "dify_agent.layers.execution_context.configs"
    )
    if execution_context_spec is None or execution_context_spec.origin is None:
        raise RuntimeError("Could not locate the Agent execution-context config")
    execution_context = Path(execution_context_spec.origin)
    source = execution_context.read_text(encoding="utf-8")
    source = replace_once(
        source,
        '    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", arbitrary_types_allowed=True)',
        "    aip_session_id: str | None = Field(default=None, repr=False)\n\n"
        '    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", arbitrary_types_allowed=True)',
    )
    execution_context.write_text(source, encoding="utf-8", newline="\n")

    knowledge_config_spec = importlib.util.find_spec(
        "dify_agent.layers.knowledge.configs"
    )
    if knowledge_config_spec is None or knowledge_config_spec.origin is None:
        raise RuntimeError("Could not locate the Agent knowledge-layer config")
    knowledge_config = Path(knowledge_config_spec.origin)
    source = knowledge_config.read_text(encoding="utf-8")
    source = replace_once(
        source,
        '    execution_context: str = "execution_context"\n\n    sets: list[DifyKnowledgeSetConfig]',
        '    execution_context: str = "execution_context"\n'
        "    aip_session_id: str | None = Field(default=None, repr=False)\n\n"
        "    sets: list[DifyKnowledgeSetConfig]",
    )
    knowledge_config.write_text(source, encoding="utf-8", newline="\n")

    plugin_config_spec = importlib.util.find_spec(
        "dify_agent.layers.dify_plugin.configs"
    )
    if plugin_config_spec is None or plugin_config_spec.origin is None:
        raise RuntimeError("Could not locate the Agent plugin LLM config")
    plugin_config = Path(plugin_config_spec.origin)
    source = plugin_config.read_text(encoding="utf-8")
    source = replace_once(
        source,
        "    model: str\n    model_settings: ModelSettings | None = None",
        "    model: str\n"
        "    aip_session_id: str | None = Field(default=None, repr=False)\n"
        "    model_settings: ModelSettings | None = None",
    )
    plugin_config.write_text(source, encoding="utf-8", newline="\n")

    composition = root / "extensions/ext_application_services.py"
    source = composition.read_text(encoding="utf-8")
    source = replace_once(
        source,
        "from services.web_passport_service import WebPassportService",
        "from services.aip_resource_connection_gateway import AIPResourceConnectionGateway\n"
        "from services.aip_resource_connections import ResourceConnectionQuery\n"
        "from services.aip_sso.adapters import AipSsoInfrastructure\n"
        "from services.aip_sso.service import AipSsoService\n"
        "from services.web_passport_service import WebPassportService",
    )
    source = replace_once(
        source,
        "    web_passport: WebPassportService",
        "    aip_sso: AipSsoService\n    web_passport: WebPassportService",
    )
    source = replace_once(
        source,
        "class ApplicationServices:\n",
        "class ApplicationServices:\n    aip_resource_connections: ResourceConnectionQuery\n",
    )
    source = replace_once(
        source,
        "    return ApplicationServices(\n",
        "    return ApplicationServices(\n"
        "        aip_resource_connections=AIPResourceConnectionGateway(session_factory=database_client),\n",
    )
    source = replace_once(
        source,
        "    app_scoped_end_user_repository = AppScopedEndUserRepo(session_factory=database_client)\n",
        "    app_scoped_end_user_repository = AppScopedEndUserRepo(session_factory=database_client)\n"
        + SERVICE_BLOCK,
    )
    source = replace_once(
        source,
        "app_sessions=PassportWebAppSessionGateway(\n",
        "app_sessions=PassportWebAppSessionGateway(\n                aip=aip_sso,\n",
    )
    source = replace_once(
        source,
        "        web_passport=WebPassportService(\n",
        "        aip_sso=aip_sso,\n        web_passport=WebPassportService(\n            aip=aip_sso,\n",
    )
    composition.write_text(source, encoding="utf-8", newline="\n")
    feature = root / "configs/feature/__init__.py"
    source = feature.read_text(encoding="utf-8")
    source = replace_once(
        source,
        "\n\nclass AccountConfig",
        "\n" + CONFIG_BLOCK + "\n\nclass AccountConfig",
    )
    feature.write_text(source, encoding="utf-8", newline="\n")
    registry = root / "controllers/web/__init__.py"
    source = registry.read_text(encoding="utf-8")
    source = replace_once(
        source,
        "api.add_namespace(web_ns)",
        "from . import aip_sso as aip_sso\n\napi.add_namespace(web_ns)",
    )
    registry.write_text(source, encoding="utf-8", newline="\n")
    console_registry = root / "controllers/console/__init__.py"
    source = console_registry.read_text(encoding="utf-8")
    source = replace_once(
        source,
        "    from .workspace import (\n",
        "    from .workspace import (\n        aip_resource_connections,\n",
    )
    console_registry.write_text(source, encoding="utf-8", newline="\n")


SERVICE_BLOCK = """    aip_sso = AipSsoService(
        gateway=AipSsoInfrastructure(
            database=database_client,
            redis=redis,
            end_users=AppScopedEndUserService(end_users=app_scoped_end_user_repository),
            enabled=dify_config.AIP_SSO_ENABLED,
            base_url=dify_config.AIP_IAM_BASE_URL,
            service_secret=dify_config.AIP_SSO_SERVICE_SECRET,
            redirect_uri=dify_config.AIP_REDIRECT_URI,
        ),
        authorize_url=(
            dify_config.AIP_AUTHORIZE_URL or dify_config.AIP_IAM_BASE_URL.rstrip("/") + "/agent/oauth2/authorize"
        ),
        redirect_uri=dify_config.AIP_REDIRECT_URI,
        passport_ttl=int(dify_config.ACCESS_TOKEN_EXPIRE_MINUTES * 60),
    )
"""

CONFIG_BLOCK = """    AIP_SSO_ENABLED: bool = Field(default=False, description="Whether to enable AIP IAM SSO for web applications")
    AIP_IAM_BASE_URL: str = Field(default="", description="AIP IAM base URL")
    AIP_SSO_SERVICE_SECRET: str = Field(default="", description="AIP Dify client discovery shared secret")
    AIP_AUTHORIZE_URL: str = Field(default="", description="Browser-accessible AIP authorization URL")
    AIP_REDIRECT_URI: str = Field(default="", description="AIP OAuth callback URI")"""

if __name__ == "__main__":
    patch(Path(sys.argv[1]))
