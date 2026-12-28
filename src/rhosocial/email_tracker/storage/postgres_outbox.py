# src/rhosocial/email_tracker/storage/postgres_outbox.py

"""PostgreSQL-backed outbox store (fresh schema)."""

from __future__ import annotations

import json
from typing import Any

from rhosocial.email_tracker.core.outbox.store import AsyncOutboxStore, DraftRecord


class PostgresOutboxStore(AsyncOutboxStore):
    def __init__(self, pool: Any, *, schema: str = "mail") -> None:
        self.pool = pool
        self.schema = schema

    def _q(self, sql: str) -> str:
        return sql.format(schema=self.schema)

    async def create(self, draft: DraftRecord) -> DraftRecord:
        async with self.pool.connection() as conn:
            await conn.execute(self._q("""
                INSERT INTO {schema}.mail_outbox
                (id, owner_key, account_id, to_addrs, cc_addrs, bcc_addrs, subject, text_body, html_body, status, idempotency_key, created_at, sent_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """), (draft.draft_id, draft.owner_key, draft.account_id, json.dumps(list(draft.to)), json.dumps(list(draft.cc)), json.dumps(list(draft.bcc)), draft.subject, draft.text, draft.html, draft.status, draft.idempotency_key, draft.created_at, draft.sent_at))
            await conn.commit()
        return draft

    async def get(self, owner_key: str, draft_id: str) -> DraftRecord | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("SELECT id,owner_key,account_id,to_addrs,cc_addrs,bcc_addrs,subject,text_body,html_body,status,idempotency_key,created_at,sent_at FROM {schema}.mail_outbox WHERE owner_key=%s AND id=%s"), (owner_key, draft_id))
            row = await cur.fetchone()
        return self._row(row) if row else None

    async def mark_sent(self, owner_key: str, draft_id: str, idempotency_key: str) -> tuple[DraftRecord | None, bool]:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                # idempotency replay?
                cur = await conn.execute(self._q("SELECT id,owner_key,account_id,to_addrs,cc_addrs,bcc_addrs,subject,text_body,html_body,status,idempotency_key,created_at,sent_at FROM {schema}.mail_outbox WHERE owner_key=%s AND idempotency_key=%s"), (owner_key, idempotency_key))
                row = await cur.fetchone()
                if row is not None:
                    return self._row(row), True
                # key used by another owner? treat as not found/conflict
                cur = await conn.execute(self._q("SELECT owner_key FROM {schema}.mail_outbox WHERE idempotency_key=%s LIMIT 1"), (idempotency_key,))
                other = await cur.fetchone()
                if other is not None:
                    return None, False
                cur = await conn.execute(self._q("SELECT id,owner_key,account_id,to_addrs,cc_addrs,bcc_addrs,subject,text_body,html_body,status,idempotency_key,created_at,sent_at FROM {schema}.mail_outbox WHERE owner_key=%s AND id=%s FOR UPDATE"), (owner_key, draft_id))
                row = await cur.fetchone()
                if row is None:
                    return None, False
                await conn.execute(self._q("UPDATE {schema}.mail_outbox SET status='sent', sent_at=NOW(), idempotency_key=%s WHERE owner_key=%s AND id=%s"), (idempotency_key, owner_key, draft_id))
                cur = await conn.execute(self._q("SELECT id,owner_key,account_id,to_addrs,cc_addrs,bcc_addrs,subject,text_body,html_body,status,idempotency_key,created_at,sent_at FROM {schema}.mail_outbox WHERE owner_key=%s AND id=%s"), (owner_key, draft_id))
                row = await cur.fetchone()
        return (self._row(row) if row else None), False

    @staticmethod
    def _row(row: Any) -> DraftRecord:
        return DraftRecord(
            draft_id=row[0], owner_key=row[1], account_id=row[2],
            to=tuple(row[3] or []), cc=tuple(row[4] or []), bcc=tuple(row[5] or []),
            subject=row[6] or '', text=row[7] or '', html=row[8],
            status=row[9] or 'draft', idempotency_key=row[10], created_at=row[11], sent_at=row[12],
        )
