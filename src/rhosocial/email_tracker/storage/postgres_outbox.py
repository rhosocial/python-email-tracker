# src/rhosocial/email_tracker/storage/postgres_outbox.py

"""PostgreSQL-backed outbox repository over the mail model.

The row is the :class:`~rhosocial.email_tracker.storage.schema.MailOutbox`
model.  The send commit is one pooled transaction with a stable order: replay
lookup, the cross-owner key probe, the row locked with ``FOR UPDATE``, the
update and the reread -- all of them model queries, so a statement is never
spelled here.
"""

from __future__ import annotations

import uuid
from typing import Any

from rhosocial.email_tracker.core.outbox.store import AsyncOutboxStore, DraftRecord
from rhosocial.email_tracker.storage import schema


class PostgresOutboxStore(AsyncOutboxStore):
    """Drafts and their one committed send, read and written through the model."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def create(self, draft: DraftRecord) -> DraftRecord:
        async with self.pool.connection():
            row = schema.MailOutbox(
                id=self._uuid(draft.draft_id),
                owner_key=draft.owner_key,
                account_id=None if draft.account_id is None else self._uuid(draft.account_id),
                to_addrs=list(draft.to),
                cc_addrs=list(draft.cc),
                bcc_addrs=list(draft.bcc),
                subject=draft.subject,
                text_body=draft.text,
                html_body=draft.html,
                status=draft.status,
                idempotency_key=draft.idempotency_key,
                created_at=draft.created_at,
                sent_at=draft.sent_at,
            )
            await row.save()
        return draft

    async def get(self, owner_key: str, draft_id: str) -> DraftRecord | None:
        async with self.pool.connection():
            row = await (
                schema.MailOutbox.query()
                .where(
                    (schema.MailOutbox.c.owner_key == owner_key)
                    & (schema.MailOutbox.c.id == self._uuid(draft_id))
                )
                .one()
            )
        return None if row is None else self._row(row)

    async def mark_sent(
        self, owner_key: str, draft_id: str, idempotency_key: str
    ) -> tuple[DraftRecord | None, bool]:
        async with self.pool.transaction():
            replay = await (
                schema.MailOutbox.query()
                .where(
                    (schema.MailOutbox.c.owner_key == owner_key)
                    & (schema.MailOutbox.c.idempotency_key == idempotency_key)
                )
                .one()
            )
            if replay is not None:
                return self._row(replay), True
            # A key another owner already used is a conflict, not a replay.
            other = await (
                schema.MailOutbox.query()
                .where(schema.MailOutbox.c.idempotency_key == idempotency_key)
                .limit(1)
                .one()
            )
            if other is not None:
                return None, False
            locked = await (
                schema.MailOutbox.query()
                .where(
                    (schema.MailOutbox.c.owner_key == owner_key)
                    & (schema.MailOutbox.c.id == self._uuid(draft_id))
                )
                .for_update()
                .one()
            )
            if locked is None:
                return None, False
            locked.status = "sent"
            locked.sent_at = schema.Clock.now()
            locked.idempotency_key = idempotency_key
            await locked.save()
            reread = await (
                schema.MailOutbox.query()
                .where(
                    (schema.MailOutbox.c.owner_key == owner_key)
                    & (schema.MailOutbox.c.id == self._uuid(draft_id))
                )
                .one()
            )
        return (None if reread is None else self._row(reread)), False

    @staticmethod
    def _uuid(value: Any) -> uuid.UUID:
        """A UUID column value: the model compares on the typed value."""
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))

    @staticmethod
    def _row(row: schema.MailOutbox) -> DraftRecord:
        return DraftRecord(
            draft_id=str(row.id),
            owner_key=row.owner_key,
            account_id=None if row.account_id is None else str(row.account_id),
            to=tuple(row.to_addrs or ()),
            cc=tuple(row.cc_addrs or ()),
            bcc=tuple(row.bcc_addrs or ()),
            subject=row.subject or "",
            text=row.text_body or "",
            html=row.html_body,
            status=row.status or "draft",
            idempotency_key=row.idempotency_key,
            created_at=row.created_at,
            sent_at=row.sent_at,
        )
