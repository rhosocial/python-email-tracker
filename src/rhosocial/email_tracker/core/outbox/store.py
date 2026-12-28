# src/rhosocial/email_tracker/core/outbox/store.py

"""Outbox draft/send state."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class DraftRecord:
    draft_id: str
    owner_key: str
    to: tuple[str, ...]
    subject: str
    text: str
    html: str | None
    cc: tuple[str, ...] = ()
    bcc: tuple[str, ...] = ()
    account_id: str | None = None
    status: str = "draft"
    created_at: datetime = field(default_factory=_utc_now)
    sent_at: datetime | None = None
    idempotency_key: str | None = None


class OutboxStore(ABC):
    @abstractmethod
    def create(self, draft: DraftRecord) -> DraftRecord:
        ...

    @abstractmethod
    def get(self, owner_key: str, draft_id: str) -> DraftRecord | None:
        ...

    @abstractmethod
    def mark_sent(self, owner_key: str, draft_id: str, idempotency_key: str) -> tuple[DraftRecord | None, bool]:
        ...


class AsyncOutboxStore(ABC):
    @abstractmethod
    async def create(self, draft: DraftRecord) -> DraftRecord:
        ...

    @abstractmethod
    async def get(self, owner_key: str, draft_id: str) -> DraftRecord | None:
        ...

    @abstractmethod
    async def mark_sent(self, owner_key: str, draft_id: str, idempotency_key: str) -> tuple[DraftRecord | None, bool]:
        ...


class InMemoryOutboxStore(OutboxStore):
    def __init__(self) -> None:
        self._drafts: dict[str, DraftRecord] = {}
        self._sent_keys: dict[str, str] = {}

    def create(self, draft: DraftRecord) -> DraftRecord:
        self._drafts[draft.draft_id] = draft
        return draft

    def get(self, owner_key: str, draft_id: str) -> DraftRecord | None:
        item = self._drafts.get(draft_id)
        return item if item and item.owner_key == owner_key else None

    def mark_sent(self, owner_key: str, draft_id: str, idempotency_key: str) -> tuple[DraftRecord | None, bool]:
        existing = self._sent_keys.get(idempotency_key)
        if existing is not None:
            draft = self._drafts.get(existing)
            if draft and draft.owner_key == owner_key:
                return draft, True
            return None, False
        draft = self.get(owner_key, draft_id)
        if draft is None:
            return None, False
        draft.status = "sent"
        draft.sent_at = _utc_now()
        draft.idempotency_key = idempotency_key
        self._sent_keys[idempotency_key] = draft_id
        return draft, False


class AsyncInMemoryOutboxStore(AsyncOutboxStore):
    def __init__(self) -> None:
        self._inner = InMemoryOutboxStore()

    async def create(self, draft: DraftRecord) -> DraftRecord:
        return self._inner.create(draft)

    async def get(self, owner_key: str, draft_id: str) -> DraftRecord | None:
        return self._inner.get(owner_key, draft_id)

    async def mark_sent(self, owner_key: str, draft_id: str, idempotency_key: str) -> tuple[DraftRecord | None, bool]:
        return self._inner.mark_sent(owner_key, draft_id, idempotency_key)


def new_draft(*, owner_key: str, to: tuple[str, ...], subject: str, text: str, html: str | None, cc: tuple[str, ...] = (), bcc: tuple[str, ...] = (), account_id: str | None = None) -> DraftRecord:
    return DraftRecord(draft_id=str(uuid4()), owner_key=owner_key, to=to, subject=subject, text=text, html=html, cc=cc, bcc=bcc, account_id=account_id)
