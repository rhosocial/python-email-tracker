# src/rhosocial/email_tracker/adapters/mcp/tools.py

"""The mailbox tool catalog, registered on an MCP server.

The catalog is the one place that knows a tool's *name*.  ``entries()`` is
public so a test can assert the names match :data:`~rhosocial.email_tracker.
adapters.mcp.scopes.TOOL_SCOPES`: a tool registered without a scope entry is
refused by the enforcement middleware, and a scope entry without a tool is dead
configuration -- both are cheap to catch here and expensive to catch in
production.

Sync and async catalogs are separate classes with the same method names, which
is the project's pairing rule.  The MCP transport is async-only, so the server
registers :class:`AsyncMailboxToolCatalog`; the synchronous catalog exists for
the CLI and for tests of the same surface.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import MCPServer

from rhosocial.email_tracker.adapters.mcp.schemas import (
    AppendMessageInput,
    AppendMessageResult,
    DeleteMessageResult,
    GetMessageBodyInput,
    ListMessagesResult,
    MailboxQueryInput,
    MessageBodyView,
    MessageRef,
    MessageSummaryView,
    WhoAmIResult,
)
from rhosocial.email_tracker.adapters.mcp.service import AsyncMailboxService, MailboxService


@dataclass(frozen=True, slots=True)
class ToolEntry:
    """One tool: the name the client calls and the handler it reaches."""

    name: str
    handler: Callable[..., Any]


class MailboxToolCatalog:
    """Synchronous tool set over :class:`MailboxService`."""

    def __init__(self, service: MailboxService) -> None:
        self.service = service

    def entries(self) -> tuple[ToolEntry, ...]:
        """Every tool in registration order, named exactly as the scope map."""
        return (
            ToolEntry(name="whoami", handler=self.whoami),
            ToolEntry(name="list_messages", handler=self.list_messages),
            ToolEntry(name="get_message_summary", handler=self.get_message_summary),
            ToolEntry(name="get_message_body", handler=self.get_message_body),
            ToolEntry(name="append_message", handler=self.append_message),
            ToolEntry(name="delete_message", handler=self.delete_message),
        )

    def register(self, server: MCPServer[Any]) -> None:
        """Attach every entry to *server* under its catalog name."""
        for entry in self.entries():
            server.tool(name=entry.name)(entry.handler)

    def whoami(self) -> WhoAmIResult:
        """Report the caller and the mailbox size."""
        return self.service.whoami()

    def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """List message summaries matching a typed query."""
        return self.service.list_messages(query)

    def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Get the header-only summary of one message."""
        return self.service.get_message_summary(message)

    def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Get the structured body and attachment metadata of one message."""
        return self.service.get_message_body(request)

    def append_message(self, request: AppendMessageInput) -> AppendMessageResult:
        """Append a raw message to the mailbox."""
        return self.service.append_message(request)

    def delete_message(self, message: MessageRef) -> DeleteMessageResult:
        """Delete one message by UID."""
        return self.service.delete_message(message)


class AsyncMailboxToolCatalog:
    """Asynchronous tool set over :class:`AsyncMailboxService`.

    Method names are identical to the synchronous catalog; only ``def``
    becomes ``async def``.
    """

    def __init__(self, service: AsyncMailboxService) -> None:
        self.service = service

    def entries(self) -> tuple[ToolEntry, ...]:
        """Every tool in registration order, named exactly as the scope map."""
        return (
            ToolEntry(name="whoami", handler=self.whoami),
            ToolEntry(name="list_messages", handler=self.list_messages),
            ToolEntry(name="get_message_summary", handler=self.get_message_summary),
            ToolEntry(name="get_message_body", handler=self.get_message_body),
            ToolEntry(name="append_message", handler=self.append_message),
            ToolEntry(name="delete_message", handler=self.delete_message),
        )

    def register(self, server: MCPServer[Any]) -> None:
        """Attach every entry to *server* under its catalog name."""
        for entry in self.entries():
            server.tool(name=entry.name)(entry.handler)

    async def whoami(self) -> WhoAmIResult:
        """Report the caller and the mailbox size."""
        return await self.service.whoami()

    async def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """List message summaries matching a typed query."""
        return await self.service.list_messages(query)

    async def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Get the header-only summary of one message."""
        return await self.service.get_message_summary(message)

    async def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Get the structured body and attachment metadata of one message."""
        return await self.service.get_message_body(request)

    async def append_message(self, request: AppendMessageInput) -> AppendMessageResult:
        """Append a raw message to the mailbox."""
        return await self.service.append_message(request)

    async def delete_message(self, message: MessageRef) -> DeleteMessageResult:
        """Delete one message by UID."""
        return await self.service.delete_message(message)
