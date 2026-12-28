# src/rhosocial/email_tracker/adapters/mcp/service.py

"""The tool layer: typed mailbox requests in, typed results out.

``MailboxService`` / ``AsyncMailboxService`` are the pair the MCP tool catalog
calls.  They own no protocol detail -- no JSON-RPC, no HTTP -- only the
projection from the mailbox store onto the tool models.

Identity is resolved here, from :class:`~rhosocial.email_tracker.adapters.mcp.
identity.ActorReader`, and never from a request field.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID, uuid4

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
    CreateDraftInput,
    CreateDraftResult,
    DelegationRefView,
    DeleteMessageResult,
    DraftView,
    GetMessageBodyInput,
    ListAccountsResult,
    ListMessagesResult,
    CreateAccountInput,
    CreateAccountResult,
    AddServerInput,
    AddServerResult,
    ListServersInput,
    ListServersResult,
    MailServerView,
    MailAccountView,
    MailboxQueryInput,
    MessageBodyView,
    MessageRef,
    MessageSummaryView,
    ReclassifyMessageInput,
    CreateManagementLinkInput,
    ManagementLinkResult,
    ReclassifyMessageResult,
    SearchHitView,
    SearchMessagesInput,
    SearchMessagesResult,
    SendMessageInput,
    SendMessageResult,
    WhoAmIResult,
)
from rhosocial.email_tracker.core.mailbox.store import (
    AsyncMailboxStore,
    MailboxStore,
    MessageSummary,
)
from rhosocial.email_tracker.core.delegation.store import (
    AsyncDelegationStore,
    AsyncInMemoryDelegationStore,
    DelegationStore,
    InMemoryDelegationStore,
)
from rhosocial.email_tracker.core.message.delegation import ViewDelegation
from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.outbox.store import (
    AsyncInMemoryOutboxStore,
    AsyncOutboxStore,
    DraftRecord,
    InMemoryOutboxStore,
    new_draft,
)

from rhosocial.email_tracker.core.account.store import AsyncAccountStore, AccountStore
from rhosocial.email_tracker.core.account.models import OwnerKey, ProtocolRole
from rhosocial.email_tracker.core.outbox.builder import DraftMessageBuilder



def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# DraftRecord/new_draft/InMemoryOutboxStore/InMemoryDelegationStore come from core stores.


class MailboxProjector:
    """Projects core mailbox values onto the tool result models."""

    @classmethod
    def page(
        cls,
        query: MailboxQueryInput,
        matched: Sequence[MessageSummary],
        page: Sequence[MessageSummary],
    ) -> ListMessagesResult:
        """Assemble a page result from all matches and the windowed slice."""
        return ListMessagesResult(
            items=tuple(MessageSummaryView.from_summary(item) for item in page),
            total=len(matched),
            offset=query.offset,
            limit=query.limit,
            has_more=query.offset + len(page) < len(matched),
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

    @classmethod
    def delegation_ref(cls, delegation: ViewDelegation, *, base_url: str) -> DelegationRefView:
        """Project a delegation to a tool-facing reference."""
        base = base_url.rstrip("/")
        return DelegationRefView(
            resource_type=delegation.resource_type,
            resource_id=delegation.resource_id,
            action=delegation.action,
            expires_at=delegation.expires_at,
            view_url=f"{base}/mail/messages/{delegation.resource_id}?ticket={delegation.ticket}",
            ticket=delegation.ticket,
        )


class MailboxService:
    """Synchronous tool layer over one :class:`MailboxStore`."""

    def __init__(
        self,
        store: MailboxStore,
        reader: ActorReader | None = None,
        *,
        outbox: OutboxStore | None = None,
        delegations: DelegationStore | None = None,
        base_url: str = "",
        account_store: AccountStore | None = None,
        smtp_connector: Any = None,
    ) -> None:
        self.store = store
        self.reader = reader if reader is not None else BearerActorReader()
        self.outbox = outbox if outbox is not None else InMemoryOutboxStore()
        self.delegations = delegations if delegations is not None else InMemoryDelegationStore()
        self.base_url = base_url
        self.account_store = account_store
        self.smtp_connector = smtp_connector

    def _owner_key(self) -> str:
        actor = self.reader.actor()
        # Stable owner key: subject is the verified identity within this deployment.
        return actor.subject

    def whoami(self) -> WhoAmIResult:
        """The caller the bearer token resolved to, and the mailbox size."""
        return WhoAmIResult(
            actor=ActorView.from_actor(self.reader.actor()),
            mailbox_size=self.store.count(),
        )

    def list_accounts(self) -> ListAccountsResult:
        """List visible accounts (minimal single-store view for now)."""
        return ListAccountsResult(
            items=(
                MailAccountView(
                    account_id="default",
                    address="local@mailbox",
                    provider_id="generic",
                    display_name="Default mailbox",
                    roles=("imap", "smtp"),
                    status="active",
                ),
            )
        )

    def create_management_link(self, _request: CreateManagementLinkInput) -> ManagementLinkResult:
        actor = ActorView.from_actor(self.reader.actor())
        delegation = self.delegations.save(
            ViewDelegation.create(owner_key=self._owner_key(), resource_type="management", resource_id="mail-admin", action="manage")
        )
        base = self.base_url.rstrip('/') if self.base_url else ''
        url = f"{base}/admin/mail?ticket={delegation.ticket}" if base else f"/admin/mail?ticket={delegation.ticket}"
        ref = DelegationRefView(ticket=delegation.ticket, view_url=url, expires_at=delegation.expires_at, action='manage', resource_type='management', resource_id='mail-admin')
        return ManagementLinkResult(view_ref=ref, actor=actor)

    def search_messages(self, query: SearchMessagesInput) -> SearchMessagesResult:
        """Search local cache and return summaries with delegation refs (no body)."""
        matched = self.store.list(query.matches_only())
        page = self.store.list(query.to_mailbox_query())
        owner = self._owner_key()
        items: list[SearchHitView] = []
        for item in page:
            delegation = self.delegations.save(
                ViewDelegation.create(
                    owner_key=owner, resource_type="message", resource_id=item.uid, action="view"
                )
            )
            items.append(
                SearchHitView(
                    **MessageSummaryView.from_summary(item).model_dump(),
                    source="local",
                    view_ref=MailboxProjector.delegation_ref(delegation, base_url=self.base_url),
                )
            )
        return SearchMessagesResult(
            items=tuple(items),
            total=len(matched),
            offset=query.offset,
            limit=query.limit,
            has_more=query.offset + len(page) < len(matched),
            source=query.source,
        )

    def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """Filter, count and window the mailbox in one typed query."""
        matched = self.store.list(query.matches_only())
        page = self.store.list(query.to_mailbox_query())
        return MailboxProjector.page(query, matched, page)

    def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Header-only view of one message."""
        return MessageSummaryView.from_summary(self.resolve_summary(message.uid))

    def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Structured body and attachment metadata of one message."""
        message = self.store.get(request.uid)
        if message is None:
            raise MessageNotFoundError(request.uid)
        body = MailboxProjector.body(request.uid, message, request.max_chars)
        delegation = self.delegations.save(
            ViewDelegation.create(owner_key=self._owner_key(), resource_type="message", resource_id=request.uid, action="view")
        )
        return body.model_copy(update={"view_ref": MailboxProjector.delegation_ref(delegation, base_url=self.base_url)})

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

    def reclassify_message(self, request: ReclassifyMessageInput) -> ReclassifyMessageResult:
        """Reclassify a message (minimal in-memory: flag updates / move as tag)."""
        self.resolve_summary(request.uid)
        actor = ActorView.from_actor(self.reader.actor())
        # Minimal local behavior: only flag actions are applied to in-memory store.
        applied = False
        detail = "not_supported"
        if request.action.kind in {"set_flags", "add_flags", "remove_flags"}:
            # In-memory store has no flag mutation API; report accepted-noop for now.
            applied = False
            detail = "flag_mutation_not_supported_by_store"
        elif request.action.kind == "move":
            applied = False
            detail = "move_not_supported_by_store"
        return ReclassifyMessageResult(uid=request.uid, applied=applied, actor=actor, detail=detail)

    def create_draft(self, request: CreateDraftInput) -> CreateDraftResult:
        """Create an outbox draft."""
        owner = self._owner_key()
        draft = self.outbox.create(
            new_draft(
                owner_key=owner,
                to=tuple(request.to),
                subject=request.subject,
                text=request.text,
                html=request.html,
                cc=tuple(request.cc),
                bcc=tuple(request.bcc),
                account_id=request.account_id,
            )
        )
        return CreateDraftResult(
            draft=DraftView(
                draft_id=draft.draft_id,
                status=draft.status,
                subject=draft.subject,
                to=draft.to,
                created_at=draft.created_at,
            ),
            actor=ActorView.from_actor(self.reader.actor()),
        )

    def send_message(self, request: SendMessageInput) -> SendMessageResult:
        """Send a draft (explicit confirm required). No SMTP connector wired yet."""
        actor = ActorView.from_actor(self.reader.actor())
        owner = self._owner_key()
        draft = self.outbox.get(owner, request.draft_id)
        if draft is None:
            return SendMessageResult(draft_id=request.draft_id, status="not_found", actor=actor)
        if not request.confirm:
            return SendMessageResult(
                draft_id=request.draft_id,
                status="confirmation_required",
                actor=actor,
                detail="Set confirm=true to perform the real send.",
            )
        sent, replay = self.outbox.mark_sent(owner, request.draft_id, request.idempotency_key)
        if sent is None:
            return SendMessageResult(draft_id=request.draft_id, status="not_found", actor=actor)
        return SendMessageResult(
            draft_id=sent.draft_id,
            status="queued_no_connector" if not replay else "sent",
            idempotent_replay=replay,
            actor=actor,
            detail="Outbox recorded; SMTP connector not configured in this build." if not replay else "Idempotent replay.",
        )

    def resolve_summary(self, uid: str) -> MessageSummary:
        """The stored summary for *uid*, or :class:`MessageNotFoundError`."""
        for summary in self.store.list():
            if summary.uid == uid:
                return summary
        raise MessageNotFoundError(uid)


class AsyncMailboxService:
    """Asynchronous twin of :class:`MailboxService`, for the MCP request path."""

    def __init__(
        self,
        store: AsyncMailboxStore,
        reader: ActorReader | None = None,
        *,
        outbox: AsyncOutboxStore | None = None,
        delegations: AsyncDelegationStore | None = None,
        base_url: str = "",
        account_store: AsyncAccountStore | None = None,
        smtp_connector: Any = None,
        owner_issuer: str = "",
    ) -> None:
        self.store = store
        self.reader = reader if reader is not None else BearerActorReader()
        self.outbox = outbox if outbox is not None else AsyncInMemoryOutboxStore()
        self.delegations = delegations if delegations is not None else AsyncInMemoryDelegationStore()
        self.base_url = base_url
        self.account_store = account_store
        self.smtp_connector = smtp_connector
        self.owner_issuer = owner_issuer.rstrip("/")

    def _owner(self) -> OwnerKey:
        actor = self.reader.actor()
        if self.owner_issuer:
            return OwnerKey.agentplane(self.owner_issuer, actor.subject)
        return OwnerKey.local(actor.subject)

    def _owner_key(self) -> str:
        # Canonical owner key shared by MCP and browser session.
        return str(self._owner())

    async def whoami(self) -> WhoAmIResult:
        """The caller the bearer token resolved to, and the mailbox size."""
        return WhoAmIResult(
            actor=ActorView.from_actor(self.reader.actor()),
            mailbox_size=await self.store.count(),
        )

    async def list_accounts(self) -> ListAccountsResult:
        actor = ActorView.from_actor(self.reader.actor())
        if self.account_store is None:
            return ListAccountsResult(actor=actor, items=())
        accounts = await self.account_store.list_accounts(self._owner())
        items = tuple(MailAccountView(id=a.id, address=a.address, provider_id=a.provider_id, display_name=a.display_name, status=a.status) for a in accounts)
        return ListAccountsResult(actor=actor, items=items)

    async def create_account(self, request: CreateAccountInput) -> CreateAccountResult:
        actor = ActorView.from_actor(self.reader.actor())
        if self.account_store is None:
            raise ValueError("account store not configured")
        account = MailAccount(id=uuid4(), owner=self._owner(), address=request.address, provider_id=request.provider_id, display_name=request.display_name)
        saved = await self.account_store.upsert_account(account)
        return CreateAccountResult(account=MailAccountView(id=saved.id, address=saved.address, provider_id=saved.provider_id, display_name=saved.display_name, status=saved.status), actor=actor)

    async def list_servers(self, request: ListServersInput) -> ListServersResult:
        actor = ActorView.from_actor(self.reader.actor())
        if self.account_store is None:
            return ListServersResult(actor=actor, items=())
        servers = await self.account_store.list_servers(self._owner(), request.account_id)
        items = tuple(MailServerView(id=s.id, account_id=s.account_id, role=s.role.value, name=s.display_name, host=s.host, port=s.port, username=s.username, tls_mode=s.tls_mode, auth_mode=s.auth_mode.value, enabled=s.enabled, status=s.status.value) for s in servers)
        return ListServersResult(actor=actor, items=items)

    async def add_server(self, request: AddServerInput) -> AddServerResult:
        actor = ActorView.from_actor(self.reader.actor())
        if self.account_store is None:
            raise ValueError("account store not configured")
        server = MailServer(id=uuid4(), account_id=request.account_id, owner=self._owner(), role=ProtocolRole(request.role), display_name=request.name, host=request.host, port=request.port, username=request.username, credential_ref=request.credential_ref, tls_mode=request.tls_mode, auth_mode=AuthMode(request.auth_mode))
        saved = await self.account_store.upsert_server(server)
        return AddServerResult(server=MailServerView(id=saved.id, account_id=saved.account_id, role=saved.role.value, name=saved.display_name, host=saved.host, port=saved.port, username=saved.username, tls_mode=saved.tls_mode, auth_mode=saved.auth_mode.value, enabled=saved.enabled, status=saved.status.value), actor=actor)

    async def create_management_link(self, _request: CreateManagementLinkInput) -> ManagementLinkResult:
        actor = ActorView.from_actor(self.reader.actor())
        delegation = await self.delegations.save(
            ViewDelegation.create(owner_key=self._owner_key(), resource_type="management", resource_id="mail-admin", action="manage")
        )
        base = self.base_url.rstrip('/') if self.base_url else ''
        url = f"{base}/admin/mail?ticket={delegation.ticket}" if base else f"/admin/mail?ticket={delegation.ticket}"
        ref = DelegationRefView(ticket=delegation.ticket, view_url=url, expires_at=delegation.expires_at, action='manage', resource_type='management', resource_id='mail-admin')
        return ManagementLinkResult(view_ref=ref, actor=actor)

    async def search_messages(self, query: SearchMessagesInput) -> SearchMessagesResult:
        """Search local cache and return summaries with delegation refs (no body)."""
        matched = await self.store.list(query.matches_only())
        page = await self.store.list(query.to_mailbox_query())
        owner = self._owner_key()
        items: list[SearchHitView] = []
        for item in page:
            delegation = await self.delegations.save(
                ViewDelegation.create(
                    owner_key=owner, resource_type="message", resource_id=item.uid, action="view"
                )
            )
            items.append(
                SearchHitView(
                    **MessageSummaryView.from_summary(item).model_dump(),
                    source="local",
                    view_ref=MailboxProjector.delegation_ref(delegation, base_url=self.base_url),
                )
            )
        return SearchMessagesResult(
            items=tuple(items),
            total=len(matched),
            offset=query.offset,
            limit=query.limit,
            has_more=query.offset + len(page) < len(matched),
            source=query.source,
        )

    async def list_messages(self, query: MailboxQueryInput) -> ListMessagesResult:
        """Filter, count and window the mailbox in one typed query."""
        matched = await self.store.list(query.matches_only())
        page = await self.store.list(query.to_mailbox_query())
        return MailboxProjector.page(query, matched, page)

    async def get_message_summary(self, message: MessageRef) -> MessageSummaryView:
        """Header-only view of one message."""
        return MessageSummaryView.from_summary(await self.resolve_summary(message.uid))

    async def get_message_body(self, request: GetMessageBodyInput) -> MessageBodyView:
        """Structured body and attachment metadata of one message."""
        message = await self.store.get(request.uid)
        if message is None:
            raise MessageNotFoundError(request.uid)
        body = MailboxProjector.body(request.uid, message, request.max_chars)
        delegation = await self.delegations.save(
            ViewDelegation.create(owner_key=self._owner_key(), resource_type="message", resource_id=request.uid, action="view")
        )
        return body.model_copy(update={"view_ref": MailboxProjector.delegation_ref(delegation, base_url=self.base_url)})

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

    async def reclassify_message(self, request: ReclassifyMessageInput) -> ReclassifyMessageResult:
        """Reclassify a message (minimal in-memory)."""
        await self.resolve_summary(request.uid)
        actor = ActorView.from_actor(self.reader.actor())
        applied = False
        detail = "not_supported"
        if request.action.kind in {"set_flags", "add_flags", "remove_flags"}:
            detail = "flag_mutation_not_supported_by_store"
        elif request.action.kind == "move":
            detail = "move_not_supported_by_store"
        return ReclassifyMessageResult(uid=request.uid, applied=applied, actor=actor, detail=detail)

    async def create_draft(self, request: CreateDraftInput) -> CreateDraftResult:
        """Create an outbox draft."""
        owner = self._owner_key()
        draft = await self.outbox.create(
            new_draft(
                owner_key=owner,
                to=tuple(request.to),
                subject=request.subject,
                text=request.text,
                html=request.html,
                cc=tuple(request.cc),
                bcc=tuple(request.bcc),
                account_id=request.account_id,
            )
        )
        return CreateDraftResult(
            draft=DraftView(
                draft_id=draft.draft_id,
                status=draft.status,
                subject=draft.subject,
                to=draft.to,
                created_at=draft.created_at,
            ),
            actor=ActorView.from_actor(self.reader.actor()),
        )

    async def send_message(self, request: SendMessageInput) -> SendMessageResult:
        """Send a draft (explicit confirm required). Uses SMTP connector when configured."""
        actor = ActorView.from_actor(self.reader.actor())
        owner = self._owner_key()
        draft = await self.outbox.get(owner, request.draft_id)
        if draft is None:
            return SendMessageResult(draft_id=request.draft_id, status="not_found", actor=actor)
        if not request.confirm:
            return SendMessageResult(
                draft_id=request.draft_id,
                status="confirmation_required",
                actor=actor,
                detail="Set confirm=true to perform the real send.",
            )
        # Idempotency: if already sent for this key, replay.
        existing, replay = await self.outbox.mark_sent(owner, request.draft_id, request.idempotency_key)
        if existing is None:
            return SendMessageResult(draft_id=request.draft_id, status="not_found", actor=actor)
        if replay:
            return SendMessageResult(draft_id=existing.draft_id, status="sent", idempotent_replay=True, actor=actor, detail="Idempotent replay.")
        # Attempt real SMTP send when connector+account are configured.
        if self.smtp_connector is not None and self.account_store is not None and draft.account_id:
            try:
                owner_key = OwnerKey.local(owner) if not owner.startswith('agentplane:') else OwnerKey.agentplane(owner.split(':',1)[1].split('|',1)[0], owner.split('|',1)[1]) if '|' in owner else OwnerKey.local(owner)
                accounts = await self.account_store.list_accounts(owner_key)
                acct = next((a for a in accounts if a.id == draft.account_id), None)
                if acct is None:
                    # fallback: try by raw owner key as local id
                    accounts = await self.account_store.list_accounts(OwnerKey.local(owner))
                    acct = next((a for a in accounts if a.id == draft.account_id), None)
                if acct is not None:
                    servers = await self.account_store.list_servers(acct.owner, acct.id)
                    smtp_server = next((s for s in servers if s.role == ProtocolRole.SMTP and s.enabled), None)
                    if smtp_server is not None:
                        raw = DraftMessageBuilder.build(draft, from_address=acct.address)
                        await self.smtp_connector.send_raw(smtp_server, raw, envelope_from=acct.address, rcpt_to=list(draft.to) + list(draft.cc) + list(draft.bcc))
                        return SendMessageResult(draft_id=existing.draft_id, status="sent", idempotent_replay=False, actor=actor, detail="Sent via SMTP.")
            except Exception as e:  # noqa: BLE001
                return SendMessageResult(draft_id=existing.draft_id, status="send_failed", idempotent_replay=False, actor=actor, detail=str(e))
        return SendMessageResult(
            draft_id=existing.draft_id,
            status="queued_no_connector",
            idempotent_replay=False,
            actor=actor,
            detail="Outbox recorded; SMTP connector/account not configured in this build.",
        )

    async def resolve_summary(self, uid: str) -> MessageSummary:
        """The stored summary for *uid*, or :class:`MessageNotFoundError`."""
        for summary in await self.store.list():
            if summary.uid == uid:
                return summary
        raise MessageNotFoundError(uid)

