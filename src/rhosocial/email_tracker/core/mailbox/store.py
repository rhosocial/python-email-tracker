# src/rhosocial/email_tracker/core/mailbox/store.py

"""Mailbox store contracts and mailbox-level value objects."""

from __future__ import annotations

import email.policy
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from email.parser import BytesHeaderParser
from typing import ClassVar

from rhosocial.email_tracker.core.message.address import EmailAddress
from rhosocial.email_tracker.core.message.envelope import Envelope
from rhosocial.email_tracker.core.message.headers import MailHeaders
from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.message.threading import ThreadingHeaders
from rhosocial.email_tracker.core.mime.header import HeaderReader


class MessageFlags:
    """Normalize flag collections from IMAP-style strings or iterables."""

    @classmethod
    def of(cls, flags: Iterable[str] | str | None) -> frozenset[str]:
        """Return a de-duplicated flag set; a bare string is one flag."""
        if flags is None:
            return frozenset()
        if isinstance(flags, str):
            return frozenset({flags}) if flags else frozenset()
        return frozenset(str(flag) for flag in flags if str(flag))


@dataclass(frozen=True, slots=True)
class MessageSummary:
    """Header-only projection of a stored message."""

    uid: str
    message_id: str | None = None
    subject: str = ""
    sender: EmailAddress | None = None
    date: datetime | None = None
    size: int = 0
    flags: frozenset[str] = frozenset()
    internal_date: datetime | None = None

    @classmethod
    def from_raw(
        cls,
        uid: str,
        raw: bytes,
        flags: Iterable[str] | str = (),
        internal_date: datetime | None = None,
    ) -> MessageSummary:
        """Build a summary by parsing headers only; never raises."""
        headers = cls.header_view(raw)
        envelope = Envelope.from_headers(headers)
        threading = ThreadingHeaders.from_headers(headers)
        return cls(
            uid=uid,
            message_id=threading.message_id,
            subject=envelope.subject,
            sender=envelope.author,
            date=envelope.date,
            size=len(raw),
            flags=MessageFlags.of(flags),
            internal_date=internal_date or datetime.now(timezone.utc),
        )

    @classmethod
    def header_view(cls, raw: bytes) -> MailHeaders:
        """Decoded headers of *raw* without touching the body."""
        try:
            message = BytesHeaderParser(policy=email.policy.default).parsebytes(raw)
            return HeaderReader().read(message)
        except Exception:
            return MailHeaders()


@dataclass(frozen=True, slots=True)
class MailboxQuery:
    """Filter and window applied by MailboxStore.list.

    The window is always bounded: ``limit`` defaults to the maximum page size
    and may not exceed it, so leaving the field out can never ask a mailbox for
    an unbounded number of summaries.
    """

    #: The largest page one query may return.
    MAX_PAGE_SIZE: ClassVar[int] = 100

    sender: str | None = None
    subject: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    flags: frozenset[str] = frozenset()
    offset: int = 0
    limit: int = MAX_PAGE_SIZE

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= self.MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {self.MAX_PAGE_SIZE}")

    def matches(self, summary: MessageSummary) -> bool:
        """Whether *summary* satisfies every populated filter."""
        if self.sender is not None:
            if summary.sender is None:
                return False
            if self.sender.casefold() not in summary.sender.address.casefold():
                return False
        if self.subject is not None:
            if self.subject.casefold() not in summary.subject.casefold():
                return False
        if self.since is not None:
            if summary.date is None:
                return False
            if self.as_utc(summary.date) < self.as_utc(self.since):
                return False
        if self.until is not None:
            if summary.date is None:
                return False
            if self.as_utc(summary.date) > self.as_utc(self.until):
                return False
        if self.flags:
            wanted = {flag.casefold() for flag in self.flags}
            present = {flag.casefold() for flag in summary.flags}
            if not wanted <= present:
                return False
        return True

    def apply(self, summaries: Sequence[MessageSummary]) -> tuple[MessageSummary, ...]:
        """Filter, then apply offset and the bounded page size."""
        matched = [summary for summary in summaries if self.matches(summary)]
        return tuple(matched[self.offset : self.offset + self.limit])

    @classmethod
    def as_utc(cls, moment: datetime) -> datetime:
        """Normalize naive datetimes to UTC for safe comparison."""
        if moment.tzinfo is None:
            return moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)


class MailboxStore(ABC):
    """One mailbox folder: append, read, list and delete by UID.

    The contract is protocol-shaped so an IMAP adapter can implement it
    later; the in-memory implementation backs tests and offline use.
    """

    @abstractmethod
    def list(self, query: MailboxQuery | None = None) -> tuple[MessageSummary, ...]:
        """Summaries in ascending UID order, optionally filtered and always bounded."""

    @abstractmethod
    def count_matches(self, query: MailboxQuery) -> int:
        """Number of stored messages satisfying *query*'s filters, ignoring its window."""

    @abstractmethod
    def get(self, uid: str) -> MailMessage | None:
        """Fully parsed message for *uid*, or None when absent."""

    @abstractmethod
    def append(
        self,
        raw: bytes,
        flags: Iterable[str] = (),
        internal_date: datetime | None = None,
    ) -> str:
        """Store raw RFC 5322 bytes and return the assigned UID."""

    @abstractmethod
    def delete(self, uid: str) -> bool:
        """Remove *uid*; True when it existed."""

    @abstractmethod
    def count(self) -> int:
        """Number of stored messages."""


class AsyncMailboxStore(ABC):
    """Async twin of :class:`MailboxStore` for the server request path."""

    @abstractmethod
    async def list(self, query: MailboxQuery | None = None) -> tuple[MessageSummary, ...]:
        """Summaries in ascending UID order, optionally filtered and always bounded."""

    @abstractmethod
    async def count_matches(self, query: MailboxQuery) -> int:
        """Number of stored messages satisfying *query*'s filters, ignoring its window."""

    @abstractmethod
    async def get(self, uid: str) -> MailMessage | None:
        """Fully parsed message for *uid*, or None when absent."""

    @abstractmethod
    async def append(
        self,
        raw: bytes,
        flags: Iterable[str] = (),
        internal_date: datetime | None = None,
    ) -> str:
        """Store raw RFC 5322 bytes and return the assigned UID."""

    @abstractmethod
    async def delete(self, uid: str) -> bool:
        """Remove *uid*; True when it existed."""

    @abstractmethod
    async def count(self) -> int:
        """Number of stored messages."""
