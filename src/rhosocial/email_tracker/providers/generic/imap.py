# src/rhosocial/email_tracker/providers/generic/imap.py

"""Generic IMAP connector (stdlib-backed)."""

from __future__ import annotations

import asyncio
import imaplib
from typing import Any

from rhosocial.email_tracker.core.account.models import CapabilitySnapshot, MailServer
from rhosocial.email_tracker.core.credentials import CredentialResolver
from rhosocial.email_tracker.core.mailbox.store import MailboxQuery, MessageSummary
from rhosocial.email_tracker.core.message.message import MailMessage
from rhosocial.email_tracker.core.mime.parser import MimeMessageParser
from rhosocial.email_tracker.core.protocol.contracts import ImapProtocol, RemoteSearchResult


class GenericImapConnector(ImapProtocol):
    def __init__(self, resolver: CredentialResolver | None = None) -> None:
        self.resolver = resolver or CredentialResolver()
        self.parser = MimeMessageParser()

    def _connect(self, server: MailServer, secret: str) -> imaplib.IMAP4:
        if server.tls_mode == "ssl":
            client: imaplib.IMAP4 = imaplib.IMAP4_SSL(server.host, server.port)
        else:
            client = imaplib.IMAP4(server.host, server.port)
            if server.tls_mode == "starttls":
                client.starttls()
        client.login(server.username, secret)
        return client

    async def probe(self, server: MailServer) -> CapabilitySnapshot:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> CapabilitySnapshot:
            try:
                client = self._connect(server, secret)
                typ, caps = client.capability()
                raw = b" ".join(caps).decode(errors="ignore") if caps else ""
                supported = tuple(c for c in raw.upper().split() if c)
                client.logout()
                caps_out = ("imap",) + supported
                return CapabilitySnapshot(server_id=server.id, role=server.role, declared=("imap",), supported=caps_out)
            except Exception as e:  # noqa: BLE001
                return CapabilitySnapshot(server_id=server.id, role=server.role, declared=("imap",), supported=(), error=str(e))

        return await asyncio.to_thread(_run)

    async def list_messages(self, server: MailServer, query: MailboxQuery | None = None) -> tuple[MessageSummary, ...]:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> tuple[MessageSummary, ...]:
            client = self._connect(server, secret)
            client.select("INBOX")
            typ, data = client.uid("search", None, "ALL")
            uids = (data[0] or b"").split() if data else []
            items: list[MessageSummary] = []
            for uid in uids[-(query.limit or 50):]:
                typ, msg_data = client.uid("fetch", uid, "(RFC822.HEADER FLAGS)")
                if not msg_data or msg_data[0] is None:
                    continue
                raw = msg_data[0][1] if isinstance(msg_data[0], tuple) else b""
                items.append(MessageSummary.from_raw(uid.decode(), raw, flags=()))
            client.logout()
            q = query or MailboxQuery()
            return q.apply(tuple(items))

        return await asyncio.to_thread(_run)

    async def fetch_message(self, server: MailServer, uid: str) -> MailMessage | None:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> MailMessage | None:
            client = self._connect(server, secret)
            client.select("INBOX")
            typ, msg_data = client.uid("fetch", uid.encode(), "(RFC822)")
            client.logout()
            if not msg_data or msg_data[0] is None:
                return None
            raw = msg_data[0][1] if isinstance(msg_data[0], tuple) else b""
            return self.parser.parse(raw)

        return await asyncio.to_thread(_run)

    async def search_messages(self, server: MailServer, query: MailboxQuery) -> tuple[RemoteSearchResult, ...]:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> tuple[RemoteSearchResult, ...]:
            client = self._connect(server, secret)
            client.select("INBOX")
            criteria = "ALL"
            if query.subject:
                criteria = f'(SUBJECT "{query.subject}")'
            if query.sender:
                criteria = f'(FROM "{query.sender}")'
            typ, data = client.uid("search", None, criteria)
            client.logout()
            uids = (data[0] or b"").split() if data else []
            return tuple(RemoteSearchResult(uid=u.decode(), mailbox="INBOX") for u in uids)

        return await asyncio.to_thread(_run)

    async def move_message(self, server: MailServer, uid: str, mailbox: str) -> bool:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> bool:
            client = self._connect(server, secret)
            client.select("INBOX")
            typ, _ = client.uid("COPY", uid.encode(), mailbox)
            if typ == "OK":
                client.uid("STORE", uid.encode(), "+FLAGS", "(\\Deleted)")
                client.expunge()
            client.logout()
            return typ == "OK"

        return await asyncio.to_thread(_run)

    async def set_flags(self, server: MailServer, uid: str, flags: list[str] | tuple[str, ...], *, mode: str = "replace") -> bool:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> bool:
            client = self._connect(server, secret)
            client.select("INBOX")
            flag_str = "(" + " ".join(flags) + ")"
            op = "+FLAGS" if mode == "add" else "-FLAGS" if mode == "remove" else "FLAGS"
            typ, _ = client.uid("STORE", uid.encode(), op, flag_str)
            client.logout()
            return typ == "OK"

        return await asyncio.to_thread(_run)
