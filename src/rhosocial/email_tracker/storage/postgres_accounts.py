# src/rhosocial/email_tracker/storage/postgres_accounts.py

"""PostgreSQL-backed account/server repository over the mail models.

The rows are the :class:`~rhosocial.email_tracker.storage.schema.MailAccount`
and :class:`~rhosocial.email_tracker.storage.schema.MailServer` models; this
class only maps the domain objects onto them.  Every query runs inside one
pooled connection, so the framework publishes that backend on its context
variable and the model reads and writes it without a second binding.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from rhosocial.email_tracker.core.account.models import (
    AuthMode,
    MailAccount,
    MailServer,
    OwnerKey,
    ProtocolRole,
    ServerStatus,
)
from rhosocial.email_tracker.core.account.store import AsyncAccountStore
from rhosocial.email_tracker.storage import schema


class PostgresAccountStore(AsyncAccountStore):
    """Accounts and their server endpoints, read and written through the models.

    An upsert is a *read, then write*: the model layer has no
    ``INSERT ... ON CONFLICT DO UPDATE`` operation, so an existing row is
    loaded, changed and saved, and a missing one is created.  Two callers
    racing on the same key are not serialised by the database (see the models'
    unique keys); the repository reports that gap rather than reintroducing a
    hand-built statement.
    """

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        async with self.pool.connection():
            rows = await (
                schema.MailAccount.query()
                .where(schema.MailAccount.c.owner_key == str(owner))
                .order_by((schema.MailAccount.c.created_at, "ASC"))
                .all()
            )
        return tuple(self._account(owner, row) for row in rows)

    async def get_account(self, owner: OwnerKey, account_id: str) -> MailAccount | None:
        async with self.pool.connection():
            row = await (
                schema.MailAccount.query()
                .where(
                    (schema.MailAccount.c.owner_key == str(owner))
                    & (schema.MailAccount.c.id == self._uuid(account_id))
                )
                .one()
            )
        return None if row is None else self._account(owner, row)

    async def upsert_account(self, account: MailAccount) -> MailAccount:
        values = {
            "owner_key": str(account.owner),
            "address": account.address,
            "provider_id": account.provider_id,
            "display_name": account.display_name,
            "status": account.status,
            "created_at": account.created_at,
            "updated_at": schema.Clock.now(),
        }
        async with self.pool.connection():
            row = await schema.MailAccount.find_one(account.id)
            if row is None:
                row = schema.MailAccount(id=account.id, **values)
            else:
                for name, value in values.items():
                    setattr(row, name, value)
            await row.save()
        return account

    async def list_servers(
        self, owner: OwnerKey, account_id: str | None = None
    ) -> tuple[MailServer, ...]:
        async with self.pool.connection():
            condition = schema.MailServer.c.owner_key == str(owner)
            if account_id is not None:
                condition = condition & (schema.MailServer.c.account_id == self._uuid(account_id))
            rows = await (
                schema.MailServer.query()
                .where(condition)
                .order_by((schema.MailServer.c.created_at, "ASC"))
                .all()
            )
        return tuple(self._server(owner, row) for row in rows)

    async def get_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        async with self.pool.connection():
            row = await (
                schema.MailServer.query()
                .where(
                    (schema.MailServer.c.owner_key == str(owner))
                    & (schema.MailServer.c.id == self._uuid(server_id))
                )
                .one()
            )
        return None if row is None else self._server(owner, row)

    async def upsert_server(self, server: MailServer) -> MailServer:
        values = {
            "account_id": server.account_id,
            "owner_key": str(server.owner),
            "role": server.role.value,
            "name": server.display_name,
            "host": server.host,
            "port": server.port,
            "username": server.username,
            "credential_ref": server.credential_ref,
            "tls_mode": server.tls_mode,
            "auth_mode": server.auth_mode.value,
            "enabled": server.enabled,
            "status": server.status.value,
            "config_json": dict(server.config),
            "created_at": server.created_at,
            "updated_at": schema.Clock.now(),
        }
        async with self.pool.connection():
            row = await schema.MailServer.find_one(server.id)
            if row is None:
                row = schema.MailServer(id=server.id, **values)
            else:
                for name, value in values.items():
                    setattr(row, name, value)
            await row.save()
        return server

    async def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        server = await self.get_server(owner, server_id)
        if server is None:
            return None
        updated = replace(server, enabled=False, status=ServerStatus.DETACHED)
        async with self.pool.connection():
            row = await (
                schema.MailServer.query()
                .where(
                    (schema.MailServer.c.owner_key == str(owner))
                    & (schema.MailServer.c.id == self._uuid(server_id))
                )
                .one()
            )
            if row is None:  # the row vanished between the read and the write
                return None
            row.enabled = False
            row.status = ServerStatus.DETACHED.value
            row.detached_at = schema.Clock.now()
            row.updated_at = schema.Clock.now()
            await row.save()
        return updated

    async def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        async with self.pool.connection():
            removed = await (
                schema.MailServer.query()
                .where(
                    (schema.MailServer.c.owner_key == str(owner))
                    & (schema.MailServer.c.id == self._uuid(server_id))
                )
                .delete_all()
            )
        return int(removed) > 0

    @staticmethod
    def _uuid(value: Any) -> uuid.UUID:
        """A UUID column value: the model compares on the typed value."""
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))

    @staticmethod
    def _account(owner: OwnerKey, row: schema.MailAccount) -> MailAccount:
        return MailAccount(
            id=row.id,
            owner=owner,
            address=row.address,
            provider_id=row.provider_id,
            display_name=row.display_name,
            status=row.status,
            created_at=row.created_at,
        )

    @staticmethod
    def _server(owner: OwnerKey, row: schema.MailServer) -> MailServer:
        return MailServer(
            id=row.id,
            account_id=row.account_id,
            owner=owner,
            role=ProtocolRole(row.role),
            display_name=row.name or "",
            host=row.host,
            port=row.port,
            username=row.username,
            credential_ref=row.credential_ref,
            tls_mode=row.tls_mode,
            auth_mode=AuthMode(row.auth_mode),
            enabled=row.enabled,
            status=ServerStatus(row.status),
            config=row.config_json or {},
            created_at=row.created_at,
        )
