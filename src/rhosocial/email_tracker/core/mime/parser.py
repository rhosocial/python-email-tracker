# src/rhosocial/email_tracker/core/mime/parser.py

"""RFC 5322 / MIME parsing into the typed message model."""

from __future__ import annotations

import base64
import binascii
import email
import email.policy
import quopri
import re
from email.message import Message
from email.parser import BytesHeaderParser, HeaderParser

from rhosocial.email_tracker.core.message.body import (
    AttachmentCollector,
    BodyPart,
)
from rhosocial.email_tracker.core.message.envelope import Envelope
from rhosocial.email_tracker.core.message.headers import MailHeaders
from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.message.threading import ThreadingHeaders
from rhosocial.email_tracker.core.mime.header import HeaderDecoder, HeaderReader
from rhosocial.email_tracker.core.mime.parameter import MimeParameter


class TransferDecoder:
    """Decode MIME content-transfer-encodings without raising."""

    BASE64_NOISE = re.compile(rb"[^A-Za-z0-9+/]")

    @classmethod
    def decode(cls, payload: bytes, encoding: str | None) -> bytes:
        """Decode *payload* according to a Content-Transfer-Encoding value."""
        name = (encoding or "").strip().lower()
        if name == "base64":
            return cls.decode_base64(payload)
        if name == "quoted-printable":
            return quopri.decodestring(payload)
        return payload

    @classmethod
    def decode_base64(cls, payload: bytes) -> bytes:
        """Lenient base64: drop noise, repair padding, never raise."""
        compact = cls.BASE64_NOISE.sub(b"", payload)
        if len(compact) % 4 == 1:
            compact = compact[:-1]
        if not compact:
            return b""
        padded = compact + b"=" * (-len(compact) % 4)
        try:
            return base64.b64decode(padded)
        except (binascii.Error, ValueError):
            return b""


class PartBuilder:
    """Build a BodyPart tree from a stdlib email message."""

    EMBEDDED_TYPES = frozenset({"message/rfc822", "message/global"})

    def __init__(self, decoder: type[HeaderDecoder] = HeaderDecoder) -> None:
        self.decoder = decoder

    def build(self, part: Message) -> BodyPart:
        """Convert one stdlib message (and its children) into a BodyPart."""
        content_type = self.content_type(part)
        if part.get_content_maintype() == "multipart":
            children = tuple(self.build(child) for child in self.children(part))
            if children:
                return BodyPart(
                    content_type=content_type,
                    charset=self.charset(part),
                    transfer_encoding=self.transfer_encoding(part),
                    disposition=self.disposition(part),
                    filename=self.filename(part),
                    content_id=self.content_id(part),
                    children=children,
                )
        if content_type in self.EMBEDDED_TYPES:
            data = self.embedded_bytes(part)
        else:
            data = self.payload(part)
        return BodyPart(
            content_type=content_type,
            data=data,
            charset=self.charset(part),
            transfer_encoding=self.transfer_encoding(part),
            disposition=self.disposition(part),
            filename=self.filename(part),
            content_id=self.content_id(part),
        )

    def children(self, part: Message) -> tuple[Message, ...]:
        """Child entities of a multipart message, empty when malformed."""
        iterator = getattr(part, "iter_parts", None)
        if iterator is None:
            return ()
        try:
            return tuple(child for child in iterator() if isinstance(child, Message))
        except Exception:
            return ()

    def content_type(self, part: Message) -> str:
        """Normalized media type, defaulting to text/plain."""
        try:
            return part.get_content_type().strip().lower()
        except Exception:
            return "text/plain"

    def charset(self, part: Message) -> str | None:
        """Declared charset parameter, if any."""
        try:
            charset = part.get_content_charset()
        except Exception:
            return None
        return str(charset) if charset else None

    def transfer_encoding(self, part: Message) -> str | None:
        """Lower-cased Content-Transfer-Encoding value."""
        value = self.header_value(part, "Content-Transfer-Encoding")
        return value.strip().lower() if value else None

    def disposition(self, part: Message) -> str | None:
        """Lower-cased Content-Disposition value."""
        try:
            value = part.get_content_disposition()
        except Exception:
            return None
        return value.lower() if value else None

    def content_id(self, part: Message) -> str | None:
        """Content-ID without angle brackets."""
        value = self.header_value(part, "Content-ID")
        if not value:
            return None
        cleaned = value.strip().strip("<>").strip()
        return cleaned or None

    def header_value(self, part: Message, name: str) -> str | None:
        """One decoded header value, None when absent or unreadable."""
        try:
            value = part.get(name)
        except Exception:
            return None
        if value is None:
            return None
        return self.decoder.decode(str(value))

    def filename(self, part: Message) -> str | None:
        """Decoded, path-safe filename from Content-Disposition or Content-Type."""
        try:
            filename = part.get_filename()
        except Exception:
            filename = None
        if filename is not None:
            return self.safe_filename(self.decoder.decode(str(filename)))
        try:
            raw = part.get_param("name", header="content-type")
        except Exception:
            raw = None
        if isinstance(raw, tuple):
            raw = raw[2] if len(raw) == 3 else None
        return self.safe_filename(MimeParameter.decode(raw))

    def safe_filename(self, name: str | None) -> str | None:
        """Strip directories and control characters from an untrusted name."""
        if not name:
            return None
        cleaned = name.replace("\x00", "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        if cleaned in ("", ".", ".."):
            return None
        return cleaned

    def payload(self, part: Message) -> bytes:
        """Transfer-decoded bytes for a leaf, never raising."""
        try:
            decoded = part.get_payload(decode=True)
        except Exception:
            decoded = None
        if isinstance(decoded, bytes):
            return decoded
        return TransferDecoder.decode(self.raw_payload(part), self.transfer_encoding(part))

    def raw_payload(self, part: Message) -> bytes:
        """Undecoded payload as bytes, round-tripping 8-bit content."""
        try:
            payload = part.get_payload(decode=False)
        except Exception:
            return b""
        if isinstance(payload, str):
            return self.encode_text(payload)
        if isinstance(payload, bytes):
            return payload
        return b""

    def encode_text(self, text: str) -> bytes:
        """Encode parser output back to bytes, preserving surrogate escapes."""
        chunks = []
        for char in text:
            code = ord(char)
            if 0xDC80 <= code <= 0xDCFF:
                chunks.append(bytes((code - 0xDC00,)))
            else:
                chunks.append(char.encode("utf-8", "replace"))
        return b"".join(chunks)

    def embedded_bytes(self, part: Message) -> bytes:
        """Raw bytes of a message/rfc822 (or message/global) attachment."""
        try:
            payload = part.get_payload(decode=False)
        except Exception:
            return b""
        if isinstance(payload, list) and payload:
            child = payload[0]
            if isinstance(child, Message):
                try:
                    return child.as_bytes(policy=email.policy.default)
                except Exception:
                    return self.encode_text(str(child))
        return self.raw_payload(part)


class MimeMessageParser:
    """Parse raw RFC 5322 / MIME input into MailMessage values.

    Parsing is total: malformed input yields a message with ``defects``
    populated instead of an exception. Uses the stdlib email package for the
    grammar and for multipart/parameter assembly (RFC 2045-2049, 2231, 6532),
    layering typed decoding on top.
    """

    def __init__(self, policy: email.policy.EmailPolicy | None = None) -> None:
        self.policy = policy if policy is not None else email.policy.default
        self.header_reader = HeaderReader()
        self.part_builder = PartBuilder()

    def parse_bytes(self, raw: bytes) -> MailMessage:
        """Parse raw message bytes; always returns a MailMessage."""
        try:
            message = email.message_from_bytes(raw, policy=self.policy)
        except Exception as error:
            return MailMessage.empty(defect=f"header parse failed: {error}", size=len(raw))
        return self.from_message(message, size=len(raw))

    def parse_string(self, text: str) -> MailMessage:
        """Parse a message already decoded to text; always returns a value."""
        try:
            message = email.message_from_string(text, policy=self.policy)
        except Exception as error:
            return MailMessage.empty(defect=f"header parse failed: {error}", size=len(text))
        try:
            size = len(text.encode("utf-8", "surrogateescape"))
        except UnicodeEncodeError:
            size = len(text)
        return self.from_message(message, size=size)

    def parse_headers(self, raw: bytes) -> MailHeaders:
        """Parse only the header block of *raw*, ignoring any body."""
        try:
            message = BytesHeaderParser(policy=self.policy).parsebytes(raw)
        except Exception:
            return MailHeaders()
        return self.header_reader.read(message)

    def parse_headers_string(self, text: str) -> MailHeaders:
        """Parse only the header block of *text*, ignoring any body."""
        try:
            message = HeaderParser(policy=self.policy).parsestr(text)
        except Exception:
            return MailHeaders()
        return self.header_reader.read(message)

    def from_message(self, message: Message, size: int = 0) -> MailMessage:
        """Convert an already parsed stdlib message into MailMessage."""
        try:
            headers = self.header_reader.read(message)
            body = self.part_builder.build(message)
            return MailMessage(
                headers=headers,
                envelope=Envelope.from_headers(headers),
                threading=ThreadingHeaders.from_headers(headers),
                body=body,
                attachments=AttachmentCollector.collect(body),
                defects=self.collect_defects(message),
                size=size,
            )
        except Exception as error:
            return MailMessage.empty(defect=f"message assembly failed: {error}", size=size)

    @classmethod
    def collect_defects(cls, message: Message) -> tuple[str, ...]:
        """Every structural and header defect the stdlib parser recorded."""
        found = []
        try:
            parts = tuple(message.walk())
        except Exception:
            parts = (message,)
        for part in parts:
            for defect in getattr(part, "defects", ()):
                found.append(f"{type(defect).__name__}: {defect}")
        for name in message.keys():
            try:
                header = message[name]
            except Exception:
                continue
            for defect in getattr(header, "defects", ()):
                found.append(f"{type(defect).__name__}: {defect}")
        return tuple(dict.fromkeys(found))
