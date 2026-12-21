# src/rhosocial/email_tracker/adapters/mcp/service.py

"""The tool layer: typed mailbox requests in, typed results out.

``MailboxService`` / ``AsyncMailboxService`` are the pair the MCP tool catalog
calls.  They own no protocol detail -- no JSON-RPC, no HTTP -- only the
projection from the mailbox store onto the tool models, which is what lets the
same methods back a CLI or a REST adapter later without a rewrite.

Identity is resolved here, from :class:`~rhosocial.email_tracker.adapters.mcp.
identity.ActorReader`, and never from a request field.  A tool that took a
``user_id`` would be a tool whose caller chooses who they are.
"""

from __future__ import annotations

from collections.abc import Sequence

from rhosocial.email_tracker.adapters.mcp.errors import MessageNotFoundError
from rhosocial.email_tracker.adapters.mcp.identity import (
    ActorReader,
    BearerActorReader,
)
from rhosocial.email_tracker.adapters.mcp.schemas import (
    ActorView,
    AppendMessageInput,
    AppendMessageResult,
    AttachmentView,
    DeleteMessageResult,
    GetMessageBodyInput,
    ListMessagesResult,
    MailboxQueryInput,
    MessageBodyView,
    MessageRef,
    MessageSummaryView,
    WhoAmIResult,
)
from rhosocial.email_tracker.core.mailbox.store import (
    AsyncMailboxStore,
    MailboxQuery,
    MailboxStore,
    MessageSummary,
)
from rhosocial.email_tracker.core.message.message import MailMessage


class MailboxProjector:
    """Projects core mailbox values onto the tool result models."""

    @classmethod
    def page(
        cls,
        query: MailboxQueryInput,
        total: int,
        page: Sequence[MessageSummary],
    ) -> ListMessagesResult:
        """Assemble a page result from the match count and the windowed slice."""
        return ListMessagesResult(
            items=tuple(MessageSummaryView.from_summary(item) for item in page),
            total=total,
            offset=query.offset,
            limit=query.limit,
            has_more=query.offset + len(page) < total,
        )

    @classmethod
    def body(cls, uid: str, message: MailMessage, max_chars: int) -> MessageBodyView:
        """Project one parsed message, truncating each text leaf to budget."""
        text, text_truncated = MessageBodyView.clip(message.text_body, max_chars)
        html, html_truncated = MessageBodyView.clip(message.html_body, max_chars)
        return MessageBodyView(
            uid=uid,
            subject=message.subject,
            message_id=message.message_id,
            text=text,
            html=html,
            text_truncated=text_truncated,
            html_truncated=html_truncated,
            attachments=tuple(AttachmentView.from_attachment(item) for item in message.attachments),
            defects=message.defects,
        )


class MailboxService:
    """Synchronous tool layer over one :class:`MailboxStore`."""

    def __init__(self, store: MailboxStore, reader: ActorReader | None = None) -> None:
        self.store = store
        self.reader = reader if reader is not None else BearerActorReader()

    def whoami(self) -> WhoAmIResult:
        """The caller the bearer token resolved to, and the mailbox size."""
        return WhoAmIResult(
            actor=ActorView.from_actor(self.reader.actor()),
            mailbox_size=self.store.count(),
        )

    def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """Filter, count and window the mailbox in one typed query."""
        total = self.store.count_matches(query.matches_only())
        page = self.store.list(query.to_mailbox_query())
        return MailboxProjector.page(query, total, page)

    def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Header-only view of one message."""
        return MessageSummaryView.from_summary(self.resolve_summary(message.uid))

    def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Structured body and attachment metadata of one message."""
        message = self.store.get(request.uid)
        if message is None:
            raise MessageNotFoundError(request.uid)
        return MailboxProjector.body(request.uid, message, request.max_chars)

    def append_message(self, request: AppendMessageInput) -> AppendMessageResult:
        """Store a raw message and report the assigned UID."""
        raw = request.raw_bytes()
        uid = self.store.append(raw, flags=request.flags)
        return AppendMessageResult(
            uid=uid,
            size=len(raw),
            actor=ActorView.from_actor(self.reader.actor()),
        )

    def delete_message(self, message: MessageRef) -> DeleteMessageResult:
        """Remove one message; ``deleted`` is false when the UID was already gone."""
        actor = ActorView.from_actor(self.reader.actor())
        return DeleteMessageResult(
            uid=message.uid,
            deleted=self.store.delete(message.uid),
            actor=actor,
        )

    def resolve_summary(self, uid: str) -> MessageSummary:
        """The stored summary for *uid*, or :class:`MessageNotFoundError`.

        The store contract has no single-summary read yet; listing parses
        headers only, so this walks the bounded pages until the UID is found.
        """
        offset = 0
        while True:
            page = self.store.list(MailboxQuery(offset=offset))
            for summary in page:
                if summary.uid == uid:
                    return summary
            if len(page) < MailboxQuery.MAX_PAGE_SIZE:
                raise MessageNotFoundError(uid)
            offset += len(page)


class AsyncMailboxService:
    """Asynchronous twin of :class:`MailboxService`, for the MCP request path."""

    def __init__(self, store: AsyncMailboxStore, reader: ActorReader | None = None) -> None:
        self.store = store
        self.reader = reader if reader is not None else BearerActorReader()

    async def whoami(self) -> WhoAmIResult:
        """The caller the bearer token resolved to, and the mailbox size."""
        return WhoAmIResult(
            actor=ActorView.from_actor(self.reader.actor()),
            mailbox_size=await self.store.count(),
        )

    async def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """Filter, count and window the mailbox in one typed query."""
        total = await self.store.count_matches(query.matches_only())
        page = await self.store.list(query.to_mailbox_query())
        return MailboxProjector.page(query, total, page)

    async def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Header-only view of one message."""
        return MessageSummaryView.from_summary(await self.resolve_summary(message.uid))

    async def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Structured body and attachment metadata of one message."""
        message = await self.store.get(request.uid)
        if message is None:
            raise MessageNotFoundError(request.uid)
        return MailboxProjector.body(request.uid, message, request.max_chars)

    async def append_message(self, request: AppendMessageInput) -> AppendMessageResult:
        """Store a raw message and report the assigned UID."""
        raw = request.raw_bytes()
        uid = await self.store.append(raw, flags=request.flags)
        return AppendMessageResult(
            uid=uid,
            size=len(raw),
            actor=ActorView.from_actor(self.reader.actor()),
        )

    async def delete_message(self, message: MessageRef) -> DeleteMessageResult:
        """Remove one message; ``deleted`` is false when the UID was already gone."""
        actor = ActorView.from_actor(self.reader.actor())
        return DeleteMessageResult(
            uid=message.uid,
            deleted=await self.store.delete(message.uid),
            actor=actor,
        )

    async def resolve_summary(self, uid: str) -> MessageSummary:
        """The stored summary for *uid*, or :class:`MessageNotFoundError`."""
        offset = 0
        while True:
            page = await self.store.list(MailboxQuery(offset=offset))
            for summary in page:
                if summary.uid == uid:
                    return summary
            if len(page) < MailboxQuery.MAX_PAGE_SIZE:
                raise MessageNotFoundError(uid)
            offset += len(page)
