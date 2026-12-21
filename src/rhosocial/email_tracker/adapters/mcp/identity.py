# src/rhosocial/email_tracker/adapters/mcp/identity.py

"""Who is calling, read from the verified bearer token.

No MCP tool takes an identity argument: a parameter is a value the caller
chooses, and an authorization decision made from one is not a decision.
:class:`BearerActorReader` is the only production reader, and it reads
``rhosocial.mcpserver.identity.current_principal()`` -- the identity the
authentication middleware published for this request after verifying the
bearer token.  :class:`FixedActorReader` exists for tests and for a
single-identity CLI process, which has no HTTP request to authenticate.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from rhosocial.mcpserver import Principal, current_principal


@dataclass(frozen=True, slots=True)
class Actor:
    """The verified caller, as the tools report it back.

    ``subject`` is the identity the caller acts as, and ``kind`` says which
    sort: a person (``"user"``) or a client acting on its own (``"service"``).
    For a service the subject is its client id -- the token's ``sub`` names
    the service-account user that client owns, not the actor -- so a stored
    actor string is never a service credential misread as a user.
    """

    subject: str
    client_id: str
    scopes: tuple[str, ...] = ()
    kind: str = "user"

    @classmethod
    def from_principal(cls, principal: Principal) -> Actor:
        """Project the library's principal onto this surface's value object."""
        kind = getattr(principal, "kind", "user") or "user"
        subject = principal.central_user_id
        if kind == "service":
            # ``effective_subject`` is the framework's projection; the client
            # id is the fallback for a principal shape that predates it.
            subject = (
                getattr(principal, "effective_subject", None) or principal.client_id or subject
            )
        return cls(
            subject=subject,
            client_id=principal.client_id,
            scopes=tuple(sorted(principal.scopes)),
            kind=kind,
        )


class ActorReader(ABC):
    """Resolves the caller for one tool invocation."""

    @abstractmethod
    def actor(self) -> Actor:
        """The verified caller; raises when nothing verified this request."""


class BearerActorReader(ActorReader):
    """Reads the identity the bearer-token middleware verified."""

    def actor(self) -> Actor:
        return Actor.from_principal(current_principal())


class FixedActorReader(ActorReader):
    """A reader bound to one actor.

    For tests, and for a CLI process that authenticated once at startup and
    has no per-request authentication layer.
    """

    def __init__(self, value: Actor) -> None:
        self.value = value

    def actor(self) -> Actor:
        return self.value
