# src/rhosocial/email_tracker/core/mailbox/__init__.py

"""Mailbox store contract and in-memory implementations."""

from rhosocial.email_tracker.core.mailbox.memory import (
    AsyncInMemoryMailboxStore,
    InMemoryMailboxStore,
    StoredMessage,
)
from rhosocial.email_tracker.core.mailbox.store import (
    AsyncMailboxStore,
    MailboxQuery,
    MailboxStore,
    MessageFlags,
    MessageSummary,
)

__all__ = [
    "AsyncInMemoryMailboxStore",
    "AsyncMailboxStore",
    "InMemoryMailboxStore",
    "MailboxQuery",
    "MailboxStore",
    "MessageFlags",
    "MessageSummary",
    "StoredMessage",
]
