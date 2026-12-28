# src/rhosocial/email_tracker/storage/postgres_accounts.py

"""PostgreSQL-backed account/server store (fresh schema)."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from rhosocial.email_tracker.core.account.models import AuthMode, MailAccount, MailServer, OwnerKey, ProtocolRole, ServerStatus
from rhosocial.email_tracker.core.account.store import AsyncAccountStore


class PostgresAccountStore(AsyncAccountStore):
    def __init__(self, pool: Any, *, schema: str = "mail") -> None:
        self.pool = pool
        self.schema = schema

    def _q(self, sql: str) -> str:
        return sql.format(schema=self.schema)

    async def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("SELECT id, owner_key, address, provider_id, display_name, status, created_at FROM {schema}.mail_accounts WHERE owner_key=%s ORDER BY created_at"), (str(owner),))
            rows = await cur.fetchall()
        return tuple(MailAccount(id=r[0], owner=owner, address=r[2], provider_id=r[3], display_name=r[4], status=r[5], created_at=r[6]) for r in rows)

    async def get_account(self, owner: OwnerKey, account_id: str) -> MailAccount | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("SELECT id, owner_key, address, provider_id, display_name, status, created_at FROM {schema}.mail_accounts WHERE owner_key=%s AND id=%s"), (str(owner), account_id))
            row = await cur.fetchone()
        if row is None:
            return None
        return MailAccount(id=row[0], owner=owner, address=row[2], provider_id=row[3], display_name=row[4], status=row[5], created_at=row[6])

    async def upsert_account(self, account: MailAccount) -> MailAccount:
        async with self.pool.connection() as conn:
            await conn.execute(self._q("""
                INSERT INTO {schema}.mail_accounts (id, owner_key, address, provider_id, display_name, status, created_at, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,NOW())
                ON CONFLICT (id) DO UPDATE SET address=EXCLUDED.address, provider_id=EXCLUDED.provider_id, display_name=EXCLUDED.display_name, status=EXCLUDED.status, updated_at=NOW()
            """), (account.id, str(account.owner), account.address, account.provider_id, account.display_name, account.status, account.created_at))
            await conn.commit()
        return account

    async def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        sql = "SELECT id,account_id,owner_key,role,name,host,port,username,credential_ref,tls_mode,auth_mode,enabled,status,config_json,created_at FROM {schema}.mail_servers WHERE owner_key=%s"
        params: list[Any] = [str(owner)]
        if account_id is not None:
            sql += " AND account_id=%s"
            params.append(account_id)
        sql += " ORDER BY created_at"
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q(sql), tuple(params))
            rows = await cur.fetchall()
        return tuple(self._server_row(owner, r) for r in rows)

    async def get_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("SELECT id,account_id,owner_key,role,name,host,port,username,credential_ref,tls_mode,auth_mode,enabled,status,config_json,created_at FROM {schema}.mail_servers WHERE owner_key=%s AND id=%s"), (str(owner), server_id))
            row = await cur.fetchone()
        if row is None:
            return None
        return self._server_row(owner, row)

    async def upsert_server(self, server: MailServer) -> MailServer:
        async with self.pool.connection() as conn:
            await conn.execute(self._q("""
                INSERT INTO {schema}.mail_servers (id,account_id,owner_key,role,name,host,port,username,credential_ref,tls_mode,auth_mode,enabled,status,config_json,created_at,updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, host=EXCLUDED.host, port=EXCLUDED.port, username=EXCLUDED.username, credential_ref=EXCLUDED.credential_ref, tls_mode=EXCLUDED.tls_mode, auth_mode=EXCLUDED.auth_mode, enabled=EXCLUDED.enabled, status=EXCLUDED.status, config_json=EXCLUDED.config_json, updated_at=NOW()
            """), (server.id, server.account_id, str(server.owner), server.role.value, server.display_name, server.host, server.port, server.username, server.credential_ref, server.tls_mode, server.auth_mode.value, server.enabled, server.status.value, json.dumps(server.config), server.created_at))
            await conn.commit()
        return server

    async def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        server = await self.get_server(owner, server_id)
        if server is None:
            return None
        updated = replace(server, enabled=False, status=ServerStatus.DETACHED)
        async with self.pool.connection() as conn:
            await conn.execute(self._q("UPDATE {schema}.mail_servers SET enabled=FALSE, status='detached', detached_at=NOW(), updated_at=NOW() WHERE owner_key=%s AND id=%s"), (str(owner), server_id))
            await conn.commit()
        return updated

    async def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(self._q("DELETE FROM {schema}.mail_servers WHERE owner_key=%s AND id=%s"), (str(owner), server_id))
            await conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _server_row(owner: OwnerKey, row: Any) -> MailServer:
        return MailServer(id=row[0], account_id=row[1], owner=owner, role=ProtocolRole(row[3]), display_name=row[4] or "", host=row[5], port=row[6], username=row[7], credential_ref=row[8], tls_mode=row[9], auth_mode=AuthMode(row[10]), enabled=row[11], status=ServerStatus(row[12]), config=row[13] or {}, created_at=row[14])
