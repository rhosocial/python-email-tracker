# src/rhosocial/email_tracker/core/message/threading.py

"""Message threading headers: Message-ID, In-Reply-To and References."""

from __future__ import annotations

import re
from dataclasses import dataclass

from rhosocial.email_tracker.core.message.headers import MailHeaders


class MessageIdParser:
    """Extract bare msg-id tokens from RFC 5322 header text."""

    ANGLE_PATTERN = re.compile(r"<([^<>]+)>")

    @classmethod
    def parse(cls, value: str | None) -> tuple[str, ...]:
        """Return msg-ids without angle brackets; never raises."""
        if not value:
            return ()
        matches = tuple(
            token.strip() for token in cls.ANGLE_PATTERN.findall(value) if token.strip()
        )
        if matches:
            return matches
        return tuple(token for token in value.split() if token)

    @classmethod
    def format(cls, message_id: str) -> str:
        """Wrap a bare msg-id in the angle brackets of the wire format."""
        return f"<{message_id.strip().strip('<>')}>"


@dataclass(frozen=True, slots=True)
class ThreadingHeaders:
    """Threading identifiers, stored without angle brackets."""

    message_id: str | None = None
    in_reply_to: tuple[str, ...] = ()
    references: tuple[str, ...] = ()

    @classmethod
    def from_headers(cls, headers: MailHeaders) -> ThreadingHeaders:
        """Read and normalize the three threading headers."""
        message_ids = MessageIdParser.parse(headers.get("Message-ID"))
        return cls(
            message_id=message_ids[0] if message_ids else None,
            in_reply_to=MessageIdParser.parse(headers.get("In-Reply-To")),
            references=MessageIdParser.parse(headers.get("References")),
        )

    @property
    def parent_id(self) -> str | None:
        """The immediate parent: last reference, then In-Reply-To."""
        if self.references:
            return self.references[-1]
        if self.in_reply_to:
            return self.in_reply_to[-1]
        return None

    @property
    def thread_key(self) -> str | None:
        """The conversation root: first reference, then parent, then self."""
        if self.references:
            return self.references[0]
        if self.in_reply_to:
            return self.in_reply_to[0]
        return self.message_id

    @property
    def message_id_header(self) -> str | None:
        """The Message-ID as it appears on the wire, angle brackets included."""
        if self.message_id is None:
            return None
        return MessageIdParser.format(self.message_id)

    @classmethod
    def empty(cls) -> ThreadingHeaders:
        """Threading headers for a message without identifiers."""
        return cls()
