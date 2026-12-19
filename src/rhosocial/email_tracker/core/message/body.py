# src/rhosocial/email_tracker/core/message/body.py

"""Body part tree and attachment projection."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from rhosocial.email_tracker.core.mime.charset import CharsetDecoder


@dataclass(frozen=True, slots=True)
class BodyPart:
    """One MIME entity: a container when *children* is non-empty.

    Leaves carry the transfer-decoded bytes; text leaves expose the
    charset-decoded string through :attr:`text`.
    """

    content_type: str = "text/plain"
    data: bytes = b""
    charset: str | None = None
    transfer_encoding: str | None = None
    disposition: str | None = None
    filename: str | None = None
    content_id: str | None = None
    children: tuple[BodyPart, ...] = ()

    @property
    def maintype(self) -> str:
        """The part before the slash, lower-cased."""
        return self.content_type.split("/", 1)[0].strip().lower()

    @property
    def subtype(self) -> str:
        """The part after the slash, lower-cased."""
        _, separator, subtype = self.content_type.partition("/")
        return subtype.strip().lower() if separator else ""

    @property
    def is_multipart(self) -> bool:
        """True for multipart containers and for any part with children."""
        return self.maintype == "multipart" or bool(self.children)

    @property
    def is_text(self) -> bool:
        """True for text/* leaves and containers."""
        return self.maintype == "text"

    @property
    def text(self) -> str | None:
        """Charset-decoded text for text parts, None otherwise."""
        if not self.is_text:
            return None
        return CharsetDecoder.decode(self.data, self.charset)

    @property
    def is_attachment(self) -> bool:
        """Whether this leaf is an attachment rather than message body.

        A part is an attachment when it has a filename or an explicit
        attachment disposition; any non-text leaf without either is also
        treated as one (inline images, embedded messages, ...).
        """
        if self.is_multipart:
            return False
        if self.filename is not None:
            return True
        if self.disposition == "attachment":
            return True
        return not self.is_text

    @property
    def is_inline(self) -> bool:
        """Whether an attachment is meant to be rendered inline."""
        if self.disposition == "inline":
            return True
        return self.disposition is None and self.content_id is not None

    def walk(self) -> Iterator[BodyPart]:
        """Depth-first traversal including containers."""
        yield self
        for child in self.children:
            yield from child.walk()

    def leaves(self) -> Iterator[BodyPart]:
        """Depth-first traversal of entities without children."""
        for part in self.walk():
            if not part.children:
                yield part


@dataclass(frozen=True, slots=True)
class Attachment:
    """A non-body entity projected out of the body tree."""

    content_type: str
    data: bytes
    filename: str | None = None
    content_id: str | None = None
    inline: bool = False
    part_index: int = 0

    @property
    def size(self) -> int:
        """Decoded attachment size in bytes."""
        return len(self.data)

    @classmethod
    def from_part(cls, part: BodyPart, part_index: int) -> Attachment:
        """Project one attachment-like body leaf."""
        return cls(
            content_type=part.content_type,
            data=part.data,
            filename=part.filename,
            content_id=part.content_id,
            inline=part.is_inline,
            part_index=part_index,
        )


class AttachmentCollector:
    """Project every attachment-like leaf of a body tree."""

    @classmethod
    def collect(cls, root: BodyPart) -> tuple[Attachment, ...]:
        """Return attachments in depth-first leaf order."""
        attachments = []
        for index, part in enumerate(root.leaves()):
            if part.is_attachment:
                attachments.append(Attachment.from_part(part, index))
        return tuple(attachments)
