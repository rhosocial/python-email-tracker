# src/rhosocial/email_tracker/adapters/web/oidc.py

"""OIDC browser login for agentplane mode (management pages only).

This does not issue MCP credentials. It only creates a browser session cookie
for the same owner identity (issuer+subject).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from rhosocial.email_tracker.adapters.mcp.config import MailServerSettings


@dataclass(frozen=True, slots=True)
class OidcSession:
    issuer: str
    subject: str
    email: str = ""
    name: str = ""
    exp: int = 0


@dataclass(frozen=True, slots=True)
class _TransientValue:
    value: str
    exp: int


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _sign_raw(secret: str, payload: dict[str, str | int]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    body = _b64url(raw)
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return body + "." + _b64url(sig)


def _verify_raw(secret: str, token: str) -> dict[str, Any] | None:
    try:
        body, sig = token.split(".", 1)
        expected = _b64url(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        if not isinstance(payload, dict):
            return None
        exp = payload.get("exp")
        if not isinstance(exp, int) or exp < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _sign_session(secret: str, session: OidcSession) -> str:
    return _sign_raw(secret, {"issuer": session.issuer, "subject": session.subject, "email": session.email, "name": session.name, "exp": session.exp})


def _verify_session(secret: str, token: str) -> OidcSession | None:
    payload = _verify_raw(secret, token)
    if payload is None:
        return None
    subject = payload.get("subject")
    issuer = payload.get("issuer")
    exp = payload.get("exp")
    if not isinstance(subject, str) or not subject or not isinstance(issuer, str) or not issuer or not isinstance(exp, int):
        return None
    email = payload.get("email")
    name = payload.get("name")
    return OidcSession(issuer=issuer, subject=subject, email=email if isinstance(email, str) else "", name=name if isinstance(name, str) else "", exp=exp)


def _sign_transient(secret: str, value: str, ttl_seconds: int) -> str:
    return _sign_raw(secret, {"v": value, "exp": int(time.time()) + ttl_seconds})


def _verify_transient(secret: str, token: str) -> _TransientValue | None:
    payload = _verify_raw(secret, token)
    if payload is None:
        return None
    value = payload.get("v")
    exp = payload.get("exp")
    if not isinstance(value, str) or not isinstance(exp, int):
        return None
    return _TransientValue(value=value, exp=exp)


class OidcBrowserAuth:
    def __init__(self, settings: MailServerSettings) -> None:
        self.settings = settings
        oauth = settings.identity_oauth
        if oauth is None:
            raise ValueError("oauth settings required")
        self.oauth = oauth
        secret = settings.identity_oauth_browser_session_secret or settings.identity_session_secret
        self.secret = secret.get_secret_value() if secret else ""
        self.cookie_name = settings.identity_session_cookie

    @property
    def enabled(self) -> bool:
        return bool(self.oauth.client_id and self.oauth.authorize_url and self.oauth.token_url and self.secret)

    def build_app(self) -> FastAPI:
        app = FastAPI(docs_url=None, redoc_url=None)

        @app.get("/auth/login")
        async def login(request: Request) -> Any:
            if not self.enabled:
                return HTMLResponse("OIDC browser login is not configured", status_code=501)
            state = secrets.token_urlsafe(24)
            nonce = secrets.token_urlsafe(24)
            verifier = secrets.token_urlsafe(48)
            challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
            redirect_uri = self.oauth.redirect_uri or str(request.url_for("callback"))
            next_url = request.query_params.get("next") or "/admin/mail"
            if not next_url.startswith("/"):
                next_url = "/admin/mail"
            params = {
                "response_type": "code",
                "client_id": self.oauth.client_id,
                "redirect_uri": redirect_uri,
                "scope": " ".join(self.oauth.browser_scopes),
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
            resp = RedirectResponse(self.oauth.authorize_url + "?" + urlencode(params), status_code=302)
            for name, value in (("oidc_state", state), ("oidc_nonce", nonce), ("oidc_verifier", verifier), ("oidc_next", next_url)):
                resp.set_cookie(name, _sign_transient(self.secret, value, 600), max_age=600, httponly=True, secure=self.settings.identity_session_secure, samesite="lax", path="/auth")
            return resp

        @app.get("/auth/callback")
        async def callback(request: Request) -> Any:
            if not self.enabled:
                return HTMLResponse("OIDC browser login is not configured", status_code=501)
            code = request.query_params.get("code")
            state = request.query_params.get("state")
            if not code or not state:
                return HTMLResponse("missing code/state", status_code=400)
            state_cookie = _verify_transient(self.secret, request.cookies.get("oidc_state", ""))
            verifier_cookie = _verify_transient(self.secret, request.cookies.get("oidc_verifier", ""))
            if state_cookie is None or state_cookie.value != state or verifier_cookie is None:
                return HTMLResponse("invalid state", status_code=400)
            redirect_uri = self.oauth.redirect_uri or str(request.url_for("callback"))
            data = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": self.oauth.client_id,
                "code_verifier": verifier_cookie.value,
            }
            if self.oauth.client_secret is not None:
                data["client_secret"] = self.oauth.client_secret.get_secret_value()
            async with httpx.AsyncClient(timeout=10.0) as client:
                token_resp = await client.post(self.oauth.token_url, data=data)
            if token_resp.status_code >= 400:
                return HTMLResponse("token exchange failed", status_code=401)
            token_data = token_resp.json()
            claims: dict[str, Any] = {}
            id_token = token_data.get("id_token")
            if isinstance(id_token, str) and id_token.count(".") >= 2:
                try:
                    payload = id_token.split(".")[1]
                    payload += "=" * (-len(payload) % 4)
                    parsed = json.loads(base64.urlsafe_b64decode(payload))
                    if isinstance(parsed, dict):
                        claims = parsed
                except Exception:
                    claims = {}
            subject = str(claims.get("sub") or "")
            issuer = str(claims.get("iss") or self.oauth.issuer)
            if not subject:
                return HTMLResponse("missing subject", status_code=401)
            session = OidcSession(
                issuer=issuer,
                subject=subject,
                email=str(claims.get("email") or ""),
                name=str(claims.get("name") or claims.get("preferred_username") or ""),
                exp=int(time.time()) + self.settings.identity_session_ttl_seconds,
            )
            next_cookie = _verify_transient(self.secret, request.cookies.get("oidc_next", ""))
            next_url = next_cookie.value if next_cookie is not None and next_cookie.value.startswith("/") else "/admin/mail"
            resp = RedirectResponse(next_url, status_code=302)
            resp.set_cookie(self.cookie_name, _sign_session(self.secret, session), max_age=self.settings.identity_session_ttl_seconds, httponly=True, secure=self.settings.identity_session_secure, samesite="lax", path="/")
            for name in ("oidc_state", "oidc_nonce", "oidc_verifier", "oidc_next"):
                resp.delete_cookie(name, path="/auth")
            return resp

        @app.post("/auth/logout")
        async def logout() -> Any:
            resp = RedirectResponse("/admin/mail", status_code=302)
            resp.delete_cookie(self.cookie_name, path="/")
            return resp

        return app

    def verify_cookie(self, token: str) -> OidcSession | None:
        return _verify_session(self.secret, token)

