# src/rhosocial/email_tracker/adapters/mcp/tools.py

"""The mailbox tool catalog, registered on an MCP server."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import MCPServer

from rhosocial.email_tracker.adapters.mcp.schemas import (
    CreateManagementLinkInput,
    ManagementLinkResult,
    CreateAccountInput,
    CreateAccountResult,
    AddServerInput,
    AddServerResult,
    ListServersInput,
    ListServersResult,
    AppendMessageInput,
    AppendMessageResult,
    CreateDraftInput,
    CreateDraftResult,
    DeleteMessageResult,
    GetMessageBodyInput,
    ListAccountsResult,
    ListMessagesResult,
    MailboxQueryInput,
    MessageBodyView,
    MessageRef,
    MessageSummaryView,
    ReclassifyMessageInput,
    ReclassifyMessageResult,
    SearchMessagesInput,
    SearchMessagesResult,
    SendMessageInput,
    SendMessageResult,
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
            ToolEntry(name="list_accounts", handler=self.list_accounts),
            ToolEntry(name="create_account", handler=self.create_account),
            ToolEntry(name="list_servers", handler=self.list_servers),
            ToolEntry(name="add_server", handler=self.add_server),
            ToolEntry(name="create_management_link", handler=self.create_management_link),
            ToolEntry(name="search_messages", handler=self.search_messages),
            ToolEntry(name="list_messages", handler=self.list_messages),
            ToolEntry(name="get_message_summary", handler=self.get_message_summary),
            ToolEntry(name="get_message_body", handler=self.get_message_body),
            ToolEntry(name="reclassify_message", handler=self.reclassify_message),
            ToolEntry(name="create_draft", handler=self.create_draft),
            ToolEntry(name="append_message", handler=self.append_message),
            ToolEntry(name="delete_message", handler=self.delete_message),
            ToolEntry(name="send_message", handler=self.send_message),
        )

    def register(self, server: MCPServer[Any]) -> None:
        """Attach every entry to *server* under its catalog name."""
        for entry in self.entries():
            server.tool(name=entry.name)(entry.handler)

    def whoami(self) -> WhoAmIResult:
        """Report the caller and the mailbox size."""
        return self.service.whoami()

    def list_accounts(self) -> ListAccountsResult:
        """List visible mail accounts/servers (no secrets)."""
        return self.service.list_accounts()

    def create_account(self, request: CreateAccountInput) -> CreateAccountResult:
        return self.service.create_account(request)

    def list_servers(self, request: ListServersInput) -> ListServersResult:
        return self.service.list_servers(request)

    def add_server(self, request: AddServerInput) -> AddServerResult:
        return self.service.add_server(request)

    def create_management_link(self, request: CreateManagementLinkInput) -> ManagementLinkResult:
        """Create owner-bound 48h browser link for mail account/server configuration."""
        return self.service.create_management_link(request)

    def search_messages(self, query: SearchMessagesInput) -> SearchMessagesResult:
        """Search messages and return summaries with time-limited view references."""
        return self.service.search_messages(query)

    def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """List message summaries matching a typed query."""
        return self.service.list_messages(query)

    def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Get the header-only summary of one message."""
        return self.service.get_message_summary(message)

    def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Get the structured body and attachment metadata of one message."""
        return self.service.get_message_body(request)

    def reclassify_message(self, request: ReclassifyMessageInput) -> ReclassifyMessageResult:
        """Move or change flags/labels for a message."""
        return self.service.reclassify_message(request)

    def create_draft(self, request: CreateDraftInput) -> CreateDraftResult:
        """Create an outbox draft (no external send)."""
        return self.service.create_draft(request)

    def append_message(self, request: AppendMessageInput) -> AppendMessageResult:
        """Append a raw message to the mailbox."""
        return self.service.append_message(request)

    def delete_message(self, message: MessageRef) -> DeleteMessageResult:
        """Delete one message by UID."""
        return self.service.delete_message(message)

    def send_message(self, request: SendMessageInput) -> SendMessageResult:
        """Send an existing draft (explicit confirm + idempotency key)."""
        return self.service.send_message(request)


class AsyncMailboxToolCatalog:
    """Asynchronous tool set over :class:`AsyncMailboxService`."""

    def __init__(self, service: AsyncMailboxService) -> None:
        self.service = service

    def entries(self) -> tuple[ToolEntry, ...]:
        """Every tool in registration order, named exactly as the scope map."""
        return (
            ToolEntry(name="whoami", handler=self.whoami),
            ToolEntry(name="list_accounts", handler=self.list_accounts),
            ToolEntry(name="create_account", handler=self.create_account),
            ToolEntry(name="list_servers", handler=self.list_servers),
            ToolEntry(name="add_server", handler=self.add_server),
            ToolEntry(name="create_management_link", handler=self.create_management_link),
            ToolEntry(name="search_messages", handler=self.search_messages),
            ToolEntry(name="list_messages", handler=self.list_messages),
            ToolEntry(name="get_message_summary", handler=self.get_message_summary),
            ToolEntry(name="get_message_body", handler=self.get_message_body),
            ToolEntry(name="reclassify_message", handler=self.reclassify_message),
            ToolEntry(name="create_draft", handler=self.create_draft),
            ToolEntry(name="append_message", handler=self.append_message),
            ToolEntry(name="delete_message", handler=self.delete_message),
            ToolEntry(name="send_message", handler=self.send_message),
        )

    def register(self, server: MCPServer[Any]) -> None:
        """Attach every entry to *server* under its catalog name."""
        for entry in self.entries():
            server.tool(name=entry.name)(entry.handler)

    async def whoami(self) -> WhoAmIResult:
        """Report the caller and the mailbox size."""
        return await self.service.whoami()

    async def list_accounts(self) -> ListAccountsResult:
        """List visible mail accounts/servers (no secrets)."""
        return await self.service.list_accounts()

    async def create_account(self, request: CreateAccountInput) -> CreateAccountResult:
        return await self.service.create_account(request)

    async def list_servers(self, request: ListServersInput) -> ListServersResult:
        return await self.service.list_servers(request)

    async def add_server(self, request: AddServerInput) -> AddServerResult:
        return await self.service.add_server(request)

    async def create_management_link(self, request: CreateManagementLinkInput) -> ManagementLinkResult:
        """Create owner-bound 48h browser link for mail account/server configuration."""
        return await self.service.create_management_link(request)

    async def search_messages(self, query: SearchMessagesInput) -> SearchMessagesResult:
        """Search messages and return summaries with time-limited view references."""
        return await self.service.search_messages(query)

    async def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """List message summaries matching a typed query."""
        return await self.service.list_messages(query)

    async def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Get the header-only summary of one message."""
        return await self.service.get_message_summary(message)

    async def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Get the structured body and attachment metadata of one message."""
        return await self.service.get_message_body(request)

    async def reclassify_message(self, request: ReclassifyMessageInput) -> ReclassifyMessageResult:
        """Move or change flags/labels for a message."""
        return await self.service.reclassify_message(request)

    async def create_draft(self, request: CreateDraftInput) -> CreateDraftResult:
        """Create an outbox draft (no external send)."""
        return await self.service.create_draft(request)

    async def append_message(self, request: AppendMessageInput) -> AppendMessageResult:
        """Append a raw message to the mailbox."""
        return await self.service.append_message(request)

    async def delete_message(self, message: MessageRef) -> DeleteMessageResult:
        """Delete one message by UID."""
        return await self.service.delete_message(message)

    async def send_message(self, request: SendMessageInput) -> SendMessageResult:
        """Send an existing draft (explicit confirm + idempotency key)."""
        return await self.service.send_message(request)
