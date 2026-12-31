# tests/adapters/test_local_identity.py

"""The standalone (``local``) identity system end to end, offline.

A real SQLite identity database (no PostgreSQL, no Keycloak, no browser): the
identity tables are created through the same named queries a deployment applies,
the library's sign-in page is mounted on the MCP ASGI app, and the session
cookie and local tokens are the library's real values.  The one invariant every
case checks is that identity is the credential's property: a disabled account,
a revoked token or a rotated password stops working everywhere at once.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from rhosocial.activerecord.backend.impl.postgres.dialect import PostgresDialect
from rhosocial.activerecord.backend.impl.sqlite.backend import AsyncSQLiteBackend
from rhosocial.activerecord.backend.impl.sqlite.config import SQLiteConnectionConfig
from rhosocial.activerecord.backend.impl.sqlite.dialect import SQLiteDialect
from rhosocial.activerecord.backend.named_expression import resolve_named_expression
from rhosocial.agentplane import PRM_PATH
from rhosocial.agentplane.errors import ConfigurationError
from rhosocial.agentplane.security import JwtTokenVerifier
from rhosocial.agentplane.shell.mcp import PROTOCOL_REVISION
from rhosocial.user.models.identity.token import AsyncLocalTokenVerifier

from rhosocial.email_tracker.adapters.mcp.config import MailServerSettings
from rhosocial.email_tracker.adapters.mcp.local_identity import (
    LocalIdentity,
    LocalIdentityDatabase,
    LocalIdentityLifespan,
    LocalIdentitySchema,
    LocalIdentityScope,
    LocalIdentitySessionGate,
)
from rhosocial.email_tracker.adapters.mcp.server import EmailTrackerServer, create_asgi_app
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore
from tests.adapters.identity_support import (
    PASSWORD,
    IdentityEnvironment,
    LocalDeployment,
)

READ = "mail.messages:read"
WRITE = "mail.messages:write"
CSRF = "RHOSOCIAL_CSRF"
SESSION = "RHOSOCIAL_SESSION"


class Apps:
    """Assemble the same application the process entry point assembles."""

    @staticmethod
    def local(identity: IdentityEnvironment, **overrides: Any) -> EmailTrackerServer:
        return EmailTrackerServer(
            LocalDeployment.local(**overrides),
            AsyncInMemoryMailboxStore(),
            identity.database,
        )

    @staticmethod
    def agentplane() -> EmailTrackerServer:
        return EmailTrackerServer(LocalDeployment.agentplane(), AsyncInMemoryMailboxStore())


class Phases:
    """The library's refusal codes, as the page renders them."""

    INVALID = "auth.invalid_credentials"
    DISABLED = "auth.user_disabled"
    CSRF = "auth.csrf_invalid"

    @staticmethod
    async def login(
        client: TestClient,
        *,
        username: str = "alice",
        password: str = PASSWORD,
        csrf: str | None = None,
    ) -> Any:
        """GET the form for its CSRF cookie, then submit it."""
        client.get("/auth/login")
        token = csrf if csrf is not None else client.cookies.get(CSRF)
        return client.post(
            "/auth/login",
            data={
                "username": username,
                "password": password,
                "csrf_token": token or "",
                "next": "/",
            },
            follow_redirects=False,
        )


class Mcp:
    """A ``tools/call`` in the SDK's modern single-exchange shape."""

    @staticmethod
    def body(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments or {},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": PROTOCOL_REVISION,
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }

    @classmethod
    def headers(cls, name: str, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "mcp-protocol-version": PROTOCOL_REVISION,
            "mcp-method": "tools/call",
            "mcp-name": name,
            "accept": "application/json, text/event-stream",
        }

    @classmethod
    def call(
        cls, client: TestClient, name: str, token: str, arguments: dict[str, Any] | None = None
    ) -> Any:
        return client.post(
            "/mcp",
            json=cls.body(name, arguments),
            headers=cls.headers(name, token),
        )

    @staticmethod
    def result(response: Any) -> dict[str, Any]:
        assert response.status_code == 200, response.text
        return dict(response.json()["result"])

    @staticmethod
    def text(result: dict[str, Any]) -> dict[str, Any]:
        return json.loads(result["content"][0]["text"])


class StateRecorder:
    """A terminal ASGI app that remembers the scope it was handed."""

    def __init__(self) -> None:
        self.scope: dict[str, Any] = {}

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.scope = scope
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})


class GateProbe:
    """Run the session gate over a terminal app and report what it published."""

    @staticmethod
    async def principal(identity: LocalIdentity, cookie: str, path: str = "/") -> Any:
        recorder = StateRecorder()
        gate = LocalIdentitySessionGate(recorder, identity)
        scoped = LocalIdentityScope(gate, identity.database)

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: Any) -> None:
            return None

        header = f"{identity.cookie_name}={cookie}" if cookie else ""
        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [(b"cookie", header.encode("latin-1"))] if header else [],
        }
        await scoped(scope, receive, send)
        return recorder.scope.get("state", {}).get(LocalIdentitySessionGate.STATE_KEY)


# ---- the page ----------------------------------------------------------------


class TestSignInPage:
    async def test_the_library_form_is_mounted_on_the_mcp_app(
        self, identity: IdentityEnvironment
    ) -> None:
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = client.get("/auth/login")

        assert response.status_code == 200
        assert 'action="/auth/login"' in response.text
        assert 'name="username"' in response.text
        assert 'name="password"' in response.text
        assert 'name="csrf_token"' in response.text
        assert 'href="/static/webui/tokens.css"' in response.text
        assert 'href="/static/webui/base.css"' in response.text

    async def test_the_page_speaks_the_readers_language_and_rtl(
        self, identity: IdentityEnvironment
    ) -> None:
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = client.get("/auth/login", headers={"accept-language": "ar"})

        assert response.status_code == 200
        assert 'dir="rtl"' in response.text

    async def test_the_shared_stylesheets_are_served_by_this_process(
        self, identity: IdentityEnvironment
    ) -> None:
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = client.get("/static/webui/tokens.css")

        assert response.status_code == 200
        assert "--" in response.text


# ---- the session -------------------------------------------------------------


class TestSession:
    async def test_a_username_login_sets_the_cookie_and_the_gate_verifies_it(
        self, identity: IdentityEnvironment
    ) -> None:
        user_id = await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            submitted = await Phases.login(client)
            cookie = client.cookies.get(SESSION)

        assert submitted.status_code == 303
        assert submitted.headers["location"] == "/"
        assert cookie
        session = await GateProbe.principal(server.identity, cookie)
        assert session is not None
        assert session.subject == str(user_id)

    async def test_a_wrong_password_is_refused_with_the_library_code(
        self, identity: IdentityEnvironment
    ) -> None:
        await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = await Phases.login(client, password="not the password")
            cookie = client.cookies.get(SESSION)

        assert response.status_code == 401
        assert Phases.INVALID in response.text
        assert not cookie

    async def test_the_account_id_is_not_a_login_name(self, identity: IdentityEnvironment) -> None:
        """The form asks for ``user_infos.username``, never the numeric row id."""
        user_id = await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = await Phases.login(client, username=str(user_id))
            cookie = client.cookies.get(SESSION)

        assert response.status_code == 401
        assert Phases.INVALID in response.text
        assert not cookie

    async def test_a_disabled_account_cannot_sign_in(self, identity: IdentityEnvironment) -> None:
        user_id = await identity.create_account()
        await identity.disable(user_id)
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = await Phases.login(client)
            cookie = client.cookies.get(SESSION)

        assert response.status_code == 403
        assert Phases.DISABLED in response.text
        assert not cookie

    async def test_a_disabled_account_retires_a_live_cookie(
        self, identity: IdentityEnvironment
    ) -> None:
        """A cookie signed while active does not outlive the profile's status."""
        user_id = await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            assert (await Phases.login(client)).status_code == 303
            cookie = client.cookies.get(SESSION)
            await identity.disable(user_id)
            again = client.get("/auth/login")

        assert cookie
        assert again.status_code == 200  # the form, not a redirect: the cookie is gone
        assert await GateProbe.principal(server.identity, cookie) is None

    async def test_a_password_rotation_revokes_the_session(
        self, identity: IdentityEnvironment
    ) -> None:
        user_id = await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            assert (await Phases.login(client)).status_code == 303
            cookie = client.cookies.get(SESSION)
            await identity.rotate_password(user_id)

        assert cookie
        assert await GateProbe.principal(server.identity, cookie) is None

    async def test_a_missing_csrf_token_is_refused(self, identity: IdentityEnvironment) -> None:
        await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = await Phases.login(client, csrf="")
            cookie = client.cookies.get(SESSION)

        assert response.status_code == 403
        assert Phases.CSRF in response.text
        assert not cookie

    async def test_the_sign_out_clears_the_session_cookie(
        self, identity: IdentityEnvironment
    ) -> None:
        await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            await Phases.login(client)
            response = client.post(
                "/auth/logout",
                data={"csrf_token": client.cookies.get(CSRF)},
                follow_redirects=False,
            )
            cookie = client.cookies.get(SESSION)

        assert response.status_code == 303
        assert response.headers["location"] == "/auth/login"
        assert not cookie

    async def test_the_session_cookie_is_host_only_and_http_only(
        self, identity: IdentityEnvironment
    ) -> None:
        await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            submitted = await Phases.login(client)

        cookie = submitted.headers.get("set-cookie")
        assert cookie is not None
        assert "Domain=" not in cookie
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie


# ---- the token ---------------------------------------------------------------


class TestLocalTokens:
    async def test_a_token_authorises_an_mcp_call(self, identity: IdentityEnvironment) -> None:
        user_id = await identity.create_account()
        token = await identity.issue(user_id, (READ,))
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = Mcp.call(client, "whoami", token)

        payload = Mcp.text(Mcp.result(response))
        assert payload["actor"]["subject"] == str(user_id)
        assert payload["actor"]["scopes"] == [READ]
        assert payload["actor"]["client_id"] == "self"

    async def test_an_unknown_token_is_unauthorised(self, identity: IdentityEnvironment) -> None:
        await identity.create_account()
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = Mcp.call(client, "whoami", "not-an-issued-token")

        assert response.status_code == 401

    async def test_the_session_and_a_token_name_the_same_account(
        self, identity: IdentityEnvironment
    ) -> None:
        """A browser and a machine credential for one account are one subject."""
        user_id = await identity.create_account()
        token = await identity.issue(user_id, (READ,))
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            assert (await Phases.login(client)).status_code == 303
            cookie = client.cookies.get(SESSION)
            call = Mcp.call(client, "whoami", token)

        session = await GateProbe.principal(server.identity, cookie)
        assert session is not None
        assert session.subject == Mcp.text(Mcp.result(call))["actor"]["subject"] == str(user_id)

    async def test_a_read_token_reaches_a_read_tool_and_not_a_write_tool(
        self, identity: IdentityEnvironment
    ) -> None:
        user_id = await identity.create_account()
        token = await identity.issue(user_id, (READ,))
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            read = Mcp.call(client, "list_messages", token, {"query": {}})
            write = Mcp.call(client, "append_message", token, {"raw": "x"})

        assert read.status_code == 200
        assert write.status_code == 403

    async def test_a_revoked_token_is_unauthorised(self, identity: IdentityEnvironment) -> None:
        user_id = await identity.create_account()
        token = await identity.issue(user_id, (READ,))
        await identity.revoke(token)
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = Mcp.call(client, "whoami", token)

        assert response.status_code == 401

    async def test_an_expired_token_is_unauthorised(self, identity: IdentityEnvironment) -> None:
        user_id = await identity.create_account()
        token = await identity.issue_expired(user_id, (READ,))
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = Mcp.call(client, "whoami", token)

        assert response.status_code == 401

    async def test_a_disabled_account_revokes_its_token(
        self, identity: IdentityEnvironment
    ) -> None:
        """The verifier re-reads the same status the form does."""
        user_id = await identity.create_account()
        token = await identity.issue(user_id, (READ,))
        await identity.disable(user_id)
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = Mcp.call(client, "whoami", token)

        assert response.status_code == 401

    async def test_the_verifier_stamps_this_deployment_s_resource(
        self, identity: IdentityEnvironment
    ) -> None:
        user_id = await identity.create_account()
        token = await identity.issue(user_id, (READ,))
        server = Apps.local(identity)
        async with identity.database.connection():
            principal = await server.credential_source.verify(token)
            sdk_view = await server.credential_source.verify_token(token)

        expected = f"{LocalDeployment.PUBLIC_URL}/mcp"
        assert principal is not None
        assert principal.subject == str(user_id)
        assert principal.scopes == frozenset({READ})
        assert principal.resource == expected
        assert sdk_view is not None
        assert sdk_view.resource == expected
        assert sdk_view.subject == str(user_id)

    async def test_the_same_instance_serves_the_sdk_and_the_framework(
        self, identity: IdentityEnvironment
    ) -> None:
        server = Apps.local(identity)
        assert isinstance(server.credential_source, AsyncLocalTokenVerifier)
        assert server.mcp_server._token_verifier is server.credential_source  # noqa: SLF001

    async def test_a_foreign_scope_is_inert(self, identity: IdentityEnvironment) -> None:
        """The vocabulary is closed: a scope no tool names cannot satisfy a check."""
        user_id = await identity.create_account()
        token = await identity.issue(user_id, ("unrelated.thing:read",))
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = Mcp.call(client, "list_messages", token, {"query": {}})

        assert response.status_code == 403


# ---- discovery ---------------------------------------------------------------


class TestDiscovery:
    async def test_local_answers_the_protected_resource_document_with_404(
        self, identity: IdentityEnvironment
    ) -> None:
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = client.get(PRM_PATH)

        assert response.status_code == 404
        assert response.json() == {"error": "not_found"}

    async def test_agentplane_still_answers_it_with_200(self) -> None:
        server = Apps.agentplane()
        with TestClient(server.asgi, base_url=LocalDeployment.AGENTPLANE_URL) as client:
            response = client.get(PRM_PATH)

        assert response.status_code == 200
        document = response.json()
        assert document["authorization_servers"] == [LocalDeployment.ISSUER]
        assert document["scopes_supported"] == ["mail.messages:read", "mail.messages:send", "mail.messages:write"]


# ---- agentplane stays untouched ---------------------------------------------


class TestAgentplaneNeverBuildsLocal:
    async def test_the_jwks_verifier_is_the_only_one_built(self, monkeypatch: Any) -> None:
        def refuse(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("the local identity system was constructed in agentplane mode")

        monkeypatch.setattr(LocalIdentity, "__init__", refuse)
        server = Apps.agentplane()

        assert server.identity is None
        assert isinstance(server.credential_source, JwtTokenVerifier)

    async def test_no_local_routes_are_mounted(self) -> None:
        server = Apps.agentplane()
        with TestClient(server.asgi, base_url=LocalDeployment.AGENTPLANE_URL) as client:
            response = client.get("/auth/login")

        assert response.status_code == 404


# ---- the configured database -------------------------------------------------


class TestConfiguredDatabase:
    """The deployment's database block: the family's ``<BRAND>_APP_DB_*`` names."""

    @staticmethod
    def env(**overrides: str) -> dict[str, str]:
        values = {
            "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": LocalDeployment.SECRET,
            "EMAIL_TRACKER_DB_HOST": "db.example.test",
            "EMAIL_TRACKER_DB_NAME": "mail",
            "EMAIL_TRACKER_DB_USER": "mail",
        }
        values.update(overrides)
        return values

    def test_from_env_reads_the_block_and_its_defaults(self) -> None:
        settings = MailServerSettings.from_env(self.env())
        database = settings.identity_db

        assert database is not None
        assert database.host == "db.example.test"
        assert database.name == "mail"
        assert database.user == "mail"
        assert database.password is None
        assert database.port == 5432
        assert database.schema_name == "mail"
        assert (database.pool_min, database.pool_max) == (1, 8)

    def test_every_coordinate_can_be_configured(self) -> None:
        settings = MailServerSettings.from_env(
            self.env(
                EMAIL_TRACKER_DB_PORT="6543",
                EMAIL_TRACKER_DB_PASSWORD="a-password",
                EMAIL_TRACKER_DB_SCHEMA="mail_identity",
                EMAIL_TRACKER_DB_POOL_MIN="2",
                EMAIL_TRACKER_DB_POOL_MAX="6",
            )
        )
        database = settings.identity_db

        assert database is not None
        assert database.port == 6543
        assert database.password is not None
        assert database.password.get_secret_value() == "a-password"
        assert database.schema_name == "mail_identity"
        assert (database.pool_min, database.pool_max) == (2, 6)

    def test_a_partial_block_is_refused_and_names_the_missing_variables(self) -> None:
        with pytest.raises(ConfigurationError, match="DB_NAME"):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": LocalDeployment.SECRET,
                    "EMAIL_TRACKER_DB_HOST": "db.example.test",
                }
            )

    def test_a_schema_name_must_be_an_identifier(self) -> None:
        with pytest.raises(ValidationError, match="schema name"):
            LocalDeployment.database(schema_name="Mail Schema")

    def test_the_connection_names_the_schema_and_pins_utc(self) -> None:
        configuration = LocalDeployment.database().connection_config()

        assert configuration.username == "mail"
        assert configuration.database == "mail"
        assert configuration.default_schema == "mail"
        assert configuration.options["search_path"] == "mail,public"
        assert configuration.options["timezone"] == "UTC"

    def test_no_block_is_a_configuration_error_at_assembly(self) -> None:
        settings = LocalDeployment.local()
        assert settings.identity_db is None
        with pytest.raises(ConfigurationError, match="DB_HOST"):
            EmailTrackerServer(settings, AsyncInMemoryMailboxStore())

    def test_the_zero_argument_factory_reports_it_too(self, monkeypatch: Any) -> None:
        for name in self.env():
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("EMAIL_TRACKER_IDENTITY_SYSTEM", "local")
        monkeypatch.setenv("EMAIL_TRACKER_IDENTITY_SESSION_SECRET", "a-secret")
        with pytest.raises(ConfigurationError, match="DB_HOST"):
            create_asgi_app()

    def test_the_zero_argument_factory_starts_once_coordinates_are_set(
        self, monkeypatch: Any
    ) -> None:
        for name, value in self.env().items():
            monkeypatch.setenv(name, value)
        app = create_asgi_app()
        assert app is not None

    def test_the_configured_schema_reaches_the_provisioning_plan(self) -> None:
        database = LocalIdentityDatabase.from_settings(
            LocalDeployment.database(schema_name="mail_identity")
        )
        steps = LocalIdentitySchema.steps(PostgresDialect((18, 0, 0)), schema=database.schema)

        assert database.schema == "mail_identity"
        assert steps[0] == (
            LocalIdentitySchema.SCHEMA_QUERY,
            {"schema": "mail_identity"},
        )

    def test_assembly_does_not_open_the_database(self) -> None:
        """The pool is opened (and the tables provisioned) in the lifespan, not here."""
        server = EmailTrackerServer(
            LocalDeployment.local(identity_db=LocalDeployment.database()),
            AsyncInMemoryMailboxStore(),
        )
        assert isinstance(server.asgi, LocalIdentityLifespan)
        assert server.identity is not None
        assert server.identity.database.pool is None
        assert server.identity.database.schema == "mail"


# ---- the identity tables -----------------------------------------------------


class TestIdentitySchema:
    """The identity tables are the library's declarations, not a second copy."""

    def test_the_plan_names_the_four_library_tables(self) -> None:
        assert LocalIdentitySchema.TABLES == (
            "users",
            "user_infos",
            "password_auths",
            "local_tokens",
        )

    def test_the_postgres_plan_creates_the_schema_first_and_qualifies_everything(self) -> None:
        dialect = PostgresDialect((18, 0, 0))
        steps = LocalIdentitySchema.steps(dialect, schema="mail")
        statements = [
            resolve_named_expression(path, dialect, params).to_sql()[0] for path, params in steps
        ]

        assert steps[0] == (LocalIdentitySchema.SCHEMA_QUERY, {"schema": "mail"})
        assert statements[0] == 'CREATE SCHEMA IF NOT EXISTS "mail"'
        for table in LocalIdentitySchema.TABLES:
            prefix = f'CREATE TABLE IF NOT EXISTS "mail"."{table}"'
            assert any(sql.startswith(prefix) for sql in statements), table
        users = next(sql for sql in statements if '"mail"."users" (' in sql)
        assert '"id" SERIAL PRIMARY KEY NOT NULL' in users
        for table in ("user_infos", "password_auths", "local_tokens"):
            sql = next(sql for sql in statements if f'"mail"."{table}" (' in sql)
            assert 'REFERENCES "mail"."users"("id") ON DELETE CASCADE' in sql, table
        for table, index in LocalIdentitySchema.INDEXES:
            sql = next(statement for statement in statements if index in statement)
            assert f'CREATE INDEX IF NOT EXISTS "{index}" ON "mail"."{table}"' in sql

    def test_the_dialect_without_a_schema_namespace_stays_unqualified(self) -> None:
        dialect = SQLiteDialect()
        steps = LocalIdentitySchema.steps(dialect, schema="mail")
        statements = [
            resolve_named_expression(path, dialect, params).to_sql()[0] for path, params in steps
        ]

        assert all(path != LocalIdentitySchema.SCHEMA_QUERY for path, _ in steps)
        assert any(sql.startswith('CREATE TABLE IF NOT EXISTS "users"') for sql in statements)
        assert all('"mail".' not in sql for sql in statements)

    async def test_startup_provisions_an_empty_database(self, tmp_path: Any) -> None:
        """An empty SQLite database gains the four tables and their indexes at startup."""
        database = await LocalIdentityDatabase.open(
            lambda: AsyncSQLiteBackend(SQLiteConnectionConfig(database=str(tmp_path / "empty.db"))),
            min_size=1,
            max_size=4,
            schema=None,
        )
        server = EmailTrackerServer(LocalDeployment.local(), AsyncInMemoryMailboxStore(), database)
        try:
            await database.start()
            await database.start()  # idempotent
            with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
                assert client.get("/livez").status_code == 200
                async with database.connection() as backend:
                    for table in LocalIdentitySchema.TABLES:
                        assert await backend.introspector.table_exists(table), table
                    indexes = {
                        item.name for item in await backend.introspector.list_indexes("user_infos")
                    }
                assert {"idx_user_infos_status"} <= indexes
        finally:
            await database.close()

    async def test_startup_failure_is_a_lifespan_startup_failure(self) -> None:
        """An unreachable identity database aborts startup, before any request."""

        class FailingStartup(LocalIdentityDatabase):
            def __init__(self) -> None:
                self._owns_lifecycle = True
                self._closed = False

            async def start(self) -> None:
                raise RuntimeError("connection refused")

            async def close(self) -> None:
                return None

        class StubApp:
            async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
                assert (await receive())["type"] == "lifespan.startup"
                await send({"type": "lifespan.startup.complete"})
                assert (await receive())["type"] == "lifespan.shutdown"
                await send({"type": "lifespan.shutdown.complete"})

        messages = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return messages.pop(0)

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        app = LocalIdentityLifespan(StubApp(), FailingStartup())
        await app({"type": "lifespan"}, receive, send)

        assert sent[0]["type"] == "lifespan.startup.failed"
        assert "identity database unavailable" in sent[0]["message"]
        assert "connection refused" in sent[0]["message"]

    async def test_the_form_needs_no_row(self, identity: IdentityEnvironment) -> None:
        """GET is the library's form, not a database read; only the submission reads."""
        server = Apps.local(identity)
        with TestClient(server.asgi, base_url=LocalDeployment.PUBLIC_URL) as client:
            response = client.get("/auth/login")

        assert response.status_code == 200
