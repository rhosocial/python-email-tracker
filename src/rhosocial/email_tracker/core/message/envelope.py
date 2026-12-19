# src/rhosocial/email_tracker/core/message/envelope.py

"""The RFC 5322 envelope fields of a message, in typed form."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from rhosocial.email_tracker.core.message.address import EmailAddress
from rhosocial.email_tracker.core.message.headers import MailHeaders


@dataclass(frozen=True, slots=True)
class Envelope:
    """Typed view of the originator, recipient and subject headers."""

    date: datetime | None = None
    subject: str = ""
    from_: tuple[EmailAddress, ...] = ()
    sender: tuple[EmailAddress, ...] = ()
    reply_to: tuple[EmailAddress, ...] = ()
    to: tuple[EmailAddress, ...] = ()
    cc: tuple[EmailAddress, ...] = ()
    bcc: tuple[EmailAddress, ...] = ()

    @property
    def author(self) -> EmailAddress | None:
        """The first From address, falling back to Sender."""
        for group in (self.from_, self.sender):
            if group:
                return group[0]
        return None

    @property
    def recipients(self) -> tuple[EmailAddress, ...]:
        """To + Cc + Bcc in that order."""
        return self.to + self.cc + self.bcc

    @classmethod
    def from_headers(cls, headers: MailHeaders) -> Envelope:
        """Project decoded headers onto the envelope fields."""
        return cls(
            date=cls.parse_date(headers.get("Date")),
            subject=headers.get("Subject", "") or "",
            from_=EmailAddress.parse_list(headers.get("From")),
            sender=EmailAddress.parse_list(headers.get("Sender")),
            reply_to=EmailAddress.parse_list(headers.get("Reply-To")),
            to=EmailAddress.parse_list(headers.get("To")),
            cc=EmailAddress.parse_list(headers.get("Cc")),
            bcc=EmailAddress.parse_list(headers.get("Bcc")),
        )

    @classmethod
    def parse_date(cls, value: str | None) -> datetime | None:
        """Parse an RFC 5322 date, returning None for malformed input.

        Dates without a timezone are interpreted as UTC so every stored
        timestamp is comparable.
        """
        if not value or not value.strip():
            return None
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            parsed = None
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(value.strip())
            except ValueError:
                return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed

    @classmethod
    def empty(cls) -> Envelope:
        """An envelope with no headers at all."""
        return cls()
