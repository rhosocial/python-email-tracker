# src/rhosocial/email_tracker/core/protocol/contracts.py

"""Protocol family contracts.

Provider modules implement these contracts selectively. The core gates actions
by capability snapshot, not by provider name.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from rhosocial.email_tracker.core.account.models import CapabilitySnapshot, MailServer
from rhosocial.email_tracker.core.mailbox.store import MailboxQuery, MessageSummary
from rhosocial.email_tracker.core.message.message import MailMessage


@dataclass(frozen=True, slots=True)
class RemoteSearchResult:
    """Normalized remote search hit."""

    uid: str
    mailbox: str
    source: str = "remote"


class MailProtocol(ABC):
    """Common base for protocol-family contracts."""

    role: str

    @abstractmethod
    async def probe(self, server: MailServer) -> CapabilitySnapshot:
        """Probe server capabilities without side effects."""


class ImapProtocol(MailProtocol, ABC):
    """IMAP contract (read/search/classify)."""

    role = "imap"

    @abstractmethod
    async def list_messages(
        self, server: MailServer, query: MailboxQuery | None = None
    ) -> tuple[MessageSummary, ...]:
        """List message summaries."""

    @abstractmethod
    async def fetch_message(self, server: MailServer, uid: str) -> MailMessage | None:
        """Fetch one message."""

    @abstractmethod
    async def search_messages(
        self, server: MailServer, query: MailboxQuery
    ) -> tuple[RemoteSearchResult, ...]:
        """Search messages on the remote server when supported."""

    @abstractmethod
    async def move_message(self, server: MailServer, uid: str, mailbox: str) -> bool:
        """Move a message to another mailbox."""

    @abstractmethod
    async def set_flags(
        self, server: MailServer, uid: str, flags: Sequence[str], *, mode: str = "replace"
    ) -> bool:
        """Update flags."""


class PopProtocol(MailProtocol, ABC):
    """POP3 contract (limited retrieval)."""

    role = "pop3"


class SmtpProtocol(MailProtocol, ABC):
    """SMTP contract (send/outbox delivery)."""

    role = "smtp"

    @abstractmethod
    async def send_raw(self, server: MailServer, raw: bytes, *, envelope_from: str, rcpt_to: Sequence[str]) -> dict[str, Any]:
        """Send a raw RFC 5322 message. Returns provider receipt metadata."""
