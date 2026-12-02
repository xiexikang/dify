"""App-bound OAuth login and Passport lifecycle for AIP-managed Agents."""

import base64
import hashlib
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

from services.entities.passport_entities import WebAppRecord, WebPassportRequest, WebPassportResult
from services.web_passport_service import WebPassportAuthenticationRequiredError


@dataclass(frozen=True)
class AipClient:
    agent_id: int
    client_id: str
    client_secret: str
    external_agent_id: str


@dataclass(frozen=True)
class AipRuntimeResourceInvocation:
    session_id: str
    resource_type: str
    action: str
    resource_identity: str
    provider: str | None
    model_name: str | None
    app_id: str
    tenant_id: str
    end_user_id: str
    invocation_id: str
    conversation_id: str | None
    run_id: str
    trace_id: str | None
    model_type: str = "llm"


@dataclass(frozen=True)
class AipRuntimeResourceRoute:
    """A server-resolved gateway connection with an optional gateway-assigned resource UUID."""

    resource_id: int
    source_id: str
    source_type: str
    resource_uuid: str | None
    url: str = field(repr=False)
    method: str
    headers: dict[str, str] = field(repr=False)
    body: dict[str, Any] = field(repr=False)
    model_name: str | None = None
    info: dict[str, Any] = field(default_factory=dict, repr=False)
    transport: str | None = None


class AipRuntimeAuthorizationUnavailableError(RuntimeError):
    """Raised when AIP cannot resolve the runtime resource route."""


class AipSsoGateway(Protocol):
    """Infrastructure required by the AIP login lifecycle."""

    def app(self, app_code: str) -> WebAppRecord: ...
    def client(self, app: WebAppRecord) -> AipClient | None: ...
    def save(self, namespace: str, key: str, value: Mapping[str, Any], ttl: int) -> None: ...
    def read(self, namespace: str, key: str, *, consume: bool = False) -> dict[str, Any] | None: ...
    def exchange(self, client: AipClient, code: str, verifier: str) -> tuple[str, int]: ...
    def user(self, token: str, client: AipClient) -> str: ...
    def end_user(self, app: WebAppRecord, user_id: str) -> str: ...
    def verify(self, token: str) -> dict[str, Any]: ...
    def sign(self, claims: Mapping[str, Any]) -> str: ...
    def timestamp(self) -> int: ...
    def runtime_resource_route(
        self, token: str, invocation: AipRuntimeResourceInvocation, *, app_code: str
    ) -> AipRuntimeResourceRoute: ...


class AipSsoService:
    """Keep upstream credentials server-side and bind every token to its app."""

    def __init__(self, gateway: AipSsoGateway, authorize_url: str, redirect_uri: str, passport_ttl: int) -> None:
        self._gateway = gateway
        self._authorize_url = authorize_url
        self._redirect_uri = redirect_uri
        self._passport_ttl = passport_ttl

    def managed(self, app_code: str) -> bool:
        """Resolve current management state, including disabled binding denials."""
        return self._gateway.client(self._gateway.app(app_code)) is not None

    def login(self, app_code: str, redirect_url: str) -> tuple[str, str]:
        """Return the authorization URL and state for an HttpOnly transaction cookie."""
        target = urlsplit(redirect_url)
        if target.scheme or target.netloc or not target.path.startswith("/") or "\\" in redirect_url:
            raise ValueError("redirect_url must be a local path")
        app = self._gateway.app(app_code)
        if target.path.rstrip("/").split("/")[-1] != app.app_code:
            raise ValueError("redirect_url must identify this application")
        client = self._gateway.client(app)
        if client is None:
            raise ValueError("This application has no AIP binding")
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(32)
        self._gateway.save(
            "state",
            state,
            {
                "app_code": app_code,
                "app_id": app.app_id,
                "redirect_url": redirect_url,
                "client_id": client.client_id,
                "agent_id": client.agent_id,
                "verifier": verifier,
            },
            300,
        )
        return (
            f"{self._authorize_url}?{
                urlencode(
                    {
                        'response_type': 'code',
                        'client_id': client.client_id,
                        'redirect_uri': self._redirect_uri,
                        'state': state,
                        'code_challenge': challenge,
                        'code_challenge_method': 'S256',
                    }
                )
            }",
            state,
        )

    def callback(self, code: str, state: str, browser_binding: str | None) -> tuple[str, str]:
        """Require the initiating browser before consuming state and issuing a 60-second ticket."""
        if not browser_binding or not secrets.compare_digest(state, browser_binding):
            raise WebPassportAuthenticationRequiredError("AIP login browser binding mismatch")
        transaction = self._gateway.read("state", state, consume=True)
        if transaction is None:
            raise WebPassportAuthenticationRequiredError("AIP login state expired or already used")
        app = self._gateway.app(transaction["app_code"])
        client = self._gateway.client(app)
        if client is None or (app.app_id, client.agent_id, client.client_id) != (
            transaction["app_id"],
            transaction["agent_id"],
            transaction["client_id"],
        ):
            raise WebPassportAuthenticationRequiredError("AIP Agent binding changed")
        upstream_token, ttl = self._gateway.exchange(client, code, transaction["verifier"])
        user_id = self._gateway.user(upstream_token, client)
        end_user_id = self._gateway.end_user(app, user_id)
        session_id = secrets.token_urlsafe(32)
        expires_at = self._gateway.timestamp() + ttl
        claims = {
            "app_id": app.app_id,
            "app_code": app.app_code,
            "agent_id": client.agent_id,
            "client_id": client.client_id,
            "external_agent_id": client.external_agent_id,
            "user_id": user_id,
            "end_user_id": end_user_id,
            "session_id": session_id,
            "auth_type": "aip",
            "exp": expires_at,
        }
        self._gateway.save("session", session_id, {**claims, "upstream_token": upstream_token}, ttl)
        ticket = secrets.token_urlsafe(32)
        self._gateway.save(
            "ticket",
            ticket,
            {"claims": claims, "browser_binding": browser_binding, "redirect_url": transaction["redirect_url"]},
            60,
        )
        return transaction["redirect_url"], ticket

    def exchange_ticket(
        self, ticket: str, browser_binding: str | None, app_code: str, redirect_url: str
    ) -> tuple[str, str]:
        """Redeem once from the initiating browser for the exact application and return target."""
        delivery = self._gateway.read("ticket", ticket)
        if delivery is None:
            raise WebPassportAuthenticationRequiredError("AIP login ticket expired or already used")
        if (
            not browser_binding
            or not secrets.compare_digest(delivery["browser_binding"], browser_binding)
            or delivery["claims"]["app_code"] != app_code
            or delivery["redirect_url"] != redirect_url
        ):
            raise WebPassportAuthenticationRequiredError("AIP login ticket binding mismatch")
        delivery = self._gateway.read("ticket", ticket, consume=True)
        if delivery is None:
            raise WebPassportAuthenticationRequiredError("AIP login ticket expired or already used")
        app = self._gateway.app(app_code)
        claims = delivery["claims"]
        return (
            self._gateway.sign({**claims, "token_source": "webapp_login_token"}),
            self._issue(app, claims).access_token,
        )

    def issue(self, app: WebAppRecord, request: WebPassportRequest) -> WebPassportResult | None:
        """Recheck AIP permissions whenever a managed app requests a Passport."""
        client = self._gateway.client(app)
        if client is None:
            return None
        if not request.access_token:
            raise WebPassportAuthenticationRequiredError("AIP login required")
        claims = self._gateway.verify(request.access_token)
        self._require_binding(claims, app, client, "webapp_login_token")
        session = self._gateway.read("session", claims["session_id"])
        if session is None:
            raise WebPassportAuthenticationRequiredError("AIP session expired")
        user_id = self._gateway.user(session["upstream_token"], client)
        if (
            user_id != claims["user_id"]
            or session["end_user_id"] != claims["end_user_id"]
            or self._gateway.end_user(app, user_id) != claims["end_user_id"]
        ):
            raise WebPassportAuthenticationRequiredError("AIP session identity changed")
        return self._issue(app, claims)

    def validate_passport(self, claims: Mapping[str, Any], app_id: str, app_code: str) -> bool:
        """Honor issued Passport expiry while preventing anonymous managed access."""
        app = self._gateway.app(app_code)
        client = self._gateway.client(app)
        if client is None:
            if claims.get("auth_type") == "aip":
                raise WebPassportAuthenticationRequiredError("AIP Agent binding is unavailable")
            return False
        if app.app_id != app_id:
            raise WebPassportAuthenticationRequiredError("AIP Passport application mismatch")
        self._require_binding(claims, app, client, "webapp")
        return True

    def route_resource_invocation(self, invocation: AipRuntimeResourceInvocation) -> AipRuntimeResourceRoute:
        """Resolve a bound resource using the server-held app/user OAuth session.

        Session and caller identity must agree. The returned route carries the
        gateway credentials, where the actual request receives authorization
        and audit processing. Expired or mismatched sessions raise an auth error.
        """
        session = self._gateway.read("session", invocation.session_id)
        if session is None or session.get("session_id") != invocation.session_id:
            raise WebPassportAuthenticationRequiredError("AIP session expired")
        app = self._gateway.app(session["app_code"])
        if (
            session.get("auth_type") != "aip"
            or session.get("app_id") != invocation.app_id
            or session.get("end_user_id") != invocation.end_user_id
            or app.app_id != invocation.app_id
            or app.tenant_id != invocation.tenant_id
            or not session.get("upstream_token")
        ):
            raise WebPassportAuthenticationRequiredError("AIP session identity changed")
        return self._gateway.runtime_resource_route(session["upstream_token"], invocation, app_code=app.app_code)

    def _issue(self, app: WebAppRecord, claims: Mapping[str, Any]) -> WebPassportResult:
        now = self._gateway.timestamp()
        payload = {
            **claims,
            "iss": app.site_id,
            "sub": "Web API Passport",
            "token_source": "webapp",
            "granted_at": now,
            "exp": min(claims["exp"], now + self._passport_ttl),
        }
        return WebPassportResult(access_token=self._gateway.sign(payload))

    @staticmethod
    def _require_binding(claims: Mapping[str, Any], app: WebAppRecord, client: AipClient, source: str) -> None:
        expected = {
            "app_id": app.app_id,
            "app_code": app.app_code,
            "agent_id": client.agent_id,
            "client_id": client.client_id,
            "external_agent_id": client.external_agent_id,
            "auth_type": "aip",
            "token_source": source,
        }
        if any(claims.get(key) != value for key, value in expected.items()):
            raise WebPassportAuthenticationRequiredError("AIP login required for this application")
        if not all(claims.get(key) for key in ("user_id", "end_user_id", "session_id", "exp")):
            raise WebPassportAuthenticationRequiredError("AIP session is incomplete")
