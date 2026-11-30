"""HTTP transport for the isolated AIP SSO application service."""

from urllib.parse import quote

from flask import jsonify, redirect, request
from flask_restx import Resource
from pydantic import BaseModel, Field, ValidationError
from werkzeug.exceptions import BadRequest, NotFound

from controllers.web import web_ns
from controllers.web.error import WebAppAuthRequiredError
from extensions.ext_application_services import application_services
from services.web_passport_service import WebPassportAuthenticationRequiredError, WebPassportNotFoundError

TRANSACTION_COOKIE = "aip_sso_transaction"
COOKIE_PATH = "/api/aip/sso"


class TicketExchangeRequest(BaseModel):
    ticket: str = Field(min_length=1)
    app_code: str = Field(min_length=1)
    redirect_url: str = Field(min_length=1)


@web_ns.route("/aip/sso/status")
class AipSsoStatusApi(Resource):
    def get(self):
        """Tell the shared sign-in page whether AIP owns this application."""
        try:
            return {"managed": application_services().aip_sso.managed(request.args.get("app_code", ""))}
        except WebPassportNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        except WebPassportAuthenticationRequiredError as exc:
            return {"managed": True, "message": str(exc)}


@web_ns.route("/aip/sso/login")
class AipSsoLoginApi(Resource):
    def get(self):
        """Start app-bound OAuth authorization."""
        try:
            location, state = application_services().aip_sso.login(
                request.args.get("app_code", ""),
                request.args.get("redirect_url", "/"),
            )
            response = redirect(location)
            response.set_cookie(
                TRANSACTION_COOKIE,
                state,
                max_age=300,
                httponly=True,
                secure=request.is_secure,
                samesite="Lax",
                path=COOKIE_PATH,
            )
            response.headers["Cache-Control"] = "no-store"
            return response
        except (ValueError, ValidationError) as exc:
            raise BadRequest("Invalid AIP login request") from exc
        except WebPassportNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        except WebPassportAuthenticationRequiredError as exc:
            raise WebAppAuthRequiredError(str(exc)) from exc


@web_ns.route("/aip/sso/callback")
class AipSsoCallbackApi(Resource):
    def get(self):
        """Complete authorization in the initiating browser and deliver a one-use ticket."""
        code, state = request.args.get("code"), request.args.get("state")
        if not code or not state:
            raise BadRequest("OAuth callback is incomplete")
        try:
            target, ticket = application_services().aip_sso.callback(
                code, state, request.cookies.get(TRANSACTION_COOKIE)
            )
        except (ValueError, ValidationError) as exc:
            raise BadRequest("Invalid AIP callback response") from exc
        except WebPassportNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        except WebPassportAuthenticationRequiredError as exc:
            raise WebAppAuthRequiredError(str(exc)) from exc
        response = redirect(f"/webapp-signin?redirect_url={quote(target, safe='')}#aip_ticket={quote(ticket)}")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


@web_ns.route("/aip/sso/exchange")
class AipSsoExchangeApi(Resource):
    def post(self):
        """Deliver credentials once after validating the transaction cookie and target."""
        try:
            payload = TicketExchangeRequest.model_validate(request.get_json())
            access_token, passport = application_services().aip_sso.exchange_ticket(
                payload.ticket, request.cookies.get(TRANSACTION_COOKIE), payload.app_code, payload.redirect_url
            )
        except (ValueError, ValidationError) as exc:
            raise BadRequest("Invalid AIP ticket exchange") from exc
        except WebPassportNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        except WebPassportAuthenticationRequiredError as exc:
            raise WebAppAuthRequiredError(str(exc)) from exc
        response = jsonify({"access_token": access_token, "passport": passport})
        response.delete_cookie(TRANSACTION_COOKIE, path=COOKIE_PATH, httponly=True, samesite="Lax")
        response.headers["Cache-Control"] = "no-store"
        return response
