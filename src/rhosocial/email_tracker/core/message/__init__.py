# src/rhosocial/email_tracker/core/message/__init__.py

"""Typed mail message model."""

from rhosocial.email_tracker.core.message.address import EmailAddress
from rhosocial.email_tracker.core.message.body import Attachment, AttachmentCollector, BodyPart
from rhosocial.email_tracker.core.message.envelope import Envelope
from rhosocial.email_tracker.core.message.headers import MailHeaders
from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.message.threading import MessageIdParser, ThreadingHeaders

__all__ = [
    "Attachment",
    "AttachmentCollector",
    "BodyPart",
    "EmailAddress",
    "Envelope",
    "MailHeaders",
    "MailMessage",
    "MessageIdParser",
    "ThreadingHeaders",
]
