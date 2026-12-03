ARG API_BASE_IMAGE=langgenius/dify-api:1.20.0
FROM ${API_BASE_IMAGE}
USER root
COPY api/services/aip_sso /app/api/services/aip_sso
COPY api/controllers/web/aip_sso.py /app/api/controllers/web/aip_sso.py
COPY api/controllers/web/wraps.py /app/api/controllers/web/wraps.py
COPY api/controllers/console/workspace/aip_resource_connections.py /app/api/controllers/console/workspace/aip_resource_connections.py
COPY api/services/aip_resource_connection_gateway.py /app/api/services/aip_resource_connection_gateway.py
COPY api/services/aip_resource_connections.py /app/api/services/aip_resource_connections.py
COPY api/services/web_passport_service.py /app/api/services/web_passport_service.py
COPY api/services/web_passport_gateways.py /app/api/services/web_passport_gateways.py
COPY api/services/web_authentication_adapters.py /app/api/services/web_authentication_adapters.py
COPY api/clients/agent_backend/request_builder.py /app/api/clients/agent_backend/request_builder.py
COPY api/controllers/inner_api/agent/tools.py /app/api/controllers/inner_api/agent/tools.py
COPY api/controllers/inner_api/agent/llm.py /app/api/controllers/inner_api/agent/llm.py
COPY api/controllers/inner_api/knowledge/retrieval.py /app/api/controllers/inner_api/knowledge/retrieval.py
COPY api/core/app/apps/agent_app/app_runner.py /app/api/core/app/apps/agent_app/app_runner.py
COPY api/core/app/apps/agent_app/runtime_request_builder.py /app/api/core/app/apps/agent_app/runtime_request_builder.py
COPY api/core/logging/context.py /app/api/core/logging/context.py
COPY api/core/mcp/client/streamable_client.py /app/api/core/mcp/client/streamable_client.py
COPY api/core/model_context.py /app/api/core/model_context.py
COPY api/core/model_manager.py /app/api/core/model_manager.py
COPY api/core/tools/custom_tool/tool.py /app/api/core/tools/custom_tool/tool.py
COPY api/core/workflow/nodes/agent_v2/runtime_request_builder.py /app/api/core/workflow/nodes/agent_v2/runtime_request_builder.py
COPY api/services/agent_llm_inner_service.py /app/api/services/agent_llm_inner_service.py
COPY api/services/agent_tool_inner_service.py /app/api/services/agent_tool_inner_service.py
COPY api/services/entities/agent_llm_inner.py /app/api/services/entities/agent_llm_inner.py
COPY api/services/entities/agent_tool_inner.py /app/api/services/entities/agent_tool_inner.py
COPY api/services/entities/knowledge_retrieval_inner.py /app/api/services/entities/knowledge_retrieval_inner.py
COPY api/services/errors/knowledge_retrieval.py /app/api/services/errors/knowledge_retrieval.py
COPY api/services/knowledge_retrieval_inner_service.py /app/api/services/knowledge_retrieval_inner_service.py
COPY dify-agent/src/dify_agent/adapters/llm/provider.py /tmp/aip_agent_llm_provider.py
COPY docker/aip-sso/patch_runtime.py /tmp/patch_aip_sso_runtime.py
RUN python /tmp/patch_aip_sso_runtime.py /app/api
USER dify
