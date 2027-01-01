# tests/storage/test_pg_repositories.py

"""End-to-end check of the mail repositories against a real PostgreSQL server.

Opt-in: the suite skips unless ``MAIL_TEST_PG_HOST``, ``MAIL_TEST_PG_USER`` and
``MAIL_TEST_PG_DATABASE`` name a throwaway database.  Each run creates its own
schema, provisions it through :meth:`MailSchema.apply` (twice, proving the plan
is re-runnable), exercises the four repositories and drops the schema again,
so no table of the deploying database is touched.

The pool is built here from the same ``PostgresConnectionConfig`` the
application uses; only the SSL coordinates differ, because the test server
terminates TLS with its own root certificate.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from rhosocial.activerecord.backend.expression.types import JsonBType
from rhosocial.activerecord.backend.impl.postgres.backend import AsyncPostgresBackend
from rhosocial.activerecord.backend.impl.postgres.config import PostgresConnectionConfig
from rhosocial.activerecord.backend.options import ExecutionOptions
from rhosocial.activerecord.backend.schema import StatementType
from rhosocial.activerecord.backend.type_adapter import JSONAdapter
from rhosocial.activerecord.connection.pool import AsyncBackendPool, PoolConfig

from rhosocial.email_tracker.core.account.models import (
    AuthMode,
    MailAccount,
    MailServer,
    OwnerKey,
    ProtocolRole,
    ServerStatus,
)
from rhosocial.email_tracker.core.message.delegation import ViewDelegation
from rhosocial.email_tracker.core.outbox.store import DraftRecord
from rhosocial.email_tracker.storage.postgres_accounts import PostgresAccountStore
from rhosocial.email_tracker.storage.postgres_credentials import PostgresCredentialStore
from rhosocial.email_tracker.storage.postgres_delegations import PostgresDelegationStore
from rhosocial.email_tracker.storage.postgres_outbox import PostgresOutboxStore
from rhosocial.email_tracker.storage.schema import MailSchema

HOST = os.environ.get("MAIL_TEST_PG_HOST", "")
USER = os.environ.get("MAIL_TEST_PG_USER", "")
DATABASE = os.environ.get("MAIL_TEST_PG_DATABASE", "")

requires_postgres = pytest.mark.skipif(
    not (HOST and USER and DATABASE),
    reason="set MAIL_TEST_PG_HOST/USER/DATABASE to run the repository suite",
)

if HOST and sys.platform == "win32":
    # psycopg's async connection cannot run on the Proactor loop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def connection_config(schema: str) -> PostgresConnectionConfig:
    """The deployment's connection block, plus this server's TLS coordinates."""
    options: dict[str, object] = {"search_path": f"{schema},public", "timezone": "UTC"}
    kwargs: dict[str, object] = {}
    root = os.environ.get("MAIL_TEST_PG_SSLROOTCERT")
    if root:
        kwargs = {"sslmode": "verify-full", "sslrootcert": root}
    return PostgresConnectionConfig(
        host=HOST,
        port=int(os.environ.get("MAIL_TEST_PG_PORT", "5432")),
        username=USER,
        password=os.environ.get("MAIL_TEST_PG_PASSWORD", ""),
        database=DATABASE,
        default_schema=schema,
        options=options,
        **kwargs,
    )


async def drop_schema(backend, schema: str) -> None:
    """Remove the throwaway schema, with every table it holds."""
    await backend.execute(
        f'DROP SCHEMA IF EXISTS "{schema}" CASCADE',
        options=ExecutionOptions(stmt_type=StatementType.DDL),
    )


@requires_postgres
async def test_repositories_round_trip_on_postgres() -> None:
    schema = f"mail_probe_{uuid.uuid4().hex[:10]}"
    config = connection_config(schema)
    pool = AsyncBackendPool(
        PoolConfig(
            min_size=1,
            max_size=2,
            backend_factory=lambda: AsyncPostgresBackend(connection_config=config),
        )
    )
    try:
        async with pool.connection() as backend:
            first = await MailSchema.apply(backend)
            second = await MailSchema.apply(backend)
            assert len(first) == len(second), "the provisioning plan is re-runnable"

        async with pool.connection():
            # No document column declares an adapter: the framework's adapter
            # selection reads the declared jsonb SQL type and picks the JSON
            # adapter, so a ``list`` is stored as a document, not as an array.
            for model in MailSchema.MODELS:
                selected = model.get_field_type_adapters()
                for name in model.model_fields:
                    if not isinstance(model.column_data_type(name).data_type, JsonBType):
                        continue
                    assert model.__field_adapters__.get(name) is None, name
                    assert isinstance(selected[name][0], JSONAdapter), name

        owner = OwnerKey.local("42")
        account = MailAccount(
            id=uuid.uuid4(),
            owner=owner,
            address="alice@example.test",
            provider_id="gmail",
        )
        accounts = PostgresAccountStore(pool)
        await accounts.upsert_account(account)
        assert [row.id for row in await accounts.list_accounts(owner)] == [account.id]
        await accounts.upsert_account(
            MailAccount(
                id=account.id,
                owner=owner,
                address="alice+new@example.test",
                provider_id="gmail",
                display_name="Alice",
            )
        )
        updated = await accounts.get_account(owner, str(account.id))
        assert updated is not None and updated.address == "alice+new@example.test"

        server = MailServer(
            id=uuid.uuid4(),
            account_id=account.id,
            owner=owner,
            role=ProtocolRole.IMAP,
            host="imap.example.test",
            port=993,
            username="alice",
            credential_ref=str(uuid.uuid4()),
            config={"folder": "INBOX"},
            tls_mode="ssl",
            auth_mode=AuthMode.APP_PASSWORD,
        )
        await accounts.upsert_server(server)
        listed = await accounts.list_servers(owner, account_id=str(account.id))
        assert [(row.host, row.config) for row in listed] == [
            ("imap.example.test", {"folder": "INBOX"})
        ]
        detached = await accounts.detach_server(owner, str(server.id))
        assert detached is not None and detached.status is ServerStatus.DETACHED
        assert await accounts.purge_server(owner, str(server.id)) is True

        outbox = PostgresOutboxStore(pool)
        draft = DraftRecord(
            draft_id=str(uuid.uuid4()),
            owner_key=str(owner),
            to=("bob@example.test",),
            cc=("carol@example.test",),
            subject="hello",
            text="body",
            html=None,
        )
        await outbox.create(draft)
        stored = await outbox.get(str(owner), draft.draft_id)
        assert stored is not None and stored.to == ("bob@example.test",)
        async with pool.connection() as backend:
            stored_text = (
                await backend.execute(
                    "SELECT to_addrs::text AS to_addrs, cc_addrs::text AS cc_addrs"
                    f' FROM "{schema}"."mail_outbox"'
                )
            ).data[0]
        # The column holds a JSON array; a PostgreSQL array literal would make
        # json.loads fail rather than yield the recipient list.
        assert json.loads(stored_text["to_addrs"]) == ["bob@example.test"]
        assert json.loads(stored_text["cc_addrs"]) == ["carol@example.test"]
        sent, replayed = await outbox.mark_sent(str(owner), draft.draft_id, "key-1")
        assert sent is not None and sent.status == "sent" and replayed is False
        replay, replayed_again = await outbox.mark_sent(str(owner), draft.draft_id, "key-1")
        assert replay is not None and replayed_again is True

        delegations = PostgresDelegationStore(pool)
        delegation = ViewDelegation.create(
            resource_type="message", resource_id="m-1", owner_key=str(owner)
        )
        await delegations.save(delegation)
        resolved = await delegations.resolve(delegation.ticket, owner_key=str(owner))
        assert resolved is not None and resolved.resource_id == "m-1"
        assert await delegations.revoke(delegation.ticket, owner_key=str(owner)) is True
        assert await delegations.resolve(delegation.ticket, owner_key=str(owner)) is None
        expired = ViewDelegation(
            ticket="expired-ticket",
            resource_type="message",
            resource_id="m-2",
            owner_key=str(owner),
            action="view",
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        await delegations.save(expired)
        assert await delegations.resolve("expired-ticket", owner_key=str(owner)) is None

        credentials = PostgresCredentialStore(pool)
        credential_id = await credentials.save(owner_key=str(owner), secret="s3cret", label="imap")
        assert await credentials.resolve(credential_id, owner_key=str(owner)) == "s3cret"
        assert await credentials.resolve(credential_id, owner_key="local:999") is None
        assert await credentials.resolve(credential_id) == "s3cret"
    finally:
        try:
            async with pool.connection() as backend:
                await drop_schema(backend, schema)
        finally:
            await pool.close()
