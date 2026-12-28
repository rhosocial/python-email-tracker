# src/rhosocial/email_tracker/storage/postgres_delegations.py

"""PostgreSQL-backed delegation store (fresh schema)."""

from __future__ import annotations

from typing import Any

from rhosocial.email_tracker.core.delegation.store import AsyncDelegationStore
from rhosocial.email_tracker.core.message.delegation import ViewDelegation


class PostgresDelegationStore(AsyncDelegationStore):
    def __init__(self, pool: Any, *, schema: str = "mail") -> None:
        self.pool = pool
        self.schema = schema

    def _q(self, sql: str) -> str:
        return sql.format(schema=self.schema)

    async def save(self, delegation: ViewDelegation) -> ViewDelegation:
        async with self.pool.connection() as conn:
            await conn.execute(self._q("""
                INSERT INTO {schema}.mail_delegations
                (ticket_hash, owner_key, resource_type, resource_id, action, expires_at, revoked_at, created_at, last_accessed_at)
                VALUES (%s,%s,%s,%s,%s,%s,NULL,NOW(),NULL)
                ON CONFLICT (ticket_hash) DO UPDATE SET expires_at=EXCLUDED.expires_at
            """), (delegation.ticket_hash, delegation.owner_key, delegation.resource_type, delegation.resource_id, delegation.action, delegation.expires_at))
            await conn.commit()
        return delegation

    async def resolve(self, ticket: str, *, owner_key: str) -> ViewDelegation | None:
        ticket_hash = ViewDelegation.hash_ticket(ticket)
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("""
                SELECT ticket_hash, owner_key, resource_type, resource_id, action, expires_at
                FROM {schema}.mail_delegations
                WHERE ticket_hash=%s AND revoked_at IS NULL AND expires_at > NOW()
            """), (ticket_hash,))
            row = await cur.fetchone()
            if row is None:
                return None
            stored = row[1]
            if stored != owner_key:
                if not (stored == f"local:{owner_key}" or stored.endswith(f"|{owner_key}") or owner_key == f"local:{stored}" or owner_key.endswith(f"|{stored}")):
                    return None
            await conn.execute(self._q("UPDATE {schema}.mail_delegations SET last_accessed_at=NOW() WHERE ticket_hash=%s"), (ticket_hash,))
            await conn.commit()
        return ViewDelegation(ticket_hash=row[0], owner_key=row[1], resource_type=row[2], resource_id=row[3], action=row[4], expires_at=row[5], ticket=ticket)

    async def revoke(self, ticket_hash: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("UPDATE {schema}.mail_delegations SET revoked_at=NOW() WHERE ticket_hash=%s AND revoked_at IS NULL"), (ticket_hash,))
            await conn.commit()
            return cur.rowcount > 0
