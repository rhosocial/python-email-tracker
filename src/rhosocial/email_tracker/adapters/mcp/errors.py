# src/rhosocial/email_tracker/adapters/mcp/errors.py

"""Errors the tool layer reports to the calling agent."""

from __future__ import annotations


class MailboxToolError(Exception):
    """Base class for a tool call that could not be completed."""


class MessageNotFoundError(MailboxToolError):
    """The requested UID is not in this mailbox."""

    def __init__(self, uid: str) -> None:
        self.uid = uid
        super().__init__(f"message {uid!r} was not found in this mailbox")
