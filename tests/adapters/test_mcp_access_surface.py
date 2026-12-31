# tests/adapters/test_mcp_access_surface.py

"""Manifest, scopes, credentials, probes and server assembly.

Everything here is an in-process call: no socket is opened, no token is
minted, and the mailbox store is the in-memory one.  A ``local`` deployment
additionally carries a real (throwaway) SQLite identity database, because its
credential verifier reads rows; ``agentplane`` needs none.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError
from rhosocial.agentplane import PRM_PATH
from rhosocial.agentplane.errors import ConfigurationError
from rhosocial.agentplane.security import Principal
from rhosocial.agentplane.security.identity import reset_current_principal, set_current_principal
from rhosocial.user.models.identity.token import AsyncLocalTokenVerifier

from rhosocial.email_tracker import __version__
from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    IdentitySystem,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.identity import BearerActorReader
from rhosocial.email_tracker.adapters.mcp.manifest import (
    AppManifestDocument,
    MailManifestBuilder,
)
from rhosocial.email_tracker.adapters.mcp.scopes import APP_ID, SCOPES, TOOL_SCOPES
from rhosocial.email_tracker.adapters.mcp.server import EmailTrackerServer
from rhosocial.email_tracker.adapters.mcp.service import (
    AsyncMailboxService,
    MailboxService,
)
from rhosocial.email_tracker.adapters.mcp.surface import MailSurface
from rhosocial.email_tracker.adapters.mcp.tools import (
    AsyncMailboxToolCatalog,
    MailboxToolCatalog,
)
from rhosocial.email_tracker.core.mailbox.memory import (
    AsyncInMemoryMailboxStore,
    InMemoryMailboxStore,
)
from tests.adapters.identity_support import IdentityEnvironment, LocalDeployment


class AsgiRecorder:
    """Collects the messages an ASGI app sends."""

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

    def json(self) -> dict[str, Any]:
        return json.loads(self.body)


class StubApp:
    """A terminal app standing in for the MCP endpoint."""

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b'{"error":"not_found"}'})


class AsgiProbe:
    """Drives an ASGI app directly, without a server."""

    @staticmethod
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    @classmethod
    async def get(cls, app: Any, path: str) -> AsgiRecorder:
        recorder = AsgiRecorder()
        scope = {"type": "http", "method": "GET", "path": path, "headers": []}
        await app(scope, cls.receive, recorder.send)
        return recorder


class UnreadyStore(AsyncInMemoryMailboxStore):
    """A store whose probe fails, to tell readiness apart from liveness."""

    async def count(self) -> int:
        raise RuntimeError("mailbox unavailable")


class TestScopes:
    def test_every_scope_is_namespaced_under_the_app_id(self) -> None:
        assert all(scope.startswith(f"{APP_ID}.") for scope in SCOPES)
        assert all(scope.rpartition(":")[2] in {"read", "write", "send"} for scope in SCOPES)

    def test_the_tool_map_covers_both_catalogs(self) -> None:
        sync_catalog = MailboxToolCatalog(MailboxService(InMemoryMailboxStore()))
        async_catalog = AsyncMailboxToolCatalog(AsyncMailboxService(AsyncInMemoryMailboxStore()))
        assert {entry.name for entry in sync_catalog.entries()} == set(TOOL_SCOPES)
        assert {entry.name for entry in async_catalog.entries()} == set(TOOL_SCOPES)

    def test_every_tool_scope_comes_from_the_vocabulary(self) -> None:
        declared = {scope for scope in TOOL_SCOPES.values() if scope}
        assert declared <= set(SCOPES)


class TestManifest:
    def test_document_matches_the_platform_contract(self) -> None:
        manifest = MailManifestBuilder(LocalDeployment.local()).build()
        assert manifest.schema_version == 1
        assert manifest.app_id == "mail"
        assert manifest.version == __version__
        assert manifest.default_language in manifest.languages
        assert {"en", "zh-CN", "ar", "fr", "ru", "es"} <= set(manifest.languages)
        assert manifest.entry_points["mcp"] == "http://testserver/mcp"
        assert manifest.health["live"] == "http://testserver/livez"
        assert manifest.health["ready"] == "http://testserver/readyz"
        assert manifest.identity.binding == "service_token"
        assert manifest.identity.audience == "mail"
        assert manifest.identity.scopes == SCOPES
        assert [item.name for item in manifest.permissions] == list(SCOPES)
        assert all(item.name.startswith("mail.") for item in manifest.permissions)
        assert manifest.capabilities == {"directory_snapshot": False}

    def test_document_carries_no_credential(self) -> None:
        settings = LocalDeployment.local(identity_session_secret=SecretStr("super-secret"))
        payload = MailManifestBuilder(settings).build()
        assert "super-secret" not in json.dumps(payload.model_dump(mode="json"))

    def test_app_id_must_match_the_platform_pattern(self) -> None:
        with pytest.raises(ValidationError):
            AppManifestDocument(
                app_id="Mail!",
                name="Email Tracker",
                version="1.0.0",
                languages=("en",),
                default_language="en",
                identity={"audience": "mail"},
            )

    def test_default_language_must_be_declared(self) -> None:
        with pytest.raises(ValidationError):
            AppManifestDocument(
                app_id="mail",
                name="Email Tracker",
                version="1.0.0",
                languages=("en",),
                default_language="fr",
                identity={"audience": "mail"},
            )

    def test_permissions_must_stay_in_the_app_namespace(self) -> None:
        with pytest.raises(ValidationError):
            AppManifestDocument(
                app_id="mail",
                name="Email Tracker",
                version="1.0.0",
                languages=("en",),
                default_language="en",
                identity={"audience": "mail"},
                permissions=({"name": "other.messages:read"},),
            )

    def test_entry_points_must_be_absolute_urls(self) -> None:
        with pytest.raises(ValidationError):
            AppManifestDocument(
                app_id="mail",
                name="Email Tracker",
                version="1.0.0",
                languages=("en",),
                default_language="en",
                identity={"audience": "mail"},
                entry_points={"mcp": "not-a-url"},
            )


class TestBearerActorReader:
    def test_reads_the_published_principal(self) -> None:
        principal = Principal(
            central_user_id="alice",
            client_id="web",
            scopes=frozenset(SCOPES),
        )
        reset = set_current_principal(principal)
        try:
            actor = BearerActorReader().actor()
        finally:
            reset_current_principal(reset)
        assert actor.subject == "alice"
        assert actor.client_id == "web"
        assert actor.scopes == tuple(sorted(SCOPES))


class TestMailSurface:
    @classmethod
    def surface(cls, store: Any = None, app: Any = None) -> MailSurface:
        return MailSurface(
            app if app is not None else StubApp(),
            MailManifestBuilder(LocalDeployment.local()).build(),
            store if store is not None else AsyncInMemoryMailboxStore(),
        )

    async def test_the_manifest_is_served_unauthenticated(self) -> None:
        response = await AsgiProbe.get(self.surface(), MailSurface.MANIFEST_PATH)
        assert response.status == 200
        payload = response.json()
        assert payload["app_id"] == "mail"
        assert payload["entry_points"]["mcp"].endswith("/mcp")

    async def test_livez_touches_nothing(self) -> None:
        response = await AsgiProbe.get(self.surface(store=UnreadyStore()), MailSurface.LIVE_PATH)
        assert response.status == 200
        assert response.json() == {"status": "ok"}

    async def test_readyz_probes_the_store(self) -> None:
        store = AsyncInMemoryMailboxStore()
        await store.append(b"From: a@example.com\n\nbody\n")
        response = await AsgiProbe.get(self.surface(store=store), MailSurface.READY_PATH)
        assert response.status == 200
        assert response.json() == {"status": "ok", "messages": 1}

    async def test_readyz_reports_unavailable(self) -> None:
        response = await AsgiProbe.get(self.surface(store=UnreadyStore()), MailSurface.READY_PATH)
        assert response.status == 503
        assert response.json() == {"status": "unavailable"}

    async def test_unknown_paths_delegate(self) -> None:
        response = await AsgiProbe.get(self.surface(), "/nope")
        assert response.status == 404


class TestServerAssembly:
    async def test_every_declared_tool_is_registered_with_typed_io(
        self, identity: IdentityEnvironment
    ) -> None:
        server = EmailTrackerServer(
            LocalDeployment.local(), AsyncInMemoryMailboxStore(), identity.database
        )
        tools = await server.mcp_server.list_tools()
        assert {tool.name for tool in tools} == set(TOOL_SCOPES)
        assert all(tool.output_schema is not None for tool in tools)
        by_name = {tool.name: tool for tool in tools}
        assert "query" in by_name["list_messages"].input_schema["properties"]
        assert "message" in by_name["delete_message"].input_schema["properties"]

    async def test_no_tool_accepts_an_identity_argument(
        self, identity: IdentityEnvironment
    ) -> None:
        server = EmailTrackerServer(
            LocalDeployment.local(), AsyncInMemoryMailboxStore(), identity.database
        )
        tools = await server.mcp_server.list_tools()
        for tool in tools:
            properties = tool.input_schema.get("properties", {})
            assert "user_id" not in properties
            assert "principal" not in properties
            assert "actor" not in properties

    async def test_the_local_credential_source_is_the_library_verifier(
        self, identity: IdentityEnvironment
    ) -> None:
        server = EmailTrackerServer(
            LocalDeployment.local(), AsyncInMemoryMailboxStore(), identity.database
        )
        assert isinstance(server.credential_source, AsyncLocalTokenVerifier)
        assert server.credential_source.metadata() is None

    async def test_local_mode_publishes_no_protected_resource_document(
        self, identity: IdentityEnvironment
    ) -> None:
        """One self-issued credential has no issuer to advertise, so the path is a 404."""
        server = EmailTrackerServer(
            LocalDeployment.local(), AsyncInMemoryMailboxStore(), identity.database
        )
        response = await AsgiProbe.get(server.asgi, PRM_PATH)
        assert response.status == 404
        assert response.json() == {"error": "not_found"}

    async def test_agentplane_mode_publishes_the_issuer(self) -> None:
        settings = MailServerSettings(
            identity_system=IdentitySystem.AGENTPLANE,
            identity_oauth=IdentityOAuthSettings(issuer="https://id.example.com/realms/rhosocial"),
            public_url="https://mail.example.com",
            allowed_hosts=("mail.example.com:*",),
        )
        server = EmailTrackerServer(settings, AsyncInMemoryMailboxStore())
        response = await AsgiProbe.get(server.asgi, PRM_PATH)
        assert response.status == 200
        document = response.json()
        assert document["resource"] == "https://mail.example.com/mcp"
        assert document["authorization_servers"] == ["https://id.example.com/realms/rhosocial"]
        assert sorted(document["scopes_supported"]) == sorted(SCOPES)


class TestSettings:
    def test_from_env_reads_the_namespace(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_BIND_HOST": "0.0.0.0",
                "EMAIL_TRACKER_BIND_PORT": "9000",
                "EMAIL_TRACKER_PUBLIC_URL": "https://mail.example.com",
                "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "env-secret",
                "EMAIL_TRACKER_IDENTITY_SESSION_SECURE": "true",
                "EMAIL_TRACKER_IDENTITY_SESSION_TTL_SECONDS": "900",
                "EMAIL_TRACKER_ALLOWED_HOSTS": "mail.example.com:*,proxy:*",
                "EMAIL_TRACKER_ALLOWED_ORIGINS": "https://mail.example.com",
            }
        )
        assert settings.bind_host == "0.0.0.0"
        assert settings.bind_port == 9000
        assert settings.public_url == "https://mail.example.com"
        assert settings.mcp_url == "https://mail.example.com/mcp"
        assert settings.identity_session_secret is not None
        assert settings.identity_session_secret.get_secret_value() == "env-secret"
        assert settings.identity_session_secure is True
        assert settings.identity_session_ttl_seconds == 900
        assert settings.effective_allowed_hosts() == ["mail.example.com:*", "proxy:*"]
        assert settings.effective_allowed_origins() == ["https://mail.example.com"]

    def test_from_env_requires_the_session_secret(self) -> None:
        with pytest.raises(ValidationError, match="IDENTITY_SESSION_SECRET"):
            MailServerSettings.from_env({})

    def test_from_env_derives_secure_from_the_public_scheme(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "secret",
                "EMAIL_TRACKER_PUBLIC_URL": "https://mail.example.com",
            }
        )
        assert settings.identity_session_secure is True

    def test_from_env_refuses_a_non_boolean_secure_flag(self) -> None:
        with pytest.raises(ConfigurationError, match="must be a boolean"):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "secret",
                    "EMAIL_TRACKER_IDENTITY_SESSION_SECURE": "maybe",
                }
            )

    def test_from_env_refuses_a_non_http_public_url(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "secret",
                    "EMAIL_TRACKER_PUBLIC_URL": "mail.example.com",
                }
            )

    def test_from_env_refuses_an_empty_cookie_name(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "secret",
                    "EMAIL_TRACKER_IDENTITY_SESSION_COOKIE": "a b",
                }
            )
