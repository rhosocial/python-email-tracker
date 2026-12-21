# src/rhosocial/email_tracker/adapters/mcp/schemas.py

"""Typed inputs and outputs of the mailbox MCP tools.

Every tool takes exactly one of the request models below and returns one of
the result models, so the MCP SDK publishes their JSON Schema as the tool's
``inputSchema`` / ``outputSchema`` and validates the arguments against it
before a handler runs.  Field validation lives here and only here: the
service methods receive already-valid values and do not re-check them.

``extra="forbid"`` is not a style preference.  It is what makes an identity
argument impossible: a caller that sends ``user_id`` gets a validation error
instead of a silently ignored field, and no request model declares one.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rhosocial.email_tracker.adapters.mcp.identity import Actor
from rhosocial.email_tracker.core.mailbox.store import MailboxQuery, MessageSummary
from rhosocial.email_tracker.core.message.address import EmailAddress
from rhosocial.email_tracker.core.message.body import Attachment


class ToolModel(BaseModel):
    """Base for every tool input and output: closed to unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class AddressView(ToolModel):
    """One e-mail address as it appears in a message header."""

    address: str
    display_name: str = ""

    @classmethod
    def from_address(cls, address: EmailAddress | None) -> AddressView | None:
        """Project a core address, preserving ``None``."""
        if address is None:
            return None
        return cls(address=address.address, display_name=address.display_name)


class ActorView(ToolModel):
    """The caller a bearer token resolved to, never an argument."""

    subject: str
    client_id: str
    scopes: tuple[str, ...] = ()
    kind: str = "user"

    @classmethod
    def from_actor(cls, actor: Actor) -> ActorView:
        """Project the internal actor value."""
        return cls(
            subject=actor.subject,
            client_id=actor.client_id,
            scopes=actor.scopes,
            kind=actor.kind,
        )


class MessageSummaryView(ToolModel):
    """Header-only projection of one stored message."""

    uid: str
    message_id: str | None = None
    subject: str = ""
    sender: AddressView | None = None
    date: datetime | None = None
    size: int = 0
    flags: tuple[str, ...] = ()
    internal_date: datetime | None = None

    @classmethod
    def from_summary(cls, summary: MessageSummary) -> MessageSummaryView:
        """Project the store's summary value."""
        return cls(
            uid=summary.uid,
            message_id=summary.message_id,
            subject=summary.subject,
            sender=AddressView.from_address(summary.sender),
            date=summary.date,
            size=summary.size,
            flags=tuple(sorted(summary.flags)),
            internal_date=summary.internal_date,
        )


class MailboxQueryInput(ToolModel):
    """The typed query accepted by ``list_messages``.

    Every filter is optional and ANDed.  ``offset`` and ``limit`` window the
    filtered result; ``limit`` is bounded so one call can never return an
    unbounded number of headers.
    """

    sender: str | None = Field(default=None, description="Substring of the sender address.")
    subject: str | None = Field(default=None, description="Substring of the subject.")
    since: datetime | None = Field(default=None, description="Only messages dated at or after.")
    until: datetime | None = Field(default=None, description="Only messages dated at or before.")
    flags: tuple[str, ...] = Field(default=(), description="Flags the message must carry.")
    offset: int = Field(default=0, ge=0, description="Number of matches to skip.")
    limit: int = Field(
        default=25,
        ge=1,
        le=MailboxQuery.MAX_PAGE_SIZE,
        description="Maximum summaries to return (1-100).",
    )

    @model_validator(mode="after")
    def check_window(self) -> MailboxQueryInput:
        """Reject an inverted date window instead of silently returning nothing."""
        if self.since is not None and self.until is not None:
            if MailboxQuery.as_utc(self.since) > MailboxQuery.as_utc(self.until):
                raise ValueError("since must not be after until")
        return self

    def to_mailbox_query(self) -> MailboxQuery:
        """The windowed query the store executes."""
        return MailboxQuery(
            sender=self.sender,
            subject=self.subject,
            since=self.since,
            until=self.until,
            flags=frozenset(self.flags),
            offset=self.offset,
            limit=self.limit,
        )

    def matches_only(self) -> MailboxQuery:
        """The same filters, for counting every match rather than one page."""
        return MailboxQuery(
            sender=self.sender,
            subject=self.subject,
            since=self.since,
            until=self.until,
            flags=frozenset(self.flags),
        )


class ListMessagesResult(ToolModel):
    """One page of summaries plus what it takes to ask for the next one."""

    items: tuple[MessageSummaryView, ...]
    total: int
    offset: int
    limit: int
    has_more: bool


class MessageRef(ToolModel):
    """A reference to one message by its mailbox UID."""

    uid: str = Field(min_length=1, max_length=128, description="The message UID.")


class GetMessageBodyInput(MessageRef):
    """A body request with a bounded amount of text."""

    max_chars: int = Field(
        default=20_000,
        ge=1_000,
        le=200_000,
        description="Per-part character budget; longer text is truncated and flagged.",
    )


class AttachmentView(ToolModel):
    """Metadata of one attachment; the content never crosses the MCP channel."""

    filename: str | None = None
    content_type: str
    size: int
    inline: bool = False
    content_id: str | None = None

    @classmethod
    def from_attachment(cls, attachment: Attachment) -> AttachmentView:
        """Project a core attachment, dropping its bytes."""
        return cls(
            filename=attachment.filename,
            content_type=attachment.content_type,
            size=attachment.size,
            inline=attachment.inline,
            content_id=attachment.content_id,
        )


class MessageBodyView(ToolModel):
    """The structured body of one message.

    ``text`` and ``html`` are decoded leaves, each truncated to the request's
    budget; the matching ``*_truncated`` flag says so.  Attachments are
    metadata only -- fetching their content is the REST privacy channel's job,
    not this one's.
    """

    uid: str
    subject: str = ""
    message_id: str | None = None
    text: str | None = None
    html: str | None = None
    text_truncated: bool = False
    html_truncated: bool = False
    attachments: tuple[AttachmentView, ...] = ()
    defects: tuple[str, ...] = ()

    @classmethod
    def clip(cls, text: str | None, limit: int) -> tuple[str | None, bool]:
        """Cut *text* to *limit* characters, reporting whether anything was lost."""
        if text is None or len(text) <= limit:
            return text, False
        return text[:limit], True


class AppendMessageInput(ToolModel):
    """Raw RFC 5322 text to store, with optional IMAP-style flags."""

    raw: str = Field(
        min_length=1,
        description="The complete message (headers and body) as UTF-8 text.",
    )
    flags: tuple[str, ...] = Field(default=(), description="Flags to store with the message.")

    def raw_bytes(self) -> bytes:
        """The message as the bytes the store keeps.

        ``surrogateescape`` round-trips the lone surrogates the stdlib parser
        produces for undecodable 8-bit input, so a message that arrived as
        latin-1 bytes is stored unchanged rather than replaced with '?'.
        """
        return self.raw.encode("utf-8", "surrogateescape")


class AppendMessageResult(ToolModel):
    """The UID the store assigned to the appended message."""

    uid: str
    size: int
    actor: ActorView


class DeleteMessageResult(ToolModel):
    """Whether the UID existed and was removed."""

    uid: str
    deleted: bool
    actor: ActorView


class WhoAmIResult(ToolModel):
    """The caller and the size of the mailbox they are acting on."""

    actor: ActorView
    mailbox_size: int
