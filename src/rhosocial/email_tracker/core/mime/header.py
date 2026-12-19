# src/rhosocial/email_tracker/core/mime/header.py

"""Header text repair and RFC 2047 encoded-word decoding."""

from __future__ import annotations

import re
from email.header import decode_header
from email.message import Message

from rhosocial.email_tracker.core.message.headers import MailHeaders
from rhosocial.email_tracker.core.mime.charset import CharsetDecoder


class HeaderDecoder:
    """Turn raw header text into readable unicode, never raising.

    Handles three real-world inputs: RFC 2047 encoded words, RFC 6532 raw
    UTF-8 headers (surrogate-escaped by the stdlib parser) and folded lines.
    """

    FOLD_PATTERN = re.compile(r"\r?\n[ \t]+")
    SURROGATE_RANGE = range(0xDC80, 0xDD00)

    @classmethod
    def decode(cls, value: str | None) -> str:
        """Repair, unfold and decode one header value."""
        if not value:
            return ""
        repaired = cls.repair_raw_bytes(value)
        unfolded = cls.unfold(repaired)
        return cls.decode_encoded_words(unfolded)

    @classmethod
    def repair_raw_bytes(cls, value: str) -> str:
        """Recover raw 8-bit header bytes (RFC 6532) from surrogate escapes."""
        if not any(ord(char) in cls.SURROGATE_RANGE for char in value):
            return value
        raw = value.encode("ascii", "surrogateescape")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("latin-1")

    @classmethod
    def unfold(cls, value: str) -> str:
        """Collapse folded header lines into single spaces."""
        return cls.FOLD_PATTERN.sub(" ", value).replace("\r", " ").replace("\n", " ")

    @classmethod
    def decode_encoded_words(cls, value: str) -> str:
        """Decode RFC 2047 encoded words, keeping undecodable text literal."""
        try:
            chunks = decode_header(value)
        except Exception:
            return value
        parts = []
        for chunk, charset in chunks:
            if isinstance(chunk, bytes):
                parts.append(CharsetDecoder.decode(chunk, charset))
            else:
                parts.append(chunk)
        return "".join(parts)


class HeaderReader:
    """Read every header of a stdlib email message into MailHeaders."""

    def __init__(self, decoder: type[HeaderDecoder] = HeaderDecoder) -> None:
        self.decoder = decoder

    def read(self, message: Message) -> MailHeaders:
        """Collect headers in wire order with duplicates preserved."""
        try:
            items = message.items()
        except Exception:
            return MailHeaders()
        pairs = []
        for name, value in items:
            pairs.append((str(name), self.decoder.decode(str(value))))
        return MailHeaders.from_pairs(pairs)
