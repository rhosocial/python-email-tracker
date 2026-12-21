# tests/adapters/test_identity_local_sqlite.py

"""The local identity path against a real rhosocial-user over SQLite.

Skipped wherever rhosocial-user (or the async SQLite driver) is not
installed, which is the normal state of this project's own virtual
environment: the package is optional at runtime.  When it is available, the
test binds the four identity models to a throwaway database, creates their
tables through the models themselves, and resolves a real access token through
``authenticate_access_token_async`` -- no SQL, no Postgres.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from rhosocial.email_tracker.adapters.mcp.identity_connection import IdentityConnection
from rhosocial.email_tracker.adapters.mcp.local_auth import LOCAL_ISSUER, LocalAccessTokenSource

RESOURCE = "http://127.0.0.1:8000/mcp"


class TestLocalIdentityOverSqlite:
    @staticmethod
    def require_stack() -> None:
        pytest.importorskip("rhosocial.user.app.local.auth")
        pytest.importorskip("aiosqlite")

    async def test_four_models_bind_and_a_real_token_resolves(self, tmp_path: Path) -> None:
        self.require_stack()
        from rhosocial.activerecord.backend.impl.sqlite.config import SQLiteConnectionConfig
        from rhosocial.user.app.local.auth import (
            AsyncUserAccessToken,
            AsyncUserSession,
            hash_token,
        )
        from rhosocial.user.app.local.profile import AsyncUserInfo
        from rhosocial.user.identity.models import AsyncUser
        from rhosocial.user.rbac.models import AsyncRole

        holder = IdentityConnection(SQLiteConnectionConfig(database=str(tmp_path / "identity.db")))
        models = await holder.bind()
        assert models.user is AsyncUser
        assert models.info is AsyncUserInfo
        assert models.session is AsyncUserSession
        assert models.access_token is AsyncUserAccessToken
        backend = AsyncUser.backend()
        assert AsyncUserInfo.backend() is backend
        assert AsyncUserSession.backend() is backend
        assert AsyncUserAccessToken.backend() is backend
        # Only the four: an unrelated model was not moved onto this backend.
        assert getattr(AsyncRole, "__backend__", None) is not backend

        try:
            for model in (AsyncUser, AsyncUserInfo, AsyncUserSession, AsyncUserAccessToken):
                await model.create_table()

            user = AsyncUser()
            await user.save()
            info = AsyncUserInfo(
                user_id=user.id,
                username="alice",
                email="alice@example.com",
                status="active",
            )
            await info.save()
            raw = "rs_t_integration_secret"
            await AsyncUserAccessToken(
                user_id=user.id,
                name="agent",
                token_hash=hash_token(raw),
                scopes="mail.messages:read",
            ).save()

            source = LocalAccessTokenSource(holder, resource=RESOURCE)
            principal = await source.verify(raw)
            assert principal is not None
            assert principal.central_user_id == str(user.id)
            assert principal.scopes == frozenset({"mail.messages:read"})
            assert principal.issuer == LOCAL_ISSUER

            assert await source.verify("rs_t_unknown") is None

            info.status = "disabled"
            await info.save()
            assert await source.verify(raw) is None
        finally:
            # The pool keeps a worker thread alive; without this the test
            # passes and the process never exits.
            closed = backend.disconnect()
            if inspect.isawaitable(closed):
                await closed
            for model in (AsyncUser, AsyncUserInfo, AsyncUserSession, AsyncUserAccessToken):
                model.__backend__ = None
