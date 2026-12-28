# src/rhosocial/email_tracker/core/account/store.py

"""Storage contracts for accounts, servers and capability snapshots."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import replace

from rhosocial.email_tracker.core.account.models import (
    CapabilitySnapshot,
    MailAccount,
    MailServer,
    OwnerKey,
    ServerStatus,
)


class AccountStore(ABC):
    """Owner-scoped account/server registry."""

    @abstractmethod
    def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        """List accounts for owner."""

    @abstractmethod
    def get_account(self, owner: OwnerKey, account_id: str) -> MailAccount | None:
        """Get one account."""

    @abstractmethod
    def upsert_account(self, account: MailAccount) -> MailAccount:
        """Create or update account."""

    @abstractmethod
    def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        """List servers for owner."""

    @abstractmethod
    def get_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        """Get one server."""

    @abstractmethod
    def upsert_server(self, server: MailServer) -> MailServer:
        """Create or update server."""

    @abstractmethod
    def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        """Soft-detach server (keep cache)."""

    @abstractmethod
    def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        """Hard-remove server record (cache purge handled by service)."""


class AsyncAccountStore(ABC):
    """Async twin of :class:`AccountStore`."""

    @abstractmethod
    async def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        ...

    @abstractmethod
    async def get_account(self, owner: OwnerKey, account_id: str) -> MailAccount | None:
        ...

    @abstractmethod
    async def upsert_account(self, account: MailAccount) -> MailAccount:
        ...

    @abstractmethod
    async def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        ...

    @abstractmethod
    async def get_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        ...

    @abstractmethod
    async def upsert_server(self, server: MailServer) -> MailServer:
        ...

    @abstractmethod
    async def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        ...

    @abstractmethod
    async def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        ...


class InMemoryAccountStore(AccountStore):
    """In-memory owner-scoped registry."""

    def __init__(self) -> None:
        self._accounts: dict[str, MailAccount] = {}
        self._servers: dict[str, MailServer] = {}

    def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        return tuple(a for a in self._accounts.values() if a.owner == owner)

    def get_account(self, owner: OwnerKey, account_id: str) -> MailAccount | None:
        item = self._accounts.get(account_id)
        return item if item and item.owner == owner else None

    def upsert_account(self, account: MailAccount) -> MailAccount:
        self._accounts[account.id] = account
        return account

    def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        items = [s for s in self._servers.values() if s.owner == owner]
        if account_id is not None:
            items = [s for s in items if s.account_id == account_id]
        return tuple(items)

    def get_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        item = self._servers.get(server_id)
        return item if item and item.owner == owner else None

    def upsert_server(self, server: MailServer) -> MailServer:
        self._servers[server.id] = server
        return server

    def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        item = self.get_server(owner, server_id)
        if item is None:
            return None
        updated = replace(item, enabled=False, status=ServerStatus.DETACHED)
        self._servers[server_id] = updated
        return updated

    def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        item = self.get_server(owner, server_id)
        if item is None:
            return False
        del self._servers[server_id]
        return True


class AsyncInMemoryAccountStore(AsyncAccountStore):
    """Async wrapper over in-memory registry."""

    def __init__(self) -> None:
        self._inner = InMemoryAccountStore()

    async def list_accounts(self, owner: OwnerKey) -> tuple[MailAccount, ...]:
        return self._inner.list_accounts(owner)

    async def get_account(self, owner: OwnerKey, account_id: str) -> MailAccount | None:
        return self._inner.get_account(owner, account_id)

    async def upsert_account(self, account: MailAccount) -> MailAccount:
        return self._inner.upsert_account(account)

    async def list_servers(self, owner: OwnerKey, account_id: str | None = None) -> tuple[MailServer, ...]:
        return self._inner.list_servers(owner, account_id)

    async def get_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        return self._inner.get_server(owner, server_id)

    async def upsert_server(self, server: MailServer) -> MailServer:
        return self._inner.upsert_server(server)

    async def detach_server(self, owner: OwnerKey, server_id: str) -> MailServer | None:
        return self._inner.detach_server(owner, server_id)

    async def purge_server(self, owner: OwnerKey, server_id: str) -> bool:
        return self._inner.purge_server(owner, server_id)
