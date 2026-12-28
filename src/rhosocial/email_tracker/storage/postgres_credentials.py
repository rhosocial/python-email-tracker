# src/rhosocial/email_tracker/storage/postgres_credentials.py

"""PostgreSQL-backed credential store (secrets stored in DB, never exposed via MCP)."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4


class PostgresCredentialStore:
    def __init__(self, pool: Any, *, schema: str = "mail") -> None:
        self.pool = pool
        self.schema = schema

    def _q(self, sql: str) -> str:
        return sql.format(schema=self.schema)

    async def save(self, *, owner_key: str, secret: str, label: str = "") -> UUID:
        cred_id = uuid4()
        async with self.pool.connection() as conn:
            await conn.execute(self._q(
                "INSERT INTO {schema}.mail_credentials (id, owner_key, label, secret) VALUES (%s,%s,%s,%s)"
            ), (cred_id, owner_key, label, secret))
            await conn.commit()
        return cred_id

    async def resolve(self, credential_id: UUID, *, owner_key: str | None = None) -> str | None:
        async with self.pool.connection() as conn:
            if owner_key is None:
                cur = await conn.execute(self._q("SELECT secret FROM {schema}.mail_credentials WHERE id=%s"), (credential_id,))
            else:
                cur = await conn.execute(self._q("SELECT secret FROM {schema}.mail_credentials WHERE id=%s AND owner_key=%s"), (credential_id, owner_key))
            row = await cur.fetchone()
        return None if row is None else str(row[0])
