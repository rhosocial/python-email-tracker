# tests/adapters/identity_support.py

"""A real, throwaway identity database for the standalone (``local``) tests.

No PostgreSQL server and no Keycloak: the identity tables are created on an
in-process SQLite file through the *same* named queries a deployment applies
(:class:`~rhosocial.email_tracker.adapters.mcp.local_identity.LocalIdentitySchema`),
and accounts, passwords and tokens are created through the identity library's
own helpers.  The application under test therefore reads rows exactly as it
would in a deployment -- nothing here is an in-process stand-in for a table.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from rhosocial.activerecord.backend.impl.sqlite.backend import AsyncSQLiteBackend
from rhosocial.activerecord.backend.impl.sqlite.config import SQLiteConnectionConfig
from rhosocial.user.models.identity.models import AsyncUser
from rhosocial.user.models.identity.password import set_password_async
from rhosocial.user.models.identity.profile import AsyncProfileRecord
from rhosocial.user.identity.session import DISABLED_STATUS
from rhosocial.user.models.identity.token import AsyncLocalTokenIssuer

from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    IdentitySystem,
    MailDatabaseSettings,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.local_identity import LocalIdentityDatabase

__all__ = ["IdentityEnvironment", "LocalDeployment", "PASSWORD"]

#: The one password these accounts are created with.
PASSWORD = "correct horse battery staple"


class IdentityEnvironment:
    """The identity tables on one SQLite file, plus the operations a test needs."""

    def __init__(self, database: LocalIdentityDatabase, directory: Path) -> None:
        self._database = database
        self._directory = directory

    @classmethod
    async def prepare(cls, directory: Path) -> IdentityEnvironment:
        """Open the pool and provision through the application's own path.

        ``start`` is the same call the ASGI lifespan makes: the tables are not
        created by a test-only copy of the schema, but by the deployment's
        provisioning method.
        """
        database = await LocalIdentityDatabase.open(
            lambda: AsyncSQLiteBackend(
                SQLiteConnectionConfig(database=str(directory / "identity.db"))
            ),
            min_size=1,
            max_size=4,
            schema=None,
        )
        await database.start()
        return cls(database, directory)

    @property
    def database(self) -> LocalIdentityDatabase:
        """The connection the application is assembled with."""
        return self._database

    async def create_account(
        self,
        *,
        username: str = "alice",
        password: str = PASSWORD,
        status: str = "active",
    ) -> int:
        """One account: the ``users`` row, its profile and one active password."""
        async with self._database.connection():
            user = await AsyncProfileRecord.create(
                username,
                f"{username}@example.test",
                status=status,
            )
            await set_password_async(user, password)
            return int(user.id or 0)

    async def load_user(self, user_id: int) -> AsyncUser:
        """The account row, for the helpers that need an object."""
        async with self._database.connection():
            user = await AsyncUser.find_one(user_id)
        assert user is not None
        return user

    async def disable(self, user_id: int) -> None:
        """Flip the profile's status; the account row itself is untouched."""
        async with self._database.connection():
            user = await AsyncUser.find_one(user_id)
            assert user is not None
            await AsyncProfileRecord.update(user, status=DISABLED_STATUS)

    async def rotate_password(self, user_id: int, password: str = "another password") -> None:
        """What a password change does: the account's ``session_epoch`` moves on."""
        async with self._database.connection():
            user = await AsyncUser.find_one(user_id)
            assert user is not None
            await set_password_async(user, password)

    async def issue(
        self,
        user_id: int,
        scopes: tuple[str, ...],
        *,
        expires_at: datetime | None = None,
    ) -> str:
        """Mint one opaque token through the library's issuer."""
        async with self._database.connection():
            issued = await AsyncLocalTokenIssuer.issue(user_id, scopes, expires_at=expires_at)
        return str(issued.token)

    async def issue_expired(self, user_id: int, scopes: tuple[str, ...]) -> str:
        """A token whose end has already passed."""
        return await self.issue(
            user_id,
            scopes,
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )

    async def revoke(self, token: str) -> int:
        """Mark one issued token revoked (a write, not a delete)."""
        async with self._database.connection():
            return int(await AsyncLocalTokenIssuer.revoke(token=token))

    async def close(self) -> None:
        """Close the pool and every connection it holds."""
        await self._database.close()


class LocalDeployment:
    """Settings for one standalone deployment, and one ``agentplane`` twin."""

    SECRET = "local-session-secret-0123456789abcdef"
    PUBLIC_URL = "http://testserver"
    #: The host ``httpx``/the SDK see when the app is driven in-process.
    HOSTS = ("testserver", "127.0.0.1:*", "localhost:*")
    #: A JWKS verifier refuses a plain-http resource off loopback, so the
    #: ``agentplane`` twin publishes https even though it is driven in-process.
    AGENTPLANE_URL = "https://mail.example.com"
    AGENTPLANE_HOSTS = ("mail.example.com:*",)
    ISSUER = "https://id.example.com/realms/rhosocial"

    @classmethod
    def database(cls, **overrides: Any) -> MailDatabaseSettings:
        """One PostgreSQL identity block; nothing connects to it in these tests."""
        values: dict[str, Any] = {
            "host": "db.example.test",
            "name": "mail",
            "user": "mail",
            "schema_name": "mail",
        }
        values.update(overrides)
        return MailDatabaseSettings(**values)

    @classmethod
    def local(cls, **overrides: Any) -> MailServerSettings:
        """One ``local`` deployment with the test host's transport coordinates."""
        values: dict[str, Any] = {
            "identity_system": IdentitySystem.LOCAL,
            "identity_session_secret": SecretStr(cls.SECRET),
            "identity_session_secure": False,
            "public_url": cls.PUBLIC_URL,
            "allowed_hosts": cls.HOSTS,
            "allowed_origins": (cls.PUBLIC_URL,),
        }
        values.update(overrides)
        return MailServerSettings(**values)

    @classmethod
    def agentplane(cls, **overrides: Any) -> MailServerSettings:
        """The unchanged Keycloak deployment."""
        values: dict[str, Any] = {
            "identity_system": IdentitySystem.AGENTPLANE,
            "public_url": cls.AGENTPLANE_URL,
            "allowed_hosts": cls.AGENTPLANE_HOSTS,
            "allowed_origins": (cls.AGENTPLANE_URL,),
        }
        values.update(overrides)
        return MailServerSettings(
            identity_oauth=IdentityOAuthSettings(issuer=cls.ISSUER),
            **values,
        )
