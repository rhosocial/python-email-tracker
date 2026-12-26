# tests/adapters/test_permissions_surface.py
"""The /admin/permissions surface: mounted, gated by signed-in session."""

from __future__ import annotations

from typing import Any

from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    IdentitySystem,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.manifest import MailManifestBuilder
from rhosocial.email_tracker.adapters.mcp.server import EmailTrackerServer
from rhosocial.email_tracker.adapters.web.permissions import build_permissions_web_app
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore
from tests.adapters.identity_support import IdentityEnvironment, LocalDeployment


class AsgiRecorder:
    def __init__(self) -> None:
        self.status = 0
        self.headers: list[tuple[bytes, bytes]] = []
        self.body = b""

    async def send(self, message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            self.status = int(message["status"])
            self.headers = list(message.get("headers", ()))
        elif message["type"] == "http.response.body":
            self.body += message.get("body", b"")

    def header(self, name: str) -> str:
        needle = name.lower().encode()
        for key, value in self.headers:
            if key.lower() == needle:
                return value.decode()
        return ""


class AsgiProbe:
    @staticmethod
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    @classmethod
    async def get(
        cls, app: Any, path: str, headers: list[tuple[bytes, bytes]] | None = None
    ) -> AsgiRecorder:
        recorder = AsgiRecorder()
        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": headers or [],
            "query_string": b"",
            "server": ("testserver", 80),
            "scheme": "http",
        }
        await app(scope, cls.receive, recorder.send)
        return recorder


async def test_permissions_page_redirects_anonymous_local_to_login(
    identity: IdentityEnvironment,
) -> None:
    server = EmailTrackerServer(
        LocalDeployment.local(), AsyncInMemoryMailboxStore(), identity.database
    )
    response = await AsgiProbe.get(server.asgi, "/admin/permissions/")
    # anonymous browser is redirected to the local login form
    assert response.status == 303
    assert response.header("location").startswith("/auth/login?next=")


async def test_permissions_page_renders_for_signed_in_session() -> None:
    # The page itself requires a session in scope (set by the session gate).
    # We call the app directly with a session present to prove the access rule.
    manifest = MailManifestBuilder(LocalDeployment.local()).build()
    app = build_permissions_web_app(
        manifest=manifest, login_url="/auth/login", identity_system="local"
    )
    recorder = AsgiRecorder()
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "query_string": b"",
        "server": ("testserver", 80),
        "scheme": "http",
        "state": {"mail_local_session": object()},
    }
    await app(scope, AsgiProbe.receive, recorder.send)
    assert recorder.status == 200
    text = recorder.body.decode()
    assert "mail.messages:read" in text
    assert "list_messages" in text
    assert "Not enumerated by this application" in text
    assert "any signed-in session" in text


async def test_permissions_page_is_401_in_agentplane_mode() -> None:
    # agentplane mode has no browser session; the page is mounted but gated.
    settings = MailServerSettings(
        identity_system=IdentitySystem.AGENTPLANE,
        identity_oauth=IdentityOAuthSettings(issuer="https://id.example.com/realms/rhosocial"),
        public_url="https://mail.example.com",
        allowed_hosts=("mail.example.com:*",),
    )
    server = EmailTrackerServer(settings, AsyncInMemoryMailboxStore())
    response = await AsgiProbe.get(server.asgi, "/admin/permissions/")
    assert response.status == 401
    text = response.body.decode().lower()
    assert "authenticated browser session" in text or "any signed-in session" in text
