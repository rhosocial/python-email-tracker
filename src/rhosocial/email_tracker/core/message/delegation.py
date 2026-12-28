# src/rhosocial/email_tracker/core/message/delegation.py

"""Time-limited view delegation for sensitive mail content.

An MCP tool must not return full sensitive content. It returns a delegation
reference that can be opened by the same authenticated owner in a browser.
The delegation is stored server-side (hash only), expires after 48 hours, and
does not grant cross-person access.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe


DEFAULT_DELEGATION_TTL = timedelta(hours=48)


def utc_now() -> datetime:
    """Current UTC time as an aware datetime."""
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class ViewDelegation:
    """A resolved delegation reference returned to a tool caller."""

    ticket: str
    resource_type: str
    resource_id: str
    owner_key: str
    action: str
    expires_at: datetime

    @classmethod
    def create(
        cls,
        *,
        resource_type: str,
        resource_id: str,
        owner_key: str,
        action: str = "view",
        ttl: timedelta = DEFAULT_DELEGATION_TTL,
        now: datetime | None = None,
    ) -> "ViewDelegation":
        """Create a new opaque delegation ticket."""
        moment = now or utc_now()
        return cls(
            ticket=token_urlsafe(24),
            resource_type=resource_type,
            resource_id=resource_id,
            owner_key=owner_key,
            action=action,
            expires_at=moment + ttl,
        )

    @staticmethod
    def hash_ticket(ticket: str) -> str:
        """Stable hash stored server-side; the raw ticket is never stored."""
        return sha256(ticket.encode("utf-8")).hexdigest()

    @property
    def ticket_hash(self) -> str:
        """Stable hash stored server-side; the raw ticket is never stored."""
        return self.hash_ticket(self.ticket)

    def expired(self, now: datetime | None = None) -> bool:
        """Whether the delegation is no longer valid by time."""
        moment = now or utc_now()
        return moment >= self.expires_at
