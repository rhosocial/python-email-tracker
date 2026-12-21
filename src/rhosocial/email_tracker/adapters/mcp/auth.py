# src/rhosocial/email_tracker/adapters/mcp/auth.py

"""Static bearer-token verification for the mailbox MCP surface.

This is the standalone identity form: the operator configures one token (from
``EMAIL_TRACKER_TOKEN`` or a file), and it acts as a single principal carrying
the configured scopes.  It satisfies the two interfaces the MCP path needs at
once:

- ``rhosocial.mcpserver.CredentialSource`` for the library's ASGI layers
  (scope enforcement, principal resolution);
- the MCP SDK's ``TokenVerifier`` for its own ``BearerAuthBackend``.

One class implements both on purpose.  A second implementation is the copy
that eventually compares differently, and a differing comparison here is a
full authentication bypass rather than a bug someone notices.

``metadata()`` returns ``None``: there is no authorization server to
advertise, so the RFC 9728 document is a 404.  A document pointing at this
service itself would send a client looking for an issuer that does not exist.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterable
from typing import Any, Protocol

from mcp.server.auth.provider import AccessToken
from rhosocial.mcpserver import (
    SELF_ISSUED,
    ConfigurationError,
    Principal,
    resolve_for_sdk,
)

__all__ = ["BearerCredentialSource", "StaticBearerCredentialSource"]


class BearerCredentialSource(Protocol):
    """What the MCP layers need from any identity system's verifier.

    The same three methods are implemented by the static token, the local
    access-token source and the Keycloak verifier; the server selects one at
    assembly and nothing downstream knows which it got.
    """

    def metadata(self) -> dict[str, Any] | None:
        """The OAuth half of the discovery document, or ``None``."""
        ...

    async def verify(self, token: str) -> Principal | None:
        """The principal behind *token*, or ``None``."""
        ...

    async def verify_token(self, token: str) -> AccessToken | None:
        """The SDK's view of :meth:`verify`."""
        ...


class StaticBearerCredentialSource:
    """Resolve ``Authorization: Bearer <configured token>`` to one principal.

    :param token: the configured credential.  Empty is refused: a source that
        accepted an empty string would turn "no credential" into "the
        operator".
    :param scopes: the scopes granted to the token.  There is one caller, so
        this is a deployment's grant rather than a per-user one.
    :param subject: the identity every call is attributed to.  Not a user id
        from a directory -- the standalone form has no directory.
    """

    __slots__ = ("token", "scopes", "subject")

    def __init__(self, token: str, scopes: Iterable[str], subject: str = "operator") -> None:
        if not token or not token.strip():
            raise ConfigurationError("a static bearer token is required")
        self.token = token
        self.scopes = frozenset(scopes)
        self.subject = subject

    def metadata(self) -> dict[str, Any] | None:
        """No authorization server to advertise; the PRM endpoint answers 404."""
        return None

    async def verify(self, token: str) -> Principal | None:
        """Return the operator principal, or ``None`` for any other string.

        The comparison is constant-time and done on bytes: ``compare_digest``
        refuses non-ASCII ``str`` operands, and a caller-controlled token must
        not be able to turn a refusal into a 500.
        """
        if not token:
            return None
        if not hmac.compare_digest(token.encode("utf-8"), self.token.encode("utf-8")):
            return None
        return Principal(
            central_user_id=self.subject,
            client_id=SELF_ISSUED,
            scopes=self.scopes,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        """The SDK's view of :meth:`verify`; ``None`` means "answer 401"."""
        resolved: AccessToken | None = await resolve_for_sdk(self, token)
        return resolved
