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
rest is the ``rhosocial.mcpserver`` assembly, which owns the ordering and
documents it in its own module.

``resolve_projection=False``: this service uses neither
``PrincipalScopedQuery`` nor ``PrincipalOwnedMixin``, so there is no local
principal projection to create.  The identity is still published for the tools
to report -- it is just not persisted.

The identity system is selected here, once: the static operator token, the
local rhosocial-user access token, or the Keycloak JWT verifier.  Nothing
downstream branches on the choice -- the tools only see ``Actor``.
"""

from __future__ import annotations

import logging
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from rhosocial.mcpserver import (
    ConfigurationError,
    ServiceConfig,
    auth_settings,
    build_mcp_app,
)

from rhosocial.email_tracker.adapters.mcp.agentplane_auth import AgentplaneTokenSource
from rhosocial.email_tracker.adapters.mcp.auth import (
    BearerCredentialSource,
    StaticBearerCredentialSource,
)
from rhosocial.email_tracker.adapters.mcp.config import IdentitySystem, MailServerSettings
from rhosocial.email_tracker.adapters.mcp.identity_connection import IdentityConnection
from rhosocial.email_tracker.adapters.mcp.local_auth import LocalAccessTokenSource
from rhosocial.email_tracker.adapters.mcp.manifest import MailManifestBuilder
from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES, TOOL_SCOPES
from rhosocial.email_tracker.adapters.mcp.service import AsyncMailboxService
from rhosocial.email_tracker.adapters.mcp.surface import MailSurface
from rhosocial.email_tracker.adapters.mcp.tools import AsyncMailboxToolCatalog
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore
from rhosocial.email_tracker.core.mailbox.store import AsyncMailboxStore

log = logging.getLogger(__name__)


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
        # Local mode binds exactly four rhosocial-user models to the identity
        # database; the holder resolves the connection now but connects only
        # on the first credential check.
        self.identity_connection: IdentityConnection | None = (
            IdentityConnection.from_settings(settings)
            if settings.identity_system is IdentitySystem.LOCAL
            else None
        )
        self.credential_source: BearerCredentialSource = self.build_credential_source()
        self.service_config = ServiceConfig(
            scopes=SCOPES,
            tool_scopes=TOOL_SCOPES,
            resource=settings.mcp_url,
            service_name=self.NAME,
        )
        self.manifest = MailManifestBuilder(settings).build()
        self.mcp_server = self.build_mcp_server()
        self.asgi = self.build_asgi_app()

    def build_credential_source(self) -> BearerCredentialSource:
        """Select the one verifier this deployment's identity system uses."""
        system = self.settings.identity_system
        if system is IdentitySystem.LOCAL:
            if self.identity_connection is None:  # pragma: no cover - set above
                raise ConfigurationError("local identity system without a connection")
            return LocalAccessTokenSource(
                self.identity_connection,
                resource=self.settings.mcp_url,
            )
        if system is IdentitySystem.AGENTPLANE:
            return AgentplaneTokenSource.from_settings(self.settings)
        token = self.settings.bearer_token
        if token is None:  # pragma: no cover - refused by the settings validator
            raise ConfigurationError("the static identity system requires a bearer token")
        return StaticBearerCredentialSource(
            token.get_secret_value(),
            self.settings.token_scopes,
            self.settings.token_subject,
        )

    def build_mcp_server(self) -> MCPServer[Any]:
        """Construct the SDK server with authentication wired in."""
        server: MCPServer[Any] = MCPServer(
            self.NAME,
            instructions=self.INSTRUCTIONS,
            auth=auth_settings(self.settings.public_url, self.settings.mcp_url),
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
