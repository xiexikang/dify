import base64
import hashlib
import secrets
import time
from urllib.parse import quote, urlencode, urlparse

import httpx
from flask import redirect, request
from flask_restx import Resource
from sqlalchemy import select

from configs import dify_config
from core.app.public_runtime import published_app_filter
from core.db.session_factory import session_factory
from extensions.ext_application_services import application_services
from libs.passport import PassportService
from models.enums import AppStatus, EndUserType
from models.model import App, Site
from services.entities.passport_entities import WebPassportRequest
from controllers.web import web_ns


def _safe_redirect(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
        raise ValueError("redirect_url must be a local path")
    return value


def _app(app_code: str):
    with session_factory.create_session() as session:
        statement = (
            select(App)
            .join(Site, Site.app_id == App.id)
            .where(
                Site.code == app_code,
                Site.status == AppStatus.NORMAL,
                App.status == AppStatus.NORMAL,
                App.enable_site.is_(True),
                published_app_filter(),
            )
        )
        return session.scalar(statement)


def _configuration_ready() -> bool:
    return bool(
        dify_config.AIP_SSO_ENABLED
        and dify_config.AIP_IAM_BASE_URL
        and dify_config.AIP_CLIENT_ID
        and dify_config.AIP_CLIENT_SECRET
        and dify_config.AIP_REDIRECT_URI
    )


@web_ns.route("/aip/sso/login")
class AipSsoLoginApi(Resource):
    def get(self):
        if not _configuration_ready():
            return {"code": "AIP_SSO_DISABLED", "message": "AIP SSO is not configured"}, 404
        app_code = request.args.get("app_code", "").strip()
        redirect_url = _safe_redirect(request.args.get("redirect_url", "/"))
        if not app_code or _app(app_code) is None:
            return {"code": "APP_NOT_FOUND", "message": "Published web app was not found"}, 404

        verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = PassportService().issue({
            "app_code": app_code,
            "redirect_url": redirect_url,
            "verifier": verifier,
            "exp": int(time.time()) + 300,
        })
        query = urlencode({
            "response_type": "code",
            "client_id": dify_config.AIP_CLIENT_ID,
            "redirect_uri": dify_config.AIP_REDIRECT_URI,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return redirect(f"{dify_config.AIP_IAM_BASE_URL.rstrip('/')}/agent/oauth2/authorize?{query}")


@web_ns.route("/aip/sso/callback")
class AipSsoCallbackApi(Resource):
    def get(self):
        if not _configuration_ready():
            return {"code": "AIP_SSO_DISABLED", "message": "AIP SSO is not configured"}, 404
        code = request.args.get("code", "")
        state = request.args.get("state", "")
        if not code or not state:
            return {"code": "INVALID_CALLBACK", "message": "OAuth callback is incomplete"}, 400
        try:
            claims = PassportService().verify(state)
            app_code = claims["app_code"]
            redirect_url = _safe_redirect(claims["redirect_url"])
            app = _app(app_code)
            if app is None:
                return {"code": "APP_NOT_FOUND", "message": "Published web app was not found"}, 404
            token_response = httpx.post(
                f"{dify_config.AIP_IAM_BASE_URL.rstrip('/')}/agent/oauth2/token",
                json={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": dify_config.AIP_CLIENT_ID,
                    "client_secret": dify_config.AIP_CLIENT_SECRET,
                    "redirect_uri": dify_config.AIP_REDIRECT_URI,
                    "code_verifier": claims["verifier"],
                },
                timeout=10,
            )
            token_response.raise_for_status()
            token = token_response.json().get("data", {})
            access_token = token.get("access_token")
            if not access_token:
                return {"code": "AIP_TOKEN_FAILED", "message": "AIP token exchange failed"}, 502
            user_response = httpx.get(
                f"{dify_config.AIP_IAM_BASE_URL.rstrip('/')}/agent/oauth2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            user_response.raise_for_status()
            user = user_response.json().get("data", {})
            aip_user_id = str(user.get("userId", "")).strip()
            if not aip_user_id or str(user.get("clientId", "")) != dify_config.AIP_CLIENT_ID:
                return {"code": "AIP_USER_INVALID", "message": "AIP user is not valid for this Agent"}, 403
            end_user = application_services().app_scoped_end_users.commands.get_or_create_end_user_by_type(
                EndUserType.SERVICE_API,
                tenant_id=app.tenant_id,
                app_id=app.id,
                user_id=f"aip:{aip_user_id}",
            )
            login_token = PassportService().issue({
                "token_source": "webapp_login_token",
                "user_id": aip_user_id,
                "end_user_id": end_user.id,
                "session_id": f"aip:{aip_user_id}",
                "auth_type": "aip",
                "exp": int(time.time()) + int(dify_config.ACCESS_TOKEN_EXPIRE_MINUTES * 60),
            })
            passport = application_services().web_passport.issue(
                WebPassportRequest(app_code=app_code, user_session_id=None, access_token=login_token)
            ).access_token
            return _redirect_with_tokens(redirect_url, login_token, passport)
        except (KeyError, ValueError, httpx.HTTPError):
            return {"code": "AIP_CALLBACK_FAILED", "message": "AIP login callback failed"}, 502


def _redirect_with_tokens(redirect_url: str, access_token: str, passport: str):
    target = (
        "/webapp-signin?redirect_url="
        f"{quote(redirect_url, safe='')}&aip_access_token={quote(access_token)}&aip_passport={quote(passport)}"
    )
    return redirect(target)
