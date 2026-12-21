# src/rhosocial/email_tracker/adapters/mcp/local_auth.py

"""Bearer verification against the bundled rhosocial-user identity system.

Local mode authenticates an opaque access token through
``rhosocial.user.app.local.auth.authenticate_access_token_async`` -- the same
helper the user application's own web surface calls -- after
:class:`~rhosocial.email_tracker.adapters.mcp.identity_connection.IdentityConnection`
has bound the identity models to the deployment's identity database.

The canonical subject is the **string form of the local user id**
(``str(user.id)``).  Everything downstream -- ``Actor.subject``, audit lines,
future storage rows -- keys on that string, so a local integer id and a
Keycloak ``sub`` are the same shape to the rest of the service and switching
identity systems never changes how a subject is stored.

This module never reads an identity table itself: no model query, no SQL.  The
only entry into the directory is the rhosocial-user helper.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from mcp.server.auth.provider import AccessToken
from rhosocial.mcpserver import Principal, resolve_for_sdk

from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES

#: The issuer recorded on a locally authenticated principal.  A fixed local
#: constant, not a URL: there is no authorization server to discover here, and
#: a URL-shaped value would invite a client to fetch metadata that does not
#: exist.
LOCAL_ISSUER = "rhosocial-user"

#: The client a personal access token belongs to: the local user application.
LOCAL_CLIENT_ID = "local"


class IdentityBinder(Protocol):
    """The connection holder's one operation, as this module needs it."""

    async def bind(self) -> Any:
        """Bind the identity models and return them."""
        ...


class LocalTokenAuthenticator(Protocol):
    """The one directory operation local mode performs."""

    async def authenticate(self, raw_token: str) -> Any | None:
        """The authenticated token record, or ``None`` when it is refused."""
        ...


class RhosocialAccessTokenAuthenticator:
    """Default authenticator: the rhosocial-user public helper, imported lazily."""

    async def authenticate(self, raw_token: str) -> Any | None:
        from rhosocial.user.app.local.auth import authenticate_access_token_async

        return await authenticate_access_token_async(raw_token)


class LocalAccessTokenSource:
    """Resolve an opaque local access token to one principal.

    :param connection: the holder that binds the four identity models
    :param resource: this service's RFC 8707 resource identifier
    :param authenticator: the directory helper; injectable so the source can be
        tested without an installed rhosocial-user
    :param scopes: the closed scope vocabulary; scopes on the token outside it
        are dropped rather than carried (they can never satisfy a check here,
        and an unknown scope in a log line reads as a grant this service made)
    """

    def __init__(
        self,
        connection: IdentityBinder,
        *,
        resource: str,
        authenticator: LocalTokenAuthenticator | None = None,
        scopes: tuple[str, ...] = SCOPES,
    ) -> None:
        self.connection = connection
        self.resource = resource
        self.authenticator = (
            authenticator if authenticator is not None else RhosocialAccessTokenAuthenticator()
        )
        self.scopes = frozenset(scopes)

    def metadata(self) -> dict[str, Any] | None:
        """No authorization server to advertise; the PRM endpoint answers 404."""
        return None

    async def verify(self, token: str) -> Principal | None:
        """Return the principal behind *token*, or ``None``.

        An empty token is refused before the database is touched: there is no
        credential to look up, and a check that still bound the models would
        make an unauthenticated probe cost a connection.
        """
        if not token or not token.strip():
            return None
        await self.connection.bind()
        authenticated = await self.authenticator.authenticate(token)
        if authenticated is None:
            return None
        user = authenticated.user
        record = authenticated.token
        return Principal(
            central_user_id=str(user.id),
            client_id=LOCAL_CLIENT_ID,
            scopes=self.accepted_scopes(record.scopes),
            issuer=LOCAL_ISSUER,
            resource=self.resource,
            expires_at=self.epoch(record.expires_at),
            token_id=str(record.id) if getattr(record, "id", None) is not None else None,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        """The SDK's view of :meth:`verify`; ``None`` means "answer 401"."""
        resolved: AccessToken | None = await resolve_for_sdk(self, token)
        return resolved

    def accepted_scopes(self, raw: Any) -> frozenset[str]:
        """The token row's scopes, normalized and confined to the vocabulary.

        The stored value is the space-separated string rhosocial-user writes
        (a comma is accepted too, as its own parser does).  Splitting it here
        rather than importing ``split_scopes`` keeps this module free of a
        runtime import of the sibling package; no directory row is read.
        """
        text = raw if isinstance(raw, str) else " ".join(str(item) for item in raw or ())
        return frozenset(scope for scope in text.replace(",", " ").split() if scope in self.scopes)

    @staticmethod
    def epoch(value: Any) -> int | None:
        """A stored expiry as a POSIX timestamp, or ``None``.

        rhosocial-user rows may come back naive from a backend that does not
        preserve the offset; they are written in UTC, so a naive value is read
        as UTC rather than as the process's local zone.
        """
        if not isinstance(value, datetime):
            return None
        moment = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return int(moment.timestamp())
