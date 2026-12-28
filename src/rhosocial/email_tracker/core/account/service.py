# src/rhosocial/email_tracker/core/account/service.py

"""Account/server management (owner-scoped)."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from rhosocial.email_tracker.core.account.models import MailAccount, MailServer, OwnerKey, ServerStatus
from rhosocial.email_tracker.core.account.store import AccountStore, AsyncAccountStore


class AccountService:
    def __init__(self, store: AccountStore) -> None:
        self.store = store

    def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        return self.store.list_accounts(owner)

    def create_account(self, owner: OwnerKey, *, address: str, provider_id: str, display_name: str = "") -> MailAccount:
        account = MailAccount(id=str(uuid4()), owner=owner, address=address, provider_id=provider_id, display_name=display_name)
        return self.store.upsert_account(account)

    def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        return self.store.list_servers(owner, account_id)

    def add_server(self, owner: OwnerKey, server: MailServer) -> MailServer:
        if server.owner != owner:
            raise ValueError("owner mismatch")
        return self.store.upsert_server(server)

    def update_server(self, owner: OwnerKey, server_id: str, **changes: object) -> MailServer | None:
        existing = self.store.get_server(owner, server_id)
        if existing is None:
            return None
        updated = replace(existing, **changes)
        return self.store.upsert_server(updated)

    def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        return self.store.detach_server(owner, server_id)

    def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        return self.store.purge_server(owner, server_id)


class AsyncAccountService:
    def __init__(self, store: AsyncAccountStore) -> None:
        self.store = store

    async def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        return await self.store.list_accounts(owner)

    async def create_account(self, owner: OwnerKey, *, address: str, provider_id: str, display_name: str = "") -> MailAccount:
        account = MailAccount(id=str(uuid4()), owner=owner, address=address, provider_id=provider_id, display_name=display_name)
        return await self.store.upsert_account(account)

    async def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        return await self.store.list_servers(owner, account_id)

    async def add_server(self, owner: OwnerKey, server: MailServer) -> MailServer:
        if server.owner != owner:
            raise ValueError("owner mismatch")
        return await self.store.upsert_server(server)

    async def update_server(self, owner: OwnerKey, server_id: str, **changes: object) -> MailServer | None:
        existing = await self.store.get_server(owner, server_id)
        if existing is None:
            return None
        updated = replace(existing, **changes)
        return await self.store.upsert_server(updated)

    async def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        return await self.store.detach_server(owner, server_id)

    async def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        return await self.store.purge_server(owner, server_id)
