# src/rhosocial/email_tracker/storage/postgres_credentials.py

"""PostgreSQL-backed credential repository over the mail model.

The row is the :class:`~rhosocial.email_tracker.storage.schema.MailCredential`
model.  The secret is a bind value on the way in and a plain value on the way
out; no surface above this repository logs it, and the MCP channel never
reaches it.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from rhosocial.email_tracker.storage import schema


class PostgresCredentialStore:
    """Credentials kept in the database, read and written through the model."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def save(self, *, owner_key: str, secret: str, label: str = "") -> UUID:
        cred_id = uuid.uuid4()
        async with self.pool.connection():
            row = schema.MailCredential(id=cred_id, owner_key=owner_key, label=label, secret=secret)
            await row.save()
        return cred_id

    async def resolve(self, credential_id: UUID, *, owner_key: str | None = None) -> str | None:
        async with self.pool.connection():
            query = schema.MailCredential.query().where(schema.MailCredential.c.id == credential_id)
            if owner_key is not None:
                query = query.where(schema.MailCredential.c.owner_key == owner_key)
            row = await query.one()
        return None if row is None else str(row.secret)
