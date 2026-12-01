"""Database, Redis, JWT and SSRF-aware AIP adapters."""

import json
import logging
import time
from collections.abc import Mapping
from typing import Any

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from werkzeug.exceptions import Unauthorized

from core.helper import ssrf_proxy
from core.tools.errors import ToolSSRFError
from extensions.ext_redis import RedisClientWrapper
from libs.passport import PassportService
from models.agent import Agent, AgentScope
from models.enums import EndUserType
from repositories.web_passport_repository import WebPassportRepository
from services.aip_sso.service import (
    AipClient,
    AipRuntimeAuthorizationUnavailableError,
    AipRuntimeResourceDecision,
    AipRuntimeResourceInvocation,
)
from services.app_scoped_end_user_service import AppScopedEndUserService
from services.entities.passport_entities import WebAppRecord
from services.web_passport_service import WebPassportAuthenticationRequiredError, WebPassportNotFoundError

logger = logging.getLogger(__name__)


class ClientResponse(BaseModel):
    """Unmanaged Agents may omit binding fields or return explicit nulls."""

    managed: bool
    agent_id: int | None = Field(default=None, alias="agentId")
    client_id: str | None = Field(default=None, alias="clientId")
    client_secret: str | None = Field(default=None, alias="clientSecret")
    app_id: str | None = Field(default=None, alias="appId")
    app_code: str | None = Field(default=None, alias="appCode")
    redirect_uri: str | None = Field(default=None, alias="redirectUri")


class TokenResponse(BaseModel):
    access_token: str = Field(min_length=1)
    expires_in: int = Field(gt=0)


class UserResponse(BaseModel):
    user_id: int | str = Field(alias="userId")
    agent_id: int = Field(alias="agentId")
    client_id: str = Field(alias="clientId")


class RuntimeResourceAccessResponse(BaseModel):
    allowed: bool
    decision_id: str = Field(alias="decisionId", min_length=1)
    reason: str | None = None


class AipSsoInfrastructure:
    """Own all I/O while the application service owns the login sequence."""

    def __init__(
        self,
        *,
        database: sessionmaker[Session],
        redis: RedisClientWrapper,
        end_users: AppScopedEndUserService,
        enabled: bool,
        base_url: str,
        service_secret: str,
        redirect_uri: str,
    ) -> None:
        self._database = database
        self._redis = redis
        self._end_users = end_users
        self._enabled = enabled
        self._base_url = base_url.rstrip("/")
        self._secret = service_secret
        self._redirect_uri = redirect_uri
        self._apps = WebPassportRepository(session_factory=database, generate_session_id=lambda: "")
        self._passport = PassportService()

    def app(self, app_code: str) -> WebAppRecord:
        """Resolve a current published App, Site and tenant."""
        app = self._apps.get_active_web_app(app_code)
        if app is None:
            raise WebPassportNotFoundError("Published application was not found")
        return app

    def client(self, app: WebAppRecord) -> AipClient | None:
        """Ask AIP whether the roster Agent is managed and currently usable."""
        if not self._enabled:
            return None
        with self._database() as session:
            agent_id = session.scalar(
                select(Agent.id).where(
                    Agent.tenant_id == app.tenant_id,
                    Agent.scope == AgentScope.ROSTER,
                    func.coalesce(Agent.backing_app_id, Agent.app_id) == app.app_id,
                )
            )
        if agent_id is None:
            return None
        data = self._request(
            "GET",
            "/dify-client",
            response_type=ClientResponse,
            params={
                "externalAgentId": agent_id,
                "appId": app.app_id,
                "appCode": app.app_code,
                "redirectUri": self._redirect_uri,
            },
            headers={"X-AIP-Dify-Secret": self._secret},
        )
        if not data.managed:
            return None
        if (
            data.agent_id is None
            or not data.client_id
            or not data.client_secret
            or (data.app_id, data.app_code, data.redirect_uri) != (app.app_id, app.app_code, self._redirect_uri)
        ):
            raise WebPassportAuthenticationRequiredError("AIP application binding is invalid")
        return AipClient(data.agent_id, data.client_id, data.client_secret, agent_id)

    def save(self, namespace: str, key: str, value: Mapping[str, Any], ttl: int) -> None:
        """Persist expiring OAuth state or session credentials."""
        self._redis.setex(f"aip:sso:{namespace}:{key}", ttl, json.dumps(dict(value)))

    def read(self, namespace: str, key: str, *, consume: bool = False) -> dict[str, Any] | None:
        """Consume state atomically so an OAuth callback can only succeed once."""
        redis_key = f"aip:sso:{namespace}:{key}"
        if consume:
            value = self._redis.eval(
                "local v=redis.call('GET',KEYS[1]); redis.call('DEL',KEYS[1]); return v",
                1,
                redis_key,
            )
        else:
            value = self._redis.get(redis_key)
        return json.loads(value) if value else None

    def exchange(self, client: AipClient, code: str, verifier: str) -> tuple[str, int]:
        """Exchange the code once, using this application's client and verifier."""
        data = self._request(
            "POST",
            "/token",
            response_type=TokenResponse,
            json={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client.client_id,
                "client_secret": client.client_secret,
                "redirect_uri": self._redirect_uri,
                "code_verifier": verifier,
            },
        )
        return data.access_token, data.expires_in

    def user(self, token: str, client: AipClient) -> str:
        """AIP userinfo also rechecks user, Agent and authorization status."""
        data = self._request(
            "GET",
            "/userinfo",
            response_type=UserResponse,
            headers={
                "Authorization": f"Bearer {token}",
            },
        )
        if (data.agent_id, data.client_id) != (client.agent_id, client.client_id) or not str(data.user_id).strip():
            raise WebPassportAuthenticationRequiredError("AIP user does not belong to this Agent")
        return str(data.user_id)

    def end_user(self, app: WebAppRecord, user_id: str) -> str:
        """Reuse Dify's app/tenant-scoped stable EndUser resolver."""
        return self._end_users.get_or_create_end_user_by_type(
            EndUserType.SERVICE_API,
            tenant_id=app.tenant_id,
            app_id=app.app_id,
            user_id=f"aip:{user_id}",
        ).id

    def verify(self, token: str) -> dict[str, Any]:
        """Translate JWT failures into the existing public authentication error."""
        try:
            return self._passport.verify(token)
        except Unauthorized as exc:
            raise WebPassportAuthenticationRequiredError("AIP login expired") from exc

    def sign(self, claims: Mapping[str, Any]) -> str:
        """Sign local login tokens and Passports with the deployment key."""
        return self._passport.issue(dict(claims))

    def timestamp(self) -> int:
        """Return current Unix seconds."""
        return int(time.time())

    def runtime_resource_access(
        self, token: str, invocation: AipRuntimeResourceInvocation, *, app_code: str
    ) -> AipRuntimeResourceDecision:
        data = self._request(
            "POST",
            "/runtime-resource-access",
            response_type=RuntimeResourceAccessResponse,
            headers={"Authorization": f"Bearer {token}", "X-AIP-Dify-Secret": self._secret},
            json={
                "resourceType": invocation.resource_type,
                "action": invocation.action,
                "resourceIdentity": invocation.resource_identity,
                "provider": invocation.provider,
                "modelName": invocation.model_name,
                "modelType": invocation.model_type,
                "appId": invocation.app_id,
                "appCode": app_code,
                "tenantId": invocation.tenant_id,
                "endUserId": invocation.end_user_id,
                "conversationId": invocation.conversation_id,
                "runId": invocation.run_id,
                "invocationId": invocation.invocation_id,
                "traceId": invocation.trace_id,
            },
            runtime_unavailable_error=AipRuntimeAuthorizationUnavailableError,
        )
        return AipRuntimeResourceDecision(data.decision_id, data.allowed, data.reason)

    def complete_runtime_resource_access(self, decision_id: str, invocation_id: str, outcome: str) -> None:
        try:
            response = ssrf_proxy.make_request(
                "POST",
                f"{self._base_url}/agent/oauth2/runtime-resource-access/completion",
                max_retries=0,
                timeout=10,
                headers={"X-AIP-Dify-Secret": self._secret},
                json={"decisionId": decision_id, "invocationId": invocation_id, "outcome": outcome},
            )
            response.raise_for_status()
            envelope = response.json()
            if not isinstance(envelope, dict) or envelope.get("code") != 0:
                raise WebPassportAuthenticationRequiredError("AIP denied resource invocation completion")
        except (httpx.HTTPError, ValueError, KeyError, ToolSSRFError) as exc:
            raise WebPassportAuthenticationRequiredError("AIP resource invocation audit is unavailable") from exc

    def _request[T: BaseModel](
        self,
        method: str,
        path: str,
        *,
        response_type: type[T],
        runtime_unavailable_error: type[RuntimeError] | None = None,
        **kwargs: Any,
    ) -> T:
        try:
            response = ssrf_proxy.make_request(
                method,
                f"{self._base_url}/agent/oauth2{path}",
                max_retries=0,
                timeout=10,
                **kwargs,
            )
            response.raise_for_status()
            envelope = response.json()
            if not isinstance(envelope, dict) or envelope.get("code") != 0:
                code = envelope.get("code") if isinstance(envelope, dict) else None
                message = envelope.get("msg") if isinstance(envelope, dict) else None
                if not isinstance(message, str):
                    message = ""
                logger.warning(
                    "AIP request returned a business error path=%s code=%s message=%s",
                    path,
                    code,
                    message.replace("\r", " ").replace("\n", " ")[:256],
                )
                raise WebPassportAuthenticationRequiredError("AIP denied access to this Agent")
            return response_type.model_validate(envelope["data"])
        except (httpx.HTTPError, ValueError, KeyError, ToolSSRFError) as exc:
            if runtime_unavailable_error is not None:
                raise runtime_unavailable_error("AIP runtime authorization is unavailable") from exc
            raise WebPassportAuthenticationRequiredError("AIP authentication service is unavailable") from exc
