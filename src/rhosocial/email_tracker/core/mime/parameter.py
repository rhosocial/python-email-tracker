# src/rhosocial/email_tracker/core/mime/parameter.py

"""Tolerant MIME parameter decoding (RFC 2231 and legacy encodings)."""

from __future__ import annotations

import re
from urllib.parse import unquote_to_bytes

from rhosocial.email_tracker.core.mime.charset import CharsetDecoder
from rhosocial.email_tracker.core.mime.header import HeaderDecoder


class MimeParameter:
    """Decode one MIME parameter value.

    ``email.policy.default`` already assembles RFC 2231 continuations; this
    class covers the single extended form, legacy encoded words and raw
    percent-encoded values that slip through malformed headers.
    """

    EXTENDED_PATTERN = re.compile(
        r"^(?P<charset>[A-Za-z0-9._-]*)'(?P<language>[A-Za-z0-9._-]*)'(?P<value>.*)$",
        re.DOTALL,
    )

    @classmethod
    def decode(cls, value: str | None) -> str | None:
        """Decode a parameter value, returning None for empty input."""
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        if len(text) >= 2 and text[0] == text[-1] == '"':
            text = text[1:-1]
        if not text:
            return None
        extended = cls.EXTENDED_PATTERN.match(text)
        if extended is not None:
            raw = cls.percent_decode(extended.group("value"))
            return CharsetDecoder.decode(raw, extended.group("charset") or None)
        return HeaderDecoder.decode(text)

    @classmethod
    def percent_decode(cls, value: str) -> bytes:
        """Decode percent escapes to bytes; invalid escapes stay literal."""
        return unquote_to_bytes(value)
