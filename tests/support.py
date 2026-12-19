# tests/support.py

"""Shared helpers for the offline test suite."""

from __future__ import annotations

from pathlib import Path

from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.mime.parser import MimeMessageParser

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "eml"


class EmlFixture:
    """Load raw .eml fixtures and parse them with the real parser."""

    @classmethod
    def path(cls, name: str) -> Path:
        return FIXTURE_ROOT / name

    @classmethod
    def bytes(cls, name: str) -> bytes:
        return cls.path(name).read_bytes()

    @classmethod
    def text(cls, name: str) -> str:
        return cls.bytes(name).decode("utf-8")

    @classmethod
    def message(cls, name: str, parser: MimeMessageParser | None = None) -> MailMessage:
        active = parser if parser is not None else MimeMessageParser()
        return active.parse_bytes(cls.bytes(name))
