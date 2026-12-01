"""Exercise the actual OAuth lifecycle against in-memory external ports."""

import json
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest

from services.aip_sso.service import AipClient, AipRuntimeResourceDecision, AipRuntimeResourceInvocation, AipSsoService
from services.entities.passport_entities import WebAppRecord, WebPassportRequest
from services.web_passport_service import WebPassportAuthenticationRequiredError

APP = WebAppRecord(site_id="site", app_id="app", tenant_id="tenant", app_code="code")
OTHER = replace(APP, app_id="other-app", app_code="other-code")
CLIENT = AipClient(23, "client", "test-secret", "roster-agent")


class ExternalPorts:
    """Memory storage and AIP endpoint responses, with no login business logic."""

    def __init__(self):
        self.clients = {APP.app_id: CLIENT, OTHER.app_id: replace(CLIENT, agent_id=24, client_id="other")}
        self.values = {}
        self.users = {}
        self.current_user = "100"
        self.allowed = True
        self.now = 1000
        self.user_calls = 0
        self.runtime_invocations = []
        self.completions = []

    def app(self, app_code):
        return {APP.app_code: APP, OTHER.app_code: OTHER}[app_code]

    def client(self, app):
        return self.clients.get(app.app_id)

    def save(self, namespace, key, value, _ttl):
        self.values[namespace, key] = dict(value)

    def read(self, namespace, key, *, consume=False):
        return self.values.pop((namespace, key), None) if consume else self.values.get((namespace, key))

    def exchange(self, _client, code, verifier):
        assert code == "authorization-code"
        assert len(verifier) >= 43
        return "upstream-token", 7200

    def user(self, _token, _client):
        self.user_calls += 1
        if not self.allowed:
            raise WebPassportAuthenticationRequiredError("AIP denied access")
        return self.current_user

    def end_user(self, app, user_id):
        return self.users.setdefault((app.tenant_id, app.app_id, user_id), f"end-user-{len(self.users)}")

    def verify(self, token):
        return json.loads(token)

    def sign(self, claims):
        return json.dumps(dict(claims))

    def timestamp(self):
        return self.now

    def runtime_resource_access(self, _token, invocation, *, app_code):
        self.runtime_invocations.append((invocation, app_code))
        return AipRuntimeResourceDecision("decision-1", True, None)

    def complete_runtime_resource_access(self, decision_id, invocation_id, outcome):
        self.completions.append((decision_id, invocation_id, outcome))


@pytest.fixture
def domain():
    ports = ExternalPorts()
    return AipSsoService(ports, "https://aip/auth/authorize", "https://dify/api/aip/sso/callback", 3600), ports


def login(service, app=APP):
    location, browser_binding = service.login(app.app_code, f"/agent/{app.app_code}")
    state = parse_qs(urlsplit(location).query)["state"][0]
    target, ticket = service.callback("authorization-code", state, browser_binding)
    token, passport = service.exchange_ticket(ticket, browser_binding, app.app_code, target)
    return state, (target, token, passport)


def test_first_repeat_multiuser_and_multiapp_end_user_scope(domain):
    service, ports = domain
    _, (_, first, _) = login(service)
    _, (_, second, _) = login(service)
    assert json.loads(first)["end_user_id"] == json.loads(second)["end_user_id"]
    ports.current_user = "200"
    _, (_, different_user, _) = login(service)
    _, (_, different_app, _) = login(service, OTHER)
    identities = [json.loads(token)["end_user_id"] for token in (first, different_user, different_app)]
    assert len(set(identities)) == 3


def test_state_is_opaque_and_one_time(domain):
    service, ports = domain
    state, _ = login(service)
    assert "verifier" not in state
    with pytest.raises(WebPassportAuthenticationRequiredError, match="already used"):
        service.callback("authorization-code", state, state)


def test_callback_rejects_changed_client_binding(domain):
    service, ports = domain
    location, browser_binding = service.login(APP.app_code, "/agent/code")
    state = parse_qs(urlsplit(location).query)["state"][0]
    ports.clients[APP.app_id] = replace(CLIENT, client_id="replacement")
    with pytest.raises(WebPassportAuthenticationRequiredError, match="binding changed"):
        service.callback("authorization-code", state, browser_binding)


def test_cross_app_login_token_and_passport_are_rejected(domain):
    service, ports = domain
    _, (_, token, passport) = login(service)
    with pytest.raises(WebPassportAuthenticationRequiredError):
        service.issue(OTHER, WebPassportRequest(OTHER.app_code, None, token))
    with pytest.raises(WebPassportAuthenticationRequiredError):
        service.validate_passport(json.loads(passport), OTHER.app_id, OTHER.app_code)


def test_direct_anonymous_entry_is_blocked(domain):
    service, _ = domain
    with pytest.raises(WebPassportAuthenticationRequiredError, match="login required"):
        service.issue(APP, WebPassportRequest(APP.app_code, None, None))
    with pytest.raises(WebPassportAuthenticationRequiredError):
        service.validate_passport({"app_id": APP.app_id, "app_code": APP.app_code}, APP.app_id, APP.app_code)


def test_renewal_rechecks_permission_and_existing_passport_keeps_its_ttl(domain):
    service, ports = domain
    _, (_, token, passport) = login(service)
    assert json.loads(passport)["exp"] == ports.now + 3600
    ports.allowed = False
    with pytest.raises(WebPassportAuthenticationRequiredError, match="denied"):
        service.issue(APP, WebPassportRequest(APP.app_code, None, token))
    calls = ports.user_calls
    assert service.validate_passport(json.loads(passport), APP.app_id, APP.app_code)
    assert ports.user_calls == calls


def test_unmanaged_application_uses_existing_passport_path(domain):
    service, ports = domain
    ports.clients.clear()
    assert service.issue(APP, WebPassportRequest(APP.app_code, None, None)) is None
    assert not service.validate_passport({}, APP.app_id, APP.app_code)


def test_runtime_resource_authorization_uses_bound_session_and_completion(domain):
    service, ports = domain
    _, (_, _, passport) = login(service)
    claims = json.loads(passport)
    invocation = AipRuntimeResourceInvocation(
        session_id=claims["session_id"],
        resource_type="model",
        action="invoke",
        resource_identity="provider/model-runtime/gpt-test",
        provider="provider/model-runtime",
        model_name="gpt-test",
        app_id=APP.app_id,
        tenant_id=APP.tenant_id,
        end_user_id=claims["end_user_id"],
        invocation_id="invocation-1",
        conversation_id="conversation-1",
        run_id="run-1",
        trace_id="trace-1",
    )

    decision = service.authorize_resource_invocation(invocation)
    service.complete_resource_invocation(decision.decision_id, invocation.invocation_id, "succeeded")

    assert ports.runtime_invocations == [(invocation, APP.app_code)]
    assert ports.completions == [("decision-1", "invocation-1", "succeeded")]


def test_runtime_resource_authorization_rejects_mismatched_app_or_user(domain):
    service, _ = domain
    _, (_, _, passport) = login(service)
    claims = json.loads(passport)
    invocation = AipRuntimeResourceInvocation(
        session_id=claims["session_id"],
        resource_type="model",
        action="invoke",
        resource_identity="provider/model-runtime/gpt-test",
        provider="provider/model-runtime",
        model_name="gpt-test",
        app_id="another-app",
        tenant_id=APP.tenant_id,
        end_user_id=claims["end_user_id"],
        invocation_id="invocation-1",
        conversation_id=None,
        run_id="run-1",
        trace_id=None,
    )

    with pytest.raises(WebPassportAuthenticationRequiredError, match="identity changed"):
        service.authorize_resource_invocation(invocation)


@pytest.mark.parametrize(
    "target", ["https://evil/agent/code", "//evil/agent/code", "/agent/other-code", "/\\evil/code"]
)
def test_redirect_must_be_local_and_app_bound(domain, target):
    service, _ = domain
    with pytest.raises(ValueError, match="redirect_url"):
        service.login(APP.app_code, target)


@pytest.mark.parametrize("browser_binding", [None, "another-browser"])
def test_callback_rejects_wrong_browser_without_consuming_state(domain, browser_binding):
    service, _ = domain
    _, state = service.login(APP.app_code, "/agent/code")
    with pytest.raises(WebPassportAuthenticationRequiredError, match="browser binding"):
        service.callback("authorization-code", state, browser_binding)
    target, ticket = service.callback("authorization-code", state, state)
    assert service.exchange_ticket(ticket, state, APP.app_code, target)


@pytest.mark.parametrize(
    ("browser_binding", "app_code", "target"),
    [
        (None, "code", "/agent/code"),
        ("another-browser", "code", "/agent/code"),
        ("same-browser", "other-code", "/agent/code"),
        ("same-browser", "code", "/agent/other-code"),
    ],
)
def test_ticket_requires_same_browser_app_and_target(domain, browser_binding, app_code, target):
    service, _ = domain
    _, state = service.login(APP.app_code, "/agent/code")
    destination, ticket = service.callback("authorization-code", state, state)
    binding = state if browser_binding == "same-browser" else browser_binding
    with pytest.raises(WebPassportAuthenticationRequiredError, match="ticket binding"):
        service.exchange_ticket(ticket, binding, app_code, target)
    assert service.exchange_ticket(ticket, state, APP.app_code, destination)
    with pytest.raises(WebPassportAuthenticationRequiredError, match="already used"):
        service.exchange_ticket(ticket, state, APP.app_code, destination)
