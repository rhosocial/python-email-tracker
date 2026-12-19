# src/rhosocial/email_tracker/core/mime/charset.py

"""Tolerant charset decoding for MIME text."""

from __future__ import annotations

import codecs


class CharsetDecoder:
    """Decode bytes with a declared charset and predictable fallbacks.

    The declared charset is trusted first: a strict decode is attempted with
    it, then with the fallbacks, and only if every candidate fails does a
    replacement decode run. Malformed input therefore never raises.
    """

    ALIASES = {
        "gb2312": "gb18030",
        "gbk": "gb18030",
        "x-gbk": "gb18030",
        "gb_2312-80": "gb18030",
        "ks_c_5601-1987": "cp949",
        "unknown-8bit": "utf-8",
        "x-unknown": "utf-8",
    }
    FALLBACKS = ("utf-8", "windows-1252", "latin-1")

    @classmethod
    def normalize(cls, charset: str | None) -> str | None:
        """Lower-case a charset label, strip quotes and apply known aliases."""
        if not charset:
            return None
        cleaned = charset.strip().strip('"').strip("'").lower()
        if not cleaned:
            return None
        return cls.ALIASES.get(cleaned, cleaned)

    @classmethod
    def decode(cls, data: bytes, charset: str | None = None) -> str:
        """Decode *data*, falling back deterministically and never raising."""
        if data.startswith(codecs.BOM_UTF8):
            data = data.removeprefix(codecs.BOM_UTF8)
        declared = cls.normalize(charset)
        candidates = [declared] if declared else []
        candidates.extend(cls.FALLBACKS)
        for candidate in candidates:
            try:
                codec = codecs.lookup(candidate)
            except LookupError:
                continue
            try:
                return data.decode(codec.name)
            except UnicodeDecodeError:
                continue
        final = declared or "utf-8"
        try:
            codec = codecs.lookup(final)
        except LookupError:
            codec = codecs.lookup("latin-1")
        return data.decode(codec.name, errors="replace")
