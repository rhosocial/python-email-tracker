# src/rhosocial/email_tracker/core/delegation/store.py

"""Delegation ticket store (48h, owner-bound)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from hashlib import sha256

from rhosocial.email_tracker.core.message.delegation import ViewDelegation


class DelegationStore(ABC):
    """Store delegation hashes, never raw tickets."""

    @abstractmethod
    def save(self, delegation: ViewDelegation) -> ViewDelegation:
        ...

    @abstractmethod
    def resolve(self, ticket: str, *, owner_key: str) -> ViewDelegation | None:
        ...

    @abstractmethod
    def revoke(self, ticket: str, *, owner_key: str) -> bool:
        ...


class AsyncDelegationStore(ABC):
    @abstractmethod
    async def save(self, delegation: ViewDelegation) -> ViewDelegation:
        ...

    @abstractmethod
    async def resolve(self, ticket: str, *, owner_key: str) -> ViewDelegation | None:
        ...

    @abstractmethod
    async def revoke(self, ticket: str, *, owner_key: str) -> bool:
        ...


class InMemoryDelegationStore(DelegationStore):
    def __init__(self) -> None:
        self._items: dict[str, ViewDelegation] = {}

    @staticmethod
    def _digest(ticket: str) -> str:
        return sha256(ticket.encode("utf-8")).hexdigest()

    def save(self, delegation: ViewDelegation) -> ViewDelegation:
        self._items[self._digest(delegation.ticket)] = delegation
        return delegation

    def resolve(self, ticket: str, *, owner_key: str) -> ViewDelegation | None:
        item = self._items.get(self._digest(ticket))
        if item is None or item.expired():
            return None
        if item.owner_key != owner_key:
            # Backward/forward compat: accept canonical vs raw-subject forms.
            stored = item.owner_key
            if not (stored == f"local:{owner_key}" or stored.endswith(f"|{owner_key}") or owner_key == f"local:{stored}" or owner_key.endswith(f"|{stored}")):
                return None
        return item

    def revoke(self, ticket: str, *, owner_key: str) -> bool:
        key = self._digest(ticket)
        item = self._items.get(key)
        if item is None or item.owner_key != owner_key:
            return False
        del self._items[key]
        return True


class AsyncInMemoryDelegationStore(AsyncDelegationStore):
    def __init__(self) -> None:
        self._inner = InMemoryDelegationStore()

    async def save(self, delegation: ViewDelegation) -> ViewDelegation:
        return self._inner.save(delegation)

    async def resolve(self, ticket: str, *, owner_key: str) -> ViewDelegation | None:
        return self._inner.resolve(ticket, owner_key=owner_key)

    async def revoke(self, ticket: str, *, owner_key: str) -> bool:
        return self._inner.revoke(ticket, owner_key=owner_key)
