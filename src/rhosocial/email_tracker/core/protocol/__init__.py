# src/rhosocial/email_tracker/core/protocol/__init__.py

"""Protocol-family contracts."""

from rhosocial.email_tracker.core.protocol.contracts import (
    ImapProtocol,
    MailProtocol,
    PopProtocol,
    RemoteSearchResult,
    SmtpProtocol,
)

__all__ = ["ImapProtocol", "MailProtocol", "PopProtocol", "RemoteSearchResult", "SmtpProtocol"]
