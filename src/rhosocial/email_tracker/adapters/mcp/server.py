# src/rhosocial/email_tracker/adapters/mcp/server.py

"""Assembly of the mailbox MCP service over Streamable HTTP.

The layers, outermost first:

.. code-block:: text

    MailSurface            manifest, /livez (zero I/O), /readyz (one store probe)
      └── ResourceEndpoints   RFC 9728 metadata, /healthz
           └── ScopeEnforcement   per-tool 403
                └── PrincipalResolution   publish the verified caller
                     └── MCP SDK app   401 + the bearer challenge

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
identity system: ``local`` keeps the static bearer token, ``agentplane``
builds a JWKS-backed verifier for the central issuer.  One object fills all
three roles that must agree -- the SDK's ``token_verifier``, the framework's
``verifier`` and the RFC 9728 document source -- so the token a request is
verified with and the authorization server a client is told to visit cannot
drift apart.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol, cast

from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from rhosocial.agentplane.errors import ConfigurationError
from rhosocial.agentplane.security import Principal, ServiceConfig
from rhosocial.agentplane.shell.mcp import auth_settings, build_mcp_app

from rhosocial.email_tracker.adapters.mcp.auth import StaticBearerCredentialSource
from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.manifest import MailManifestBuilder
from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES, TOOL_SCOPES
from rhosocial.email_tracker.adapters.mcp.service import AsyncMailboxService
from rhosocial.email_tracker.adapters.mcp.surface import MailSurface
from rhosocial.email_tracker.adapters.mcp.tools import AsyncMailboxToolCatalog
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore
from rhosocial.email_tracker.core.mailbox.store import AsyncMailboxStore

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

    def __init__(self, settings: MailServerSettings, store: AsyncMailboxStore) -> None:
        self.settings = settings
        self.store = store
        self.service = AsyncMailboxService(store)
        self.catalog = AsyncMailboxToolCatalog(self.service)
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

    def build_credential_source(self) -> MailCredentialSource:
        """Select the one verifier this deployment authenticates with.

        ``agentplane`` builds a JWKS-backed verifier for the central issuer;
        ``local`` keeps the static bearer token.  The result is reused for the
        SDK's ``token_verifier``, the framework's ``verifier`` and the RFC 9728
        document, so a request can never be verified by one object and
        described by another.
        """
        oauth = self.settings.oauth
        if oauth is not None:
            return self.build_oauth_verifier(oauth)
        token = self.settings.bearer_token
        if token is None:
            # Unreachable: the settings refuse local mode without a token.  A
            # naked attribute access here would be a crash with no explanation.
            raise ConfigurationError(
                "EMAIL_TRACKER_TOKEN or EMAIL_TRACKER_TOKEN_FILE is required: "
                "the local identity system has no other credential"
            )
        return StaticBearerCredentialSource(
            token.get_secret_value(),
            self.settings.token_scopes,
            self.settings.token_subject,
        )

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
        return MailSurface(inner, self.manifest, self.store)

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


def create_asgi_app() -> Any:
    """Zero-argument ASGI factory: read the environment, build the app.

    A deployment can serve this with any ASGI server (the shared
    `uvicorn_win.py` adds the Windows event loop and TLS); `main()` below is the
    plain-uvicorn path.
    """
    return EmailTrackerServer(
        MailServerSettings.from_env(),
        AsyncInMemoryMailboxStore(),
    ).asgi


def main() -> None:
    """Process entry point: read the environment, then serve.

    The in-memory store backs this shell until the PostgreSQL mailbox store
    lands; the tool layer only sees the ``AsyncMailboxStore`` contract, so
    swapping it is a constructor change, not a rewrite.
    """
    EmailTrackerServer(
        MailServerSettings.from_env(),
        AsyncInMemoryMailboxStore(),
    ).run()


if __name__ == "__main__":
    main()
