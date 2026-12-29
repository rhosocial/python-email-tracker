# src/rhosocial/email_tracker/storage/postgres_delegations.py

"""PostgreSQL-backed delegation repository over the mail model.

The row is the :class:`~rhosocial.email_tracker.storage.schema.MailDelegation`
model, keyed by the ticket's hash; the raw ticket never reaches a row.  A
re-save refreshes the expiry of an existing ticket -- the model layer has no
``INSERT ... ON CONFLICT DO UPDATE``, so the row is loaded and its expiry
changed, which is the same observable outcome for one caller.
"""

from __future__ import annotations

from typing import Any

from rhosocial.activerecord.backend.expression import FunctionCall

from rhosocial.email_tracker.core.delegation.store import AsyncDelegationStore
from rhosocial.email_tracker.core.message.delegation import ViewDelegation
from rhosocial.email_tracker.storage import schema


class PostgresDelegationStore(AsyncDelegationStore):
    """Live view tickets, read and written through the model."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def save(self, delegation: ViewDelegation) -> ViewDelegation:
        async with self.pool.connection():
            row = await schema.MailDelegation.find_one(delegation.ticket_hash)
            if row is None:
                row = schema.MailDelegation(
                    ticket_hash=delegation.ticket_hash,
                    owner_key=delegation.owner_key,
                    resource_type=delegation.resource_type,
                    resource_id=delegation.resource_id,
                    action=delegation.action,
                    expires_at=delegation.expires_at,
                )
            else:
                row.expires_at = delegation.expires_at
            await row.save()
        return delegation

    async def resolve(self, ticket: str, *, owner_key: str) -> ViewDelegation | None:
        ticket_hash = ViewDelegation.hash_ticket(ticket)
        async with self.pool.connection() as backend:
            row = await (
                schema.MailDelegation.query()
                .where(
                    (schema.MailDelegation.c.ticket_hash == ticket_hash)
                    & schema.MailDelegation.c.revoked_at.is_null()
                    & (schema.MailDelegation.c.expires_at > FunctionCall(backend.dialect, "NOW"))
                )
                .one()
            )
            if row is None:
                return None
            if not self._same_owner(row.owner_key, owner_key):
                return None
            row.last_accessed_at = schema.Clock.now()
            await row.save()
        return ViewDelegation(
            ticket=ticket,
            owner_key=row.owner_key,
            resource_type=row.resource_type,
            resource_id=row.resource_id,
            action=row.action,
            expires_at=row.expires_at,
        )

    async def revoke(self, ticket: str, *, owner_key: str) -> bool:
        ticket_hash = ViewDelegation.hash_ticket(ticket)
        async with self.pool.connection():
            row = await schema.MailDelegation.find_one(ticket_hash)
            if row is None or row.revoked_at is not None:
                return False
            if not self._same_owner(row.owner_key, owner_key):
                return False
            row.revoked_at = schema.Clock.now()
            await row.save()
        return True

    @staticmethod
    def _same_owner(stored: str, owner_key: str) -> bool:
        """Whether two owner keys name the same owner under the legacy forms."""
        return (
            stored == owner_key
            or stored == f"local:{owner_key}"
            or stored.endswith(f"|{owner_key}")
            or owner_key == f"local:{stored}"
            or owner_key.endswith(f"|{stored}")
        )
