# src/rhosocial/email_tracker/providers/generic/smtp.py

"""Generic SMTP connector (stdlib-backed)."""

from __future__ import annotations

import asyncio
import smtplib
from typing import Any, Sequence

from rhosocial.email_tracker.core.account.models import CapabilitySnapshot, MailServer
from rhosocial.email_tracker.core.credentials import CredentialResolver
from rhosocial.email_tracker.core.protocol.contracts import SmtpProtocol


class GenericSmtpConnector(SmtpProtocol):
    def __init__(self, resolver: CredentialResolver | None = None) -> None:
        self.resolver = resolver or CredentialResolver()

    def _connect(self, server: MailServer, secret: str) -> smtplib.SMTP:
        if server.tls_mode == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(server.host, server.port, timeout=30)
        else:
            client = smtplib.SMTP(server.host, server.port, timeout=30)
            client.ehlo()
            if server.tls_mode == "starttls":
                client.starttls()
                client.ehlo()
        client.login(server.username, secret)
        return client

    async def probe(self, server: MailServer) -> CapabilitySnapshot:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> CapabilitySnapshot:
            try:
                client = self._connect(server, secret)
                supported = tuple(str(s) for s in (client.esmtp_features or {}).keys())
                client.quit()
                caps = ("smtp", "send") + supported
                return CapabilitySnapshot(server_id=server.id, role=server.role, declared=("smtp", "send"), supported=caps)
            except Exception as exc:
                return CapabilitySnapshot(server_id=server.id, role=server.role, declared=("smtp", "send"), supported=(), error=f"{type(exc).__name__}: {exc}")

        return await asyncio.to_thread(_run)

    async def send_raw(self, server: MailServer, raw: bytes, *, envelope_from: str, rcpt_to: Sequence[str]) -> dict[str, Any]:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> dict[str, Any]:
            client = self._connect(server, secret)
            try:
                result = client.sendmail(envelope_from, list(rcpt_to), raw)
                return {"accepted": list(rcpt_to), "rejected": dict(result) if result else {}}
            finally:
                try:
                    client.quit()
                except Exception:
                    pass

        return await asyncio.to_thread(_run)

    async def send(self, server: MailServer, message: Any, *, envelope_from: str | None = None, recipients: Sequence[str] = ()) -> str | None:
        secret = (await self.resolver.resolve(server.credential_ref)).secret
        raw = message.as_bytes() if hasattr(message, "as_bytes") else bytes(message)
        mail_from = envelope_from or (message.get("From") if hasattr(message, "get") else None) or server.username
        rcpts = list(recipients)
        if not rcpts and hasattr(message, "get"):
            rcpts = [message.get("To", "")]

        def _run() -> str | None:
            client = self._connect(server, secret)
            try:
                result = client.sendmail(mail_from, rcpts, raw)
                return str(result) if result else None
            finally:
                try:
                    client.quit()
                except Exception:
                    pass

        return await asyncio.to_thread(_run)

    async def send_raw(self, server: MailServer, raw: bytes, *, envelope_from: str, rcpt_to: Sequence[str]) -> dict[str, Any]:
        secret = (await self.resolver.resolve(server.credential_ref)).secret

        def _run() -> dict[str, Any]:
            client = self._connect(server, secret)
            try:
                result = client.sendmail(envelope_from, list(rcpt_to), raw)
                return {"accepted": list(rcpt_to), "rejected": dict(result) if result else {}}
            finally:
                try:
                    client.quit()
                except Exception:
                    pass

        return await asyncio.to_thread(_run)
