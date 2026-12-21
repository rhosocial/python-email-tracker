# src/rhosocial/email_tracker/core/mailbox/memory.py

"""In-memory mailbox stores (sync and async)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from rhosocial.email_tracker.core.mailbox.store import (
    AsyncMailboxStore,
    MailboxQuery,
    MailboxStore,
    MessageFlags,
    MessageSummary,
)
from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.mime.parser import MimeMessageParser


@dataclass(frozen=True, slots=True)
class StoredMessage:
    """Raw bytes plus mailbox metadata kept by the in-memory store."""

    uid: str
    raw: bytes
    flags: frozenset[str]
    internal_date: datetime


class InMemoryMailboxStore(MailboxStore):
    """Dict-backed mailbox store; UIDs are decimal strings from 1 upward.

    Raw bytes are kept and parsed on demand, mirroring how a network-backed
    mailbox behaves. Listing parses headers only.
    """

    def __init__(self, parser: MimeMessageParser | None = None) -> None:
        self.parser = parser if parser is not None else MimeMessageParser()
        self.records: dict[str, StoredMessage] = {}
        self.next_uid = 1

    def list(self, query: MailboxQuery | None = None) -> tuple[MessageSummary, ...]:  # noqa: A003
        summaries = tuple(self.summary(record) for record in self.ordered_records())
        return (query if query is not None else MailboxQuery()).apply(summaries)

    def count_matches(self, query: MailboxQuery) -> int:
        return sum(1 for record in self.ordered_records() if query.matches(self.summary(record)))

    def get(self, uid: str) -> MailMessage | None:
        record = self.records.get(uid)
        if record is None:
            return None
        return self.parser.parse_bytes(record.raw)

    def append(
        self,
        raw: bytes,
        flags: Iterable[str] = (),
        internal_date: datetime | None = None,
    ) -> str:
        uid = str(self.next_uid)
        self.next_uid += 1
        self.records[uid] = StoredMessage(
            uid=uid,
            raw=bytes(raw),
            flags=MessageFlags.of(flags),
            internal_date=internal_date or datetime.now(timezone.utc),
        )
        return uid

    def delete(self, uid: str) -> bool:
        return self.records.pop(uid, None) is not None

    def count(self) -> int:
        return len(self.records)

    def ordered_records(self) -> tuple[StoredMessage, ...]:
        """Records in insertion order, which is ascending UID order."""
        return tuple(self.records.values())

    def summary(self, record: StoredMessage) -> MessageSummary:
        """Header-only summary of one stored record."""
        return MessageSummary.from_raw(record.uid, record.raw, record.flags, record.internal_date)


class AsyncInMemoryMailboxStore(AsyncMailboxStore):
    """Async facade over :class:`InMemoryMailboxStore`.

    In-memory work never blocks, but the async surface is what a future IMAP
    adapter and the server request path will use.
    """

    def __init__(self, store: InMemoryMailboxStore | None = None) -> None:
        self.store = store if store is not None else InMemoryMailboxStore()

    async def list(  # noqa: A003
        self, query: MailboxQuery | None = None
    ) -> tuple[MessageSummary, ...]:
        return self.store.list(query)

    async def count_matches(self, query: MailboxQuery) -> int:
        return self.store.count_matches(query)

    async def get(self, uid: str) -> MailMessage | None:
        return self.store.get(uid)

    async def append(
        self,
        raw: bytes,
        flags: Iterable[str] = (),
        internal_date: datetime | None = None,
    ) -> str:
        return self.store.append(raw, flags, internal_date)

    async def delete(self, uid: str) -> bool:
        return self.store.delete(uid)

    async def count(self) -> int:
        return self.store.count()
