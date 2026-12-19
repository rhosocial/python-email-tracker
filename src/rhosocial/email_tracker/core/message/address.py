# src/rhosocial/email_tracker/core/message/address.py

"""Typed e-mail addresses parsed from RFC 5322 address headers."""

from __future__ import annotations

from dataclasses import dataclass
from email.utils import getaddresses


@dataclass(frozen=True, slots=True)
class EmailAddress:
    """One mailbox: an optional display name plus the bare addr-spec."""

    address: str
    display_name: str = ""

    def __str__(self) -> str:
        if self.display_name:
            return f"{self.display_name} <{self.address}>"
        return self.address

    @property
    def normalized(self) -> str:
        """Lower-cased addr-spec, suitable as a lookup key."""
        return self.address.strip().lower()

    @property
    def domain(self) -> str:
        """The domain part of the addr-spec, or an empty string."""
        _, separator, domain = self.normalized.partition("@")
        return domain if separator else ""

    @classmethod
    def parse(cls, value: str) -> EmailAddress:
        """Parse the first address in *value*, keeping raw text on failure."""
        parsed = cls.parse_list(value)
        if parsed:
            return parsed[0]
        return cls(address=value.strip())

    @classmethod
    def parse_list(cls, value: str | None) -> tuple[EmailAddress, ...]:
        """Parse every address in a header value; malformed input is dropped."""
        if not value:
            return ()
        try:
            pairs = getaddresses([value])
        except Exception:
            return ()
        addresses = []
        for display_name, address in pairs:
            cleaned = address.strip()
            if cleaned:
                addresses.append(cls(address=cleaned, display_name=display_name.strip()))
        return tuple(addresses)
