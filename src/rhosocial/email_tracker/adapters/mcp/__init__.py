# src/rhosocial/email_tracker/adapters/mcp/__init__.py

"""The mailbox MCP surface over Streamable HTTP.

Layout:

- ``schemas``: typed Pydantic inputs and outputs for every tool;
- ``service``: the sync/async tool layer over a mailbox store;
- ``tools``: registration of the tool catalog on an ``MCPServer``;
- ``identity``: the caller, read from the verified bearer token;
- ``scopes``: the ``mail.*`` permission vocabulary and tool map;
- ``auth``: the credential-source protocol and static bearer-token verification;
- ``local_auth``: opaque rhosocial-user access-token verification;
- ``agentplane_auth``: Keycloak JWT verification through rhosocial.mcpserver;
- ``identity_connection``: the dedicated connection binding the four identity models;
- ``config``: environment-driven settings;
- ``manifest``: the ``/.well-known/agent-app.json`` document;
- ``surface``: the ASGI wrapper serving the manifest and health probes;
- ``server``: assembly and the process entry point.
"""
