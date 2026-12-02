"""Expose real upstream connections exclusively to authenticated machine administrators."""

from collections.abc import Callable
from functools import wraps
from typing import Concatenate
from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, Field
from werkzeug.exceptions import Forbidden

from controllers.common.schema import register_response_schema_models, register_schema_models
from controllers.console import console_ns
from controllers.console.wraps import model_validate, setup_required, with_current_tenant_id
from extensions.ext_application_services import application_services
from fields.base import ResponseModel
from graphon.model_runtime.entities.model_entities import ModelType
from libs.login import login_required
from libs.token import is_admin_api_key_request
from services.aip_resource_connections import ConnectionUnavailableError


class ModelConnectionRequest(BaseModel):
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    model_type: ModelType = ModelType.LLM


class ResourceConnectionResponse(ResponseModel):
    url: str = Field(repr=False)
    token: str | None = Field(repr=False)


register_schema_models(console_ns, ModelConnectionRequest)
register_response_schema_models(console_ns, ResourceConnectionResponse)


def machine_admin_required[T, **P, R](
    view: Callable[Concatenate[T, P], R],
) -> Callable[Concatenate[T, P], R]:
    """Require the configured admin API key before any connection query or request validation."""

    @wraps(view)
    def decorated(self: T, *args: P.args, **kwargs: P.kwargs) -> R:
        """Reject session-only requests; admitted calls retain their workspace login checks."""
        if not is_admin_api_key_request(request):
            raise Forbidden("AIP 连接配置接口需要管理员 API Key")
        return view(self, *args, **kwargs)

    return decorated


@console_ns.route("/workspaces/current/aip/resource-connections/model")
class ModelConnectionApi(Resource):
    @console_ns.expect(console_ns.models[ModelConnectionRequest.__name__])
    @console_ns.response(200, "Resolved model connection", console_ns.models[ResourceConnectionResponse.__name__])
    @machine_admin_required
    @setup_required
    @login_required
    @model_validate(ModelConnectionRequest)
    @with_current_tenant_id
    def post(self, tenant_id: str, args: ModelConnectionRequest):
        """Return the authenticated workspace's model connection; propagate sanitized resolution errors."""
        try:
            result = application_services().aip_resource_connections.model(
                tenant_id=tenant_id, provider=args.provider, model=args.model, model_type=args.model_type
            )
        except ConnectionUnavailableError as error:
            return {"code": "aip_connection_unavailable", "message": str(error)}, 422, {"Cache-Control": "no-store"}
        return (
            ResourceConnectionResponse(url=result.url, token=result.token).model_dump(),
            200,
            {"Cache-Control": "no-store"},
        )


@console_ns.route("/workspaces/current/aip/resource-connections/mcp/<uuid:provider_id>")
class MCPConnectionApi(Resource):
    @console_ns.response(200, "Resolved MCP connection", console_ns.models[ResourceConnectionResponse.__name__])
    @machine_admin_required
    @setup_required
    @login_required
    @with_current_tenant_id
    def get(self, tenant_id: str, provider_id: UUID):
        """Return an owned MCP connection with no-store headers; reject unsupported authentication."""
        try:
            result = application_services().aip_resource_connections.mcp(
                tenant_id=tenant_id, provider_id=str(provider_id)
            )
        except ConnectionUnavailableError as error:
            return {"code": "aip_connection_unavailable", "message": str(error)}, 422, {"Cache-Control": "no-store"}
        return (
            ResourceConnectionResponse(url=result.url, token=result.token).model_dump(),
            200,
            {"Cache-Control": "no-store"},
        )
