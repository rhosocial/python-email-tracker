# src/rhosocial/email_tracker/core/credentials.py

"""Credential reference resolution.

Secrets are never exposed via MCP. A credential_ref is resolved at runtime.
For browser-managed connections the secret is stored in DB and referenced as
`db:<id>` (the DB is the deployment-owned secret store); env/literal refs are
also supported for tests and controlled deployments.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ResolvedCredential:
    secret: str


class CredentialResolver:
    """Resolve credential_ref to a secret.

    Supported forms:
    - env:NAME
    - literal:VALUE (for local tests only)
    - db:<id> (resolved via configured async db_lookup)

    `environment` is the deployment's own environment mapping, handed in by
    the edge that read it (settings). This module owns no read of the process
    environment: a reference names a variable, not this process's copy of it.
    """

    def __init__(self, db_lookup: Any = None, environment: Mapping[str, str] | None = None) -> None:
        self.db_lookup = db_lookup
        self.environment = dict(environment or {})

    async def resolve(self, credential_ref: str) -> ResolvedCredential:
        if credential_ref.startswith("env:"):
            name = credential_ref[4:]
            value = self.environment.get(name)
            if value is None:
                raise ValueError(f"missing env credential: {name}")
            return ResolvedCredential(secret=value)
        if credential_ref.startswith("literal:"):
            return ResolvedCredential(secret=credential_ref[8:])
        if credential_ref.startswith("db:"):
            if self.db_lookup is None:
                raise ValueError("db credential resolver not configured")
            secret = await self.db_lookup(credential_ref[3:])
            if secret is None:
                raise ValueError("credential not found")
            return ResolvedCredential(secret=str(secret))
        raise ValueError(f"unsupported credential_ref scheme: {credential_ref}")
