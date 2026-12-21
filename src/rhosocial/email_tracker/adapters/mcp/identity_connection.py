# src/rhosocial/email_tracker/adapters/mcp/identity_connection.py

"""The dedicated connection to the local identity database.

Local mode does not own a user table.  It reads the identity of the bundled
rhosocial-user application through that library's public helpers, which means
the models those helpers query must be pointed at the deployment's identity
database first.  Binding is deliberately narrow: **exactly four** models --
``AsyncUser``, ``AsyncUserInfo``, ``AsyncUserSession`` and
``AsyncUserAccessToken`` -- are moved onto this connection.  Any other model
keeps whatever backend the process configured for it, so the mailbox's own
storage (when it lands) and the identity database cannot quietly become the
same thing.

``rhosocial.user`` is imported inside methods, never at module import time:
the package is optional at runtime, and a static-token deployment must not
fail to start because a user directory it never uses is not installed.

Binding happens once, lazily, on the first credential check.  It is not undone
afterwards: activerecord stores the backend on the model class, so unbinding
would race every concurrent check in the same process.  The narrow model set
is what confines the effect, not a per-request restore.
"""

from __future__ import annotations

import asyncio
import importlib
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class IdentityModels:
    """The four rhosocial-user models a local credential check needs."""

    user: Any
    info: Any
    session: Any
    access_token: Any


class IdentityConnection:
    """Holds one connection config and binds the four identity models to it."""

    def __init__(self, connection: Any) -> None:
        self.connection = connection
        self._models: IdentityModels | None = None
        self._lock = asyncio.Lock()

    @classmethod
    def from_settings(cls, settings: Any) -> IdentityConnection:
        """Build the holder from one deployment's settings."""
        return cls(cls.connection_config(settings))

    @classmethod
    def connection_config(cls, settings: Any) -> Any:
        """Resolve the settings into an activerecord ``ConnectionConfig``.

        Precedence is identity-specific selector, then the application's own
        connection, then the explicit ``EMAIL_TRACKER_IDENTITY_DB_*`` fields.
        The middle step is the "default to the app DB" contract: once the
        storage layer declares an application connection, identity follows it
        without a second configuration.
        """
        selector = settings.identity_connection or settings.app_connection
        if selector:
            from rhosocial.activerecord.backend.named_connection import (
                NamedConnectionResolver,
            )

            return NamedConnectionResolver(selector).load().resolve({})
        if settings.identity_db_sqlite_path:
            from rhosocial.activerecord.backend.impl.sqlite.config import (
                SQLiteConnectionConfig,
            )

            return SQLiteConnectionConfig(database=settings.identity_db_sqlite_path)
        module = importlib.import_module(settings.identity_db_backend)
        config_class = cls.config_class(module)
        password = settings.identity_db_password
        return config_class(
            host=settings.identity_db_host,
            port=settings.identity_db_port,
            database=settings.identity_db_name,
            username=settings.identity_db_user,
            password=password.get_secret_value() if password is not None else None,
        )

    @classmethod
    def config_class(cls, module: Any) -> Any:
        """The concrete ``ConnectionConfig`` a backend configuration module defines."""
        from rhosocial.activerecord.backend.config import ConnectionConfig

        candidates = [
            value
            for value in vars(module).values()
            if isinstance(value, type)
            and issubclass(value, ConnectionConfig)
            and value is not ConnectionConfig
            and value.__module__ == module.__name__
            and value.__name__.endswith("ConnectionConfig")
        ]
        if not candidates:
            raise ValueError(f"{module.__name__} defines no ConnectionConfig subclass")
        return candidates[0]

    async def bind(self) -> IdentityModels:
        """Bind the four models once and return them.

        Concurrent first checks share one binding through the lock; later
        checks see the already-bound models and do no work.
        """
        async with self._lock:
            if self._models is None:
                self._models = await self.create_binding()
        return self._models

    async def create_binding(self) -> IdentityModels:
        """Configure ``AsyncUser`` and attach the other three models to it."""
        from rhosocial.user.app.local.auth import (
            AsyncUserAccessToken,
            AsyncUserSession,
        )
        from rhosocial.user.app.local.bootstrap import async_backend_for
        from rhosocial.user.app.local.profile import AsyncUserInfo
        from rhosocial.user.identity.models import AsyncUser

        backend_class = async_backend_for(self.connection)
        await AsyncUser.configure(self.connection, backend_class)
        backend = AsyncUser.backend()
        for model in (AsyncUserInfo, AsyncUserSession, AsyncUserAccessToken):
            model.__backend__ = backend
        return IdentityModels(
            user=AsyncUser,
            info=AsyncUserInfo,
            session=AsyncUserSession,
            access_token=AsyncUserAccessToken,
        )
