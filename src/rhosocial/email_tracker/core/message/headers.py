# src/rhosocial/email_tracker/core/message/headers.py

"""Ordered, duplicate-preserving header collection."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MailHeaders:
    """Immutable header entries in wire order, duplicates preserved.

    Header names are matched case-insensitively; values are stored exactly as
    the parser decoded them.
    """

    entries: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_pairs(cls, pairs: Iterable[tuple[str, str]]) -> MailHeaders:
        """Build a header collection from name/value pairs."""
        return cls(tuple((str(name), str(value)) for name, value in pairs))

    def get(self, name: str, default: str | None = None) -> str | None:
        """First value for *name* (case-insensitive), or *default*."""
        wanted = name.casefold()
        for entry_name, entry_value in self.entries:
            if entry_name.casefold() == wanted:
                return entry_value
        return default

    def get_all(self, name: str) -> tuple[str, ...]:
        """Every value for *name*, in wire order."""
        wanted = name.casefold()
        return tuple(value for entry_name, value in self.entries if entry_name.casefold() == wanted)

    def names(self) -> tuple[str, ...]:
        """Header names in wire order, duplicates included."""
        return tuple(name for name, _ in self.entries)

    def as_mapping(self) -> dict[str, tuple[str, ...]]:
        """Group values by header name, keeping the first-seen spelling."""
        mapping: dict[str, tuple[str, ...]] = {}
        for name, value in self.entries:
            mapping[name] = mapping.get(name, ()) + (value,)
        return mapping

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self.entries)

    def __contains__(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        return self.get(name) is not None
