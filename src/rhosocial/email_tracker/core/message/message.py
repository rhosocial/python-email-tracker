# src/rhosocial/email_tracker/core/message/message.py

"""The aggregate mail message value."""

from __future__ import annotations

from dataclasses import dataclass

from rhosocial.email_tracker.core.message.address import EmailAddress
from rhosocial.email_tracker.core.message.body import Attachment, BodyPart
from rhosocial.email_tracker.core.message.envelope import Envelope
from rhosocial.email_tracker.core.message.headers import MailHeaders
from rhosocial.email_tracker.core.message.threading import ThreadingHeaders


@dataclass(frozen=True, slots=True)
class MailMessage:
    """A parsed message: headers, envelope, body tree, attachments, threading."""

    headers: MailHeaders
    envelope: Envelope
    threading: ThreadingHeaders
    body: BodyPart
    attachments: tuple[Attachment, ...] = ()
    defects: tuple[str, ...] = ()
    size: int = 0

    @classmethod
    def empty(cls, defect: str = "", size: int = 0) -> MailMessage:
        """A placeholder message used when parsing fails completely."""
        return cls(
            headers=MailHeaders(),
            envelope=Envelope.empty(),
            threading=ThreadingHeaders.empty(),
            body=BodyPart(),
            attachments=(),
            defects=(defect,) if defect else (),
            size=size,
        )

    @property
    def message_id(self) -> str | None:
        """The Message-ID without angle brackets."""
        return self.threading.message_id

    @property
    def subject(self) -> str:
        """The decoded Subject header."""
        return self.envelope.subject

    @property
    def author(self) -> EmailAddress | None:
        """The primary sender address."""
        return self.envelope.author

    @property
    def text_body(self) -> str | None:
        """The first text/plain body leaf."""
        return self.first_body("text/plain")

    @property
    def html_body(self) -> str | None:
        """The first text/html body leaf."""
        return self.first_body("text/html")

    @property
    def best_body(self) -> str | None:
        """Plain text when available, HTML otherwise."""
        plain = self.text_body
        return plain if plain is not None else self.html_body

    @property
    def has_attachments(self) -> bool:
        """Whether any attachment was projected."""
        return bool(self.attachments)

    def first_body(self, content_type: str) -> str | None:
        """First non-attachment leaf whose content type matches exactly."""
        wanted = content_type.casefold()
        for part in self.body.leaves():
            if part.content_type.casefold() == wanted and not part.is_attachment:
                return part.text
        return None
