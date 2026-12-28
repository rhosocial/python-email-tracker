# src/rhosocial/email_tracker/core/account/models.py

"""Typed models for mail accounts and server connections.

These are core/domain models (not transport schemas). They carry no secrets;
credentials are referenced by ``credential_ref`` only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID


class ProtocolRole(str, Enum):
    """A mail protocol role a server endpoint can provide."""

    IMAP = "imap"
    POP3 = "pop3"
    SMTP = "smtp"


class AuthMode(str, Enum):
    """How the connector authenticates to the remote server."""

    PASSWORD = "password"
    APP_PASSWORD = "app_password"
    OAUTH2 = "oauth2"


class ServerStatus(str, Enum):
    """Lifecycle state of a registered server."""

    ACTIVE = "active"
    DISABLED = "disabled"
    DETACHED = "detached"


def utc_now() -> datetime:
    """Current UTC time."""
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class OwnerKey:
    """Stable owner identity. Never accepted from tool input."""

    kind: str  # "local" | "agentplane"
    value: str

    def __post_init__(self) -> None:
        if not self.kind or not self.value:
            raise ValueError("owner_key kind and value are required")

    @classmethod
    def local(cls, user_id: str) -> "OwnerKey":
        """Owner key for local standalone identity."""
        return cls(kind="local", value=str(user_id))

    @classmethod
    def agentplane(cls, issuer: str, subject: str) -> "OwnerKey":
        """Owner key for agentplane/Keycloak identity."""
        issuer_norm = issuer.rstrip("/")
        if not issuer_norm or not subject:
            raise ValueError("issuer and subject are required")
        return cls(kind="agentplane", value=f"{issuer_norm}|{subject}")

    def __str__(self) -> str:
        return f"{self.kind}:{self.value}"


@dataclass(frozen=True, slots=True)
class MailAccount:
    """A logical mailbox account owned by one principal."""

    id: UUID
    owner: OwnerKey
    address: str
    provider_id: str
    display_name: str = ""
    status: str = "active"
    created_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class MailServer:
    """One connection endpoint for an account."""

    id: UUID
    account_id: UUID
    owner: OwnerKey
    role: ProtocolRole
    host: str
    port: int
    username: str
    credential_ref: str
    tls_mode: str = "starttls"
    auth_mode: AuthMode = AuthMode.APP_PASSWORD
    enabled: bool = True
    status: ServerStatus = ServerStatus.ACTIVE
    display_name: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class CapabilitySnapshot:
    """Observed server capabilities (provider baseline 鈭?server probe)."""

    server_id: UUID
    role: ProtocolRole
    declared: tuple[str, ...] = ()
    supported: tuple[str, ...] = ()
    unsupported: tuple[str, ...] = ()
    probed_at: datetime | None = None
    error: str | None = None

    def supports(self, capability: str) -> bool:
        """Whether a named capability is available."""
        return capability in self.supported
