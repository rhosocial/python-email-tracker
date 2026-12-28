# src/rhosocial/email_tracker/core/outbox/builder.py

"""Build RFC 5322 messages from drafts."""

from __future__ import annotations

from email.message import EmailMessage

from rhosocial.email_tracker.core.outbox.store import DraftRecord


class DraftMessageBuilder:
    @staticmethod
    def build(draft: DraftRecord, *, from_address: str) -> bytes:
        msg = EmailMessage()
        msg["From"] = from_address
        msg["To"] = ", ".join(draft.to)
        if draft.cc:
            msg["Cc"] = ", ".join(draft.cc)
        msg["Subject"] = draft.subject
        msg.set_content(draft.text or "")
        if draft.html:
            msg.add_alternative(draft.html, subtype="html")
        return msg.as_bytes()
