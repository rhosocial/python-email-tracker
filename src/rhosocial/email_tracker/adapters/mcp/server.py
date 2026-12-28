# src/rhosocial/email_tracker/adapters/mcp/server.py

"""Assembly of the mailbox MCP service over Streamable HTTP.

The layers, outermost first:

.. code-block:: text

    MailSurface            manifest, /livez (zero I/O), /readyz (one store probe)
      鈹斺攢鈹€ ResourceEndpoints   RFC 9728 metadata, /healthz
           鈹斺攢鈹€ ScopeEnforcement   per-tool 403
                鈹斺攢鈹€ PrincipalResolution   publish the verified caller
                     鈹斺攢鈹€ MCP SDK app   401 + the bearer challenge

``MailSurface`` is outermost because the manifest and the probes are
unauthenticated by necessity: a management plane cannot present a token before
it knows what the application is, and a load balancer has none at all.  The
rest is the ``rhosocial.agentplane.shell.mcp`` assembly, which owns the ordering and
documents it in its own module.

``resolve_projection=False``: this service uses neither
``PrincipalScopedQuery`` nor ``PrincipalOwnedMixin``, so there is no local
principal projection to create.  The identity is still published for the tools
to report -- it is just not persisted.

The credential source is chosen once, at construction, by the deployment's
identity system.  ``local`` uses the identity library's opaque-token verifier
over the deployment's identity tables (one object serves the SDK's
``token_verifier`` and the framework's ``verifier``), mounts the library's
sign-in surface at ``/auth/login`` and answers the RFC 9728 document with 404:
it issues its own credentials, so there is no authorization server to
discover.  ``agentplane`` builds a JWKS-backed verifier for the central
issuer and constructs none of the local machinery.  One object fills all three
roles that must agree -- the SDK's ``token_verifier``, the framework's
``verifier`` and the RFC 9728 document source -- so the token a request is
verified with and the authorization server a client is told to visit cannot
drift apart.

A ``local`` deployment has a database of its own: the family's
``<BRAND>_MAIL_DB_*`` block names the PostgreSQL server and the schema
(``mail``) that holds the identity tables.  The ASGI lifespan's startup opens
the pool and provisions those tables through the library's named queries
(qualified names and foreign keys); missing coordinates fail at assembly and an
unreachable server fails startup, never a request.  The **mailbox** store is
still in memory -- authentication does not depend on it -- and its PostgreSQL
cache joins this same database when the storage layer lands.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import logging
from typing import Any, Protocol, cast

from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from rhosocial.agentplane.errors import ConfigurationError
from rhosocial.agentplane.security import Principal, ServiceConfig
from rhosocial.agentplane.shell.mcp import auth_settings, build_mcp_app

from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    IdentitySystem,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.local_identity import (
    LocalIdentity,
    LocalIdentityDatabase,
    LocalIdentityLifespan,
    LocalIdentityScope,
    LocalIdentitySessionGate,
    PathBranch,
)
from rhosocial.email_tracker.adapters.mcp.manifest import MailManifestBuilder
from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES, TOOL_SCOPES
from rhosocial.email_tracker.adapters.mcp.service import AsyncMailboxService
from rhosocial.email_tracker.adapters.mcp.surface import MailSurface
from rhosocial.email_tracker.adapters.mcp.tools import AsyncMailboxToolCatalog
from rhosocial.email_tracker.adapters.rest.app import build_rest_app
from rhosocial.email_tracker.adapters.web.mail_view import build_mail_view_app
from rhosocial.email_tracker.adapters.web.management import build_management_app
from rhosocial.email_tracker.adapters.web.oidc import OidcBrowserAuth
from rhosocial.email_tracker.adapters.web.permissions import build_permissions_web_app
from rhosocial.email_tracker.core.account.service import AsyncAccountService
from rhosocial.email_tracker.core.account.store import AsyncInMemoryAccountStore
from rhosocial.email_tracker.core.delegation.store import AsyncInMemoryDelegationStore
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore
from rhosocial.email_tracker.core.mailbox.store import AsyncMailboxStore
from rhosocial.email_tracker.core.outbox.store import AsyncInMemoryOutboxStore
from rhosocial.email_tracker.providers.generic.smtp import GenericSmtpConnector

log = logging.getLogger(__name__)


class MailCredentialSource(Protocol):
    """The surface both identity systems produce and every layer consumes.

    The framework asks for ``CredentialSource`` (``verify`` + ``metadata``)
    and the MCP SDK asks for its own ``TokenVerifier`` (``verify_token``).  The
    static bearer source and the JWKS-backed verifier implement both; naming
    them together here is how one object is handed to each without a cast that
    would hide a genuine mismatch.
    """

    def metadata(self) -> dict[str, Any] | None: ...

    async def verify(self, token: str) -> Principal | None: ...

    async def verify_token(self, token: str) -> AccessToken | None: ...


class _PsycopgConnFactory:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def connection(self):
        import psycopg
        async with await psycopg.AsyncConnection.connect(self.dsn) as conn:
            yield conn


class _OidcSessionGate:
    """Publish OIDC browser session into scope state for admin pages."""

    def __init__(self, app: Any, oidc: OidcBrowserAuth) -> None:
        self._app = app
        self._oidc = oidc

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            cookie_header = headers.get("cookie", "")
            token = None
            for part in cookie_header.split(";"):
                name, _, value = part.strip().partition("=")
                if name == self._oidc.cookie_name:
                    token = value
                    break
            if token:
                session = self._oidc.verify_cookie(token)
                if session is not None:
                    from rhosocial.email_tracker.adapters.web.management import WebIdentity
                    scope.setdefault("state", {})["mail_oidc_session"] = session
                    scope["mail_identity"] = WebIdentity(issuer=session.issuer, subject=session.subject)
        await self._app(scope, receive, send)


class EmailTrackerServer:
    """Assemble the MCP server, its access surface and the ASGI application."""

    NAME = "Email Tracker"

    INSTRUCTIONS = """\
Mailbox access for coding agents, over one mailbox store.

- Start with whoami when you need to know which identity the token resolved to.
  Identity always comes from the bearer token; no tool accepts it as an argument.
- Use list_messages with a typed query (sender, subject, date window, flags,
  offset/limit) to find a message; the answer is header summaries only, never
  whole bodies. Read one message with get_message_summary, then fetch its body
  with get_message_body.
- Bodies are bounded: text and html are truncated to max_chars and the result
  says so. Attachments are metadata only -- their content is not available on
  this channel.
- append_message takes the raw RFC 5322 text and returns the assigned UID;
  delete_message removes one UID and reports whether it existed.
"""

    def __init__(
        self,
        settings: MailServerSettings,
        store: AsyncMailboxStore,
        identity_database: LocalIdentityDatabase | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        db = settings.identity_db
        self.credential_store = None
        if db is not None:
            dsn = f"host={db.host} port={db.port} dbname={db.name} user={db.user} password={(db.password.get_secret_value() if db.password else '')}"
            from rhosocial.email_tracker.storage.postgres_accounts import PostgresAccountStore
            from rhosocial.email_tracker.storage.postgres_credentials import PostgresCredentialStore
            from rhosocial.email_tracker.storage.postgres_delegations import PostgresDelegationStore
            from rhosocial.email_tracker.storage.postgres_outbox import PostgresOutboxStore
            pool = _PsycopgConnFactory(dsn)
            schema = db.schema_name
            self.account_store = PostgresAccountStore(pool, schema=schema)
            self.delegations = PostgresDelegationStore(pool, schema=schema)
            self.outbox = PostgresOutboxStore(pool, schema=schema)
            self.credential_store = PostgresCredentialStore(pool, schema=schema)
        else:
            self.account_store = AsyncInMemoryAccountStore()
            self.delegations = AsyncInMemoryDelegationStore()
            self.outbox = AsyncInMemoryOutboxStore()
        self.account_service = AsyncAccountService(self.account_store)
        from rhosocial.email_tracker.core.credentials import CredentialResolver
        resolver = CredentialResolver(db_lookup=(self.credential_store.resolve if self.credential_store is not None else None))
        from rhosocial.email_tracker.providers.generic.smtp import GenericSmtpConnector
        from rhosocial.email_tracker.providers.generic.imap import GenericImapConnector
        self.smtp_connector = GenericSmtpConnector(resolver=resolver)
        self.imap_connector = GenericImapConnector(resolver=resolver)
        owner_issuer = ""
        if settings.identity_system is IdentitySystem.AGENTPLANE and settings.identity_oauth is not None:
            owner_issuer = settings.identity_oauth.issuer
        self.service = AsyncMailboxService(
            store,
            outbox=self.outbox,
            delegations=self.delegations,
            base_url=settings.public_url,
            account_store=self.account_store,
            smtp_connector=self.smtp_connector,
            owner_issuer=owner_issuer,
        )
        self.catalog = AsyncMailboxToolCatalog(self.service)
        self.identity = self.build_identity(identity_database)
        self.credential_source: MailCredentialSource = self.build_credential_source()
        self.service_config = ServiceConfig(
            scopes=SCOPES,
            tool_scopes=TOOL_SCOPES,
            resource=settings.resource_url,
            service_name=self.NAME,
        )
        self.manifest = MailManifestBuilder(settings).build()
        self.mcp_server = self.build_mcp_server()
        self.asgi = self.build_asgi_app()

    def build_identity(self, database: LocalIdentityDatabase | None) -> LocalIdentity | None:
        """Build the standalone identity system, or refuse the contradiction.

        ``agentplane`` never constructs it: a deployment that could reach both
        would let a request pick its identity system.  ``local`` needs the
        deployment's own database, because its accounts, sessions and tokens
        live in tables there; the database block is ``<BRAND>_MAIL_DB_*`` and
        an embedding that already holds a pool may pass one instead.

        Missing coordinates are a configuration error raised here, at assembly
        (startup), naming the variables to set -- never a failure discovered on
        the first sign-in.  The database itself is opened and its tables
        provisioned in the ASGI lifespan's startup, which reports an
        unreachable server or an insufficient role there too.
        """
        if self.settings.identity_system is IdentitySystem.AGENTPLANE:
            if database is not None:
                raise ConfigurationError(
                    "IDENTITY_SYSTEM=agentplane does not use a local identity database; "
                    "one deployment selects exactly one identity system"
                )
            return None
        resolved = database
        if resolved is None and self.settings.identity_db is not None:
            resolved = LocalIdentityDatabase.from_settings(self.settings.identity_db)
        if resolved is None:
            raise ConfigurationError(
                "IDENTITY_SYSTEM=local needs the deployment's identity database: set "
                "DB_HOST, DB_NAME and DB_USER (also DB_PORT, DB_PASSWORD, DB_SCHEMA) "
                "or pass a LocalIdentityDatabase; without it there is nowhere to keep "
                "accounts, password credentials and opaque tokens"
            )
        return LocalIdentity(self.settings, resolved)

    def build_credential_source(self) -> MailCredentialSource:
        """Select the one verifier this deployment authenticates with.

        ``agentplane`` builds a JWKS-backed verifier for the central issuer;
        ``local`` uses the library's opaque-token verifier over the identity
        tables.  The result is reused for the SDK's ``token_verifier``, the
        framework's ``verifier`` and the RFC 9728 document, so a request can
        never be verified by one object and described by another.
        """
        oauth = self.settings.oauth
        if oauth is not None:
            return self.build_oauth_verifier(oauth)
        identity = self.identity
        if identity is None:
            # Unreachable: build_identity refuses local mode without a database.
            raise ConfigurationError("the local identity system is not assembled")
        return cast(MailCredentialSource, identity.token_verifier)

    def build_oauth_verifier(self, oauth: IdentityOAuthSettings) -> MailCredentialSource:
        """A JWKS-backed verifier for the configured issuer.

        Keys are fetched and cached by the security kernel, so no request path
        ever calls back to the issuer; only asymmetric algorithms are accepted
        (an ``HS*`` token is refused before any key lookup).  The JOSE half of
        agentplane is imported only when this deployment selected it.
        """
        from rhosocial.agentplane.security import AsyncJwksCache, JwtTokenVerifier

        cache = AsyncJwksCache(oauth.keys_url)
        verifier = JwtTokenVerifier(
            cache,
            issuer=oauth.issuer,
            resource=self.settings.resource_url,
            audience=(oauth.audience,),
        )
        # The security kernel exports ``JwtTokenVerifier`` lazily (through the
        # package's ``__getattr__``), which a static checker cannot see through;
        # the surface is asserted here instead of being inferred as ``Any``.
        return cast(MailCredentialSource, verifier)

    def build_auth_settings(self) -> Any:
        """The SDK's auth settings: the issuer in agentplane mode, the public URL locally."""
        oauth = self.settings.oauth
        if oauth is not None:
            return auth_settings(oauth.issuer, self.settings.resource_url)
        return auth_settings(self.settings.public_url, self.settings.mcp_url)

    def build_mcp_server(self) -> MCPServer[Any]:
        """Construct the SDK server with authentication wired in."""
        server: MCPServer[Any] = MCPServer(
            self.NAME,
            instructions=self.INSTRUCTIONS,
            auth=self.build_auth_settings(),
            token_verifier=self.credential_source,
        )
        self.catalog.register(server)
        return server

    def build_permissions_app(self) -> Any:
        """The read-only permissions declaration page."""
        login_url = ""
        if self.identity is not None:
            login_url = self.identity.login_path
        elif self.settings.identity_oauth is not None and self.settings.identity_oauth.client_id:
            login_url = "/auth/login"
        return build_permissions_web_app(
            manifest=self.manifest,
            login_url=login_url,
            identity_system=self.settings.identity_system.value,
        )

    def build_rest_app(self) -> Any:
        """Limited REST API (read/query/stats)."""
        return build_rest_app(service_factory=lambda: self.service, verifier=self.credential_source, account_service=self.account_service)

    def build_asgi_app(self) -> Any:
        """Wrap the MCP endpoint in the library layers and the mail surface."""
        inner = build_mcp_app(
            self.mcp_server,
            config=self.service_config,
            verifier=self.credential_source,
            resolve_projection=False,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=self.settings.effective_allowed_hosts(),
                allowed_origins=self.settings.effective_allowed_origins(),
            ),
            host=self.settings.bind_host,
        )
        permissions = self.build_permissions_app()
        rest = self.build_rest_app()
        if self.identity is None:
            inner = self.build_agentplane_routes(inner, permissions, rest)
            return MailSurface(inner, self.manifest, self.store)
        surface = MailSurface(
            self.build_identity_routes(inner, permissions, rest=rest),
            self.manifest,
            self.store,
        )
        return LocalIdentityLifespan(surface, self.identity.database)

    def build_agentplane_routes(self, inner: Any, permissions: Any, rest: Any) -> Any:
        """Agentplane mode: MCP + REST + optional OIDC browser login for admin pages."""
        mail_view = build_mail_view_app(store=self.store, delegations=self.delegations)
        management = build_management_app(account_service=self.account_service, login_url="/auth/login", delegations=self.delegations, credential_store=self.credential_store, imap_connector=self.imap_connector, smtp_connector=self.smtp_connector)
        routes: dict[str, Any] = {"/admin/permissions": permissions, "/api": rest, "/mail": mail_view, "/admin/mail": management}
        try:
            from fastapi.staticfiles import StaticFiles
            from rhosocial.webui import WebUIAssets
            routes["/static/webui"] = StaticFiles(directory=str(WebUIAssets.static_directory()))
        except Exception:
            pass
        oauth = self.settings.identity_oauth
        browser_secret = self.settings.identity_oauth_browser_session_secret
        if oauth is not None and browser_secret is not None and oauth.client_id:
            oidc = OidcBrowserAuth(self.settings)
            app = oidc.build_app()
            routes["/auth"] = app
            return _OidcSessionGate(PathBranch(routes, inner), oidc)
        return PathBranch(routes, inner)

    def build_identity_routes(self, inner: Any, permissions: Any = None, rest: Any = None) -> Any:
        """Serve the sign-in form, assets and admin page beside the MCP endpoint."""
        identity = self.identity
        if identity is None:  # defensive: only local mode reaches this method
            return inner
        mail_view = build_mail_view_app(store=self.store, delegations=self.delegations)
        management = build_management_app(account_service=self.account_service, login_url=identity.login_path, delegations=self.delegations, credential_store=self.credential_store, imap_connector=self.imap_connector, smtp_connector=self.smtp_connector)
        routes: dict[str, Any] = {identity.AUTH_PREFIX: identity.app, "/mail": mail_view, "/admin/mail": management}
        if permissions is not None:
            routes["/admin/permissions"] = permissions
        if rest is not None:
            routes["/api"] = rest
        try:
            from fastapi.staticfiles import StaticFiles
            from rhosocial.webui import WebUIAssets
            routes["/static/webui"] = StaticFiles(directory=str(WebUIAssets.static_directory()))
        except Exception:
            pass
        auth = PathBranch(routes, inner)
        gated = LocalIdentitySessionGate(auth, identity)
        scoped = LocalIdentityScope(gated, identity.database)
        return PathBranch({identity.ASSET_PREFIX: identity.app}, scoped)

    def run(self) -> None:
        """Serve the assembled application with uvicorn."""
        import uvicorn

        if not self.settings.is_loopback and self.settings.scheme != "https":
            log.warning(
                "publishing %s over plain http: bearer tokens cross the network in "
                "cleartext unless a TLS terminator sits in front",
                self.settings.public_url,
            )
        uvicorn.run(
            self.asgi,
            host=self.settings.bind_host,
            port=self.settings.bind_port,
            log_level=self.settings.log_level.lower(),
        )


def create_asgi_app(identity_database: LocalIdentityDatabase | None = None) -> Any:
    """ASGI factory: read the environment, build the app.

    A deployment can serve this with any ASGI server (the shared
    `uvicorn_win.py` adds the Windows event loop and TLS); `main()` below is the
    plain-uvicorn path.  A ``local`` deployment opens its own database from
    ``<BRAND>_MAIL_DB_*`` in the lifespan's startup; *identity_database* is only
    an embedding override (a process that already holds the pool, and the tests).
    Without coordinates (and without an override) ``local`` stops with
    :class:`ConfigurationError` at assembly, naming the variables to set.
    ``agentplane`` needs none and refuses one.
    """
    return EmailTrackerServer(
        MailServerSettings.from_env(),
        AsyncInMemoryMailboxStore(),
        identity_database,
    ).asgi


def main() -> None:
    """Process entry point: read the environment, then serve.

    The in-memory **mailbox** store backs this shell until the PostgreSQL
    mailbox storage layer lands; the tool layer only sees the ``AsyncMailboxStore``
    contract, so swapping it is a constructor change, not a rewrite.  Identity
    does not depend on it: ``local`` opens the deployment database given by
    ``<BRAND>_MAIL_DB_*`` and provisions the identity tables at startup,
    ``agentplane`` starts as before.
    """
    EmailTrackerServer(
        MailServerSettings.from_env(),
        AsyncInMemoryMailboxStore(),
    ).run()


if __name__ == "__main__":
    main()

