# src/rhosocial/email_tracker/storage/schema.py

"""The mail tables as ActiveRecord models, and the plan that provisions them.

Every table of this application is encapsulated by exactly one model below: the
model owns the table name and is the only way application code reads or writes
those rows.  A model carries what a row needs -- the field, its SQL type, its
adapter, the Python-side default -- and no DDL: each table, its columns,
defaults, keys and indexes is one typed statement declared once in
:mod:`~rhosocial.email_tracker.storage.ddl`, as a named query that renders on the
dialect of the backend that applies it.  There is no second table definition.

Two things are declared here that a reader will look for:

``JSON_ADAPTER``
    JSONB columns are Pydantic ``dict`` / ``list`` fields carrying
    ``UseSqlType(JsonBType())``; ``UseAdapter(JSONAdapter(), str)`` is the
    preparation pair that serialises the document for the driver and decodes
    the document it returns.  Without the adapter a ``list`` reaches the
    server as a PostgreSQL array literal, which a ``jsonb`` column rejects.

``MailSchema``
    the ordered provisioning plan: create the schema (when the dialect has
    one), then each table followed by its indexes, every step a named query of
    ``ddl`` resolved on the backend's dialect and executed on that backend.
    ``init-db`` runs it, and a test renders it without a database.

The deployment's schema is not compiled in: the connection block's
``default_schema`` decides it.  ``MailSchema.apply`` qualifies each statement
with the schema the backend resolves, so an object reference cannot bind
through ``search_path`` to another application's table.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, ClassVar

from pydantic import Field
from rhosocial.activerecord.backend.expression import (
    CreateIndexStatement,
    CreateSchemaStatement,
    CreateTableStatement,
)
from rhosocial.activerecord.backend.expression.types import (
    BigIntType,
    BooleanType,
    IntegerType,
    JsonBType,
    TextType,
    TimestampTzType,
    UUIDType,
)
from rhosocial.activerecord.backend.named_expression import resolve_named_expression
from rhosocial.activerecord.backend.options import ExecutionOptions
from rhosocial.activerecord.backend.schema import StatementType
from rhosocial.activerecord.backend.type_adapter import JSONAdapter
from rhosocial.activerecord.base.field_proxy import FieldProxy
from rhosocial.activerecord.base.fields import UseAdapter, UseSqlType
from rhosocial.activerecord.field.composite_pk import CompositePKMixin
from rhosocial.activerecord.model import AsyncActiveRecord

from rhosocial.email_tracker.storage import ddl

__all__ = [
    "Clock",
    "MAIL_MODELS",
    "MailAccount",
    "MailCapabilitySnapshot",
    "MailCredential",
    "MailDelegation",
    "MailMessage",
    "MailMessageHistory",
    "MailOutbox",
    "MailSchema",
    "MailServer",
    "MailSyncState",
]


class Clock:
    """The application-side clock every row is stamped with."""

    @staticmethod
    def now() -> datetime:
        """One instant, in UTC, as a timezone-aware datetime."""
        return datetime.now(timezone.utc)


#: JSONB columns are documents; this is the adapter pair that makes a ``dict``
#: or a ``list`` reach a PostgreSQL ``jsonb`` column as JSON rather than as an
#: array literal, and come back decoded.
JSON_ADAPTER = UseAdapter(JSONAdapter(), str)


class MailAccount(AsyncActiveRecord):
    """``mail_accounts``: one mailbox an owner has connected."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_accounts"

    id: Annotated[uuid.UUID, UseSqlType(UUIDType())] = Field(default_factory=uuid.uuid4)
    owner_key: Annotated[str, UseSqlType(TextType())]
    address: Annotated[str, UseSqlType(TextType())]
    provider_id: Annotated[str, UseSqlType(TextType())]
    display_name: Annotated[str, UseSqlType(TextType())] = ""
    status: Annotated[str, UseSqlType(TextType())] = "active"
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )
    updated_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )

    c: ClassVar[FieldProxy] = FieldProxy()


class MailServer(AsyncActiveRecord):
    """``mail_servers``: one IMAP/POP/SMTP endpoint of an account."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_servers"

    id: Annotated[uuid.UUID, UseSqlType(UUIDType())] = Field(default_factory=uuid.uuid4)
    account_id: Annotated[uuid.UUID, UseSqlType(UUIDType())]
    owner_key: Annotated[str, UseSqlType(TextType())]
    role: Annotated[str, UseSqlType(TextType())]
    name: Annotated[str, UseSqlType(TextType())] = ""
    host: Annotated[str, UseSqlType(TextType())]
    port: Annotated[int, UseSqlType(IntegerType())]
    username: Annotated[str, UseSqlType(TextType())]
    credential_ref: Annotated[str, UseSqlType(TextType())]
    tls_mode: Annotated[str, UseSqlType(TextType())] = "starttls"
    auth_mode: Annotated[str, UseSqlType(TextType())] = "app_password"
    enabled: Annotated[bool, UseSqlType(BooleanType())] = True
    status: Annotated[str, UseSqlType(TextType())] = "active"
    detached_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    config_json: Annotated[dict[str, Any], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=dict
    )
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )
    updated_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )

    c: ClassVar[FieldProxy] = FieldProxy()


class MailCapabilitySnapshot(AsyncActiveRecord):
    """``mail_capability_snapshots``: what a server said it supports."""

    __primary_key__: ClassVar[str] = "server_id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_capability_snapshots"

    server_id: Annotated[uuid.UUID, UseSqlType(UUIDType())]
    role: Annotated[str, UseSqlType(TextType())]
    declared: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=list
    )
    supported: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=list
    )
    unsupported: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=list
    )
    probed_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    error: Annotated[str | None, UseSqlType(TextType())] = None

    c: ClassVar[FieldProxy] = FieldProxy()


class MailMessage(AsyncActiveRecord):
    """``mail_messages``: the cached mirror of one remote message."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_messages"

    id: Annotated[uuid.UUID, UseSqlType(UUIDType())] = Field(default_factory=uuid.uuid4)
    owner_key: Annotated[str, UseSqlType(TextType())]
    account_id: Annotated[uuid.UUID | None, UseSqlType(UUIDType())] = None
    server_id: Annotated[uuid.UUID | None, UseSqlType(UUIDType())] = None
    source_detached: Annotated[bool, UseSqlType(BooleanType())] = False
    mailbox: Annotated[str, UseSqlType(TextType())] = "INBOX"
    remote_uid: Annotated[str | None, UseSqlType(TextType())] = None
    uidvalidity: Annotated[str | None, UseSqlType(TextType())] = None
    uidl: Annotated[str | None, UseSqlType(TextType())] = None
    message_id: Annotated[str | None, UseSqlType(TextType())] = None
    subject: Annotated[str, UseSqlType(TextType())] = ""
    sender: Annotated[str | None, UseSqlType(TextType())] = None
    internal_date: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    sent_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    size_bytes: Annotated[int, UseSqlType(IntegerType())] = 0
    flags: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(default_factory=list)
    snippet: Annotated[str, UseSqlType(TextType())] = ""
    body_text: Annotated[str | None, UseSqlType(TextType())] = None
    body_html: Annotated[str | None, UseSqlType(TextType())] = None
    raw_ref: Annotated[str | None, UseSqlType(TextType())] = None
    sensitive: Annotated[bool, UseSqlType(BooleanType())] = False
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )
    updated_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )

    c: ClassVar[FieldProxy] = FieldProxy()


class MailMessageHistory(AsyncActiveRecord):
    """``mail_message_history``: the append-only status history."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_message_history"

    id: Annotated[int | None, UseSqlType(BigIntType())] = None
    message_id: Annotated[uuid.UUID, UseSqlType(UUIDType())]
    owner_key: Annotated[str, UseSqlType(TextType())]
    event_type: Annotated[str, UseSqlType(TextType())]
    detail_json: Annotated[dict[str, Any], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=dict
    )
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )

    c: ClassVar[FieldProxy] = FieldProxy()


class MailOutbox(AsyncActiveRecord):
    """``mail_outbox``: a draft, and the record of its one commit."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_outbox"

    id: Annotated[uuid.UUID, UseSqlType(UUIDType())] = Field(default_factory=uuid.uuid4)
    owner_key: Annotated[str, UseSqlType(TextType())]
    account_id: Annotated[uuid.UUID | None, UseSqlType(UUIDType())] = None
    to_addrs: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=list
    )
    cc_addrs: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=list
    )
    bcc_addrs: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER] = Field(
        default_factory=list
    )
    subject: Annotated[str, UseSqlType(TextType())] = ""
    text_body: Annotated[str, UseSqlType(TextType())] = ""
    html_body: Annotated[str | None, UseSqlType(TextType())] = None
    status: Annotated[str, UseSqlType(TextType())] = "draft"
    idempotency_key: Annotated[str | None, UseSqlType(TextType())] = None
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )
    sent_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None

    c: ClassVar[FieldProxy] = FieldProxy()


class MailDelegation(AsyncActiveRecord):
    """``mail_delegations``: a view ticket, kept by its hash only."""

    __primary_key__: ClassVar[str] = "ticket_hash"

    @classmethod
    def table_name(cls) -> str:
        return "mail_delegations"

    ticket_hash: Annotated[str, UseSqlType(TextType())]
    owner_key: Annotated[str, UseSqlType(TextType())]
    resource_type: Annotated[str, UseSqlType(TextType())]
    resource_id: Annotated[str, UseSqlType(TextType())]
    action: Annotated[str, UseSqlType(TextType())]
    expires_at: Annotated[datetime, UseSqlType(TimestampTzType())]
    revoked_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )
    last_accessed_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None

    c: ClassVar[FieldProxy] = FieldProxy()


class MailSyncState(CompositePKMixin, AsyncActiveRecord):
    """``mail_sync_state``: the per-mailbox cursor of one server."""

    @classmethod
    def primary_key(cls) -> tuple[str, ...]:
        return ("server_id", "mailbox")

    @classmethod
    def table_name(cls) -> str:
        return "mail_sync_state"

    server_id: Annotated[uuid.UUID, UseSqlType(UUIDType())]
    mailbox: Annotated[str, UseSqlType(TextType())]
    owner_key: Annotated[str, UseSqlType(TextType())]
    uidvalidity: Annotated[str | None, UseSqlType(TextType())] = None
    last_uid: Annotated[str | None, UseSqlType(TextType())] = None
    modseq: Annotated[str | None, UseSqlType(TextType())] = None
    uidl_hash: Annotated[str | None, UseSqlType(TextType())] = None
    updated_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )

    c: ClassVar[FieldProxy] = FieldProxy()


class MailCredential(AsyncActiveRecord):
    """``mail_credentials``: a secret kept out of the MCP channel."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_credentials"

    id: Annotated[uuid.UUID, UseSqlType(UUIDType())] = Field(default_factory=uuid.uuid4)
    owner_key: Annotated[str, UseSqlType(TextType())]
    label: Annotated[str, UseSqlType(TextType())] = ""
    secret: Annotated[str, UseSqlType(TextType())]
    created_at: Annotated[datetime, UseSqlType(TimestampTzType())] = Field(
        default_factory=Clock.now
    )

    c: ClassVar[FieldProxy] = FieldProxy()


#: Every table of this application, in creation order: a referenced table
#: comes before the table that references it.
MAIL_MODELS: tuple[type[AsyncActiveRecord], ...] = (
    MailAccount,
    MailServer,
    MailCapabilitySnapshot,
    MailMessage,
    MailMessageHistory,
    MailOutbox,
    MailDelegation,
    MailSyncState,
    MailCredential,
)


class MailSchema:
    """The mail schema: each table's named query, applied in creation order.

    The plan is data, not SQL: ``steps`` names the queries of
    :mod:`~rhosocial.email_tracker.storage.ddl` and the parameters the caller
    decided (the deployment's schema, and whether the dialect can spell
    ``IF NOT EXISTS``), and ``apply`` resolves each one on the backend's dialect
    and executes it there.  Nothing here spells a statement, so the backend CLI
    can resolve the identical queries, and a test can render the plan without a
    database.
    """

    MODELS: tuple[type[AsyncActiveRecord], ...] = MAIL_MODELS
    """Every table this application owns; ``table_name()`` is the one name."""

    SCHEMA_QUERY: str = f"{ddl.__name__}.create_mail_schema"
    """The named query that creates the deployment's namespace."""

    INDEXES: tuple[tuple[str, str], ...] = (
        ("mail_accounts", "idx_mail_accounts_owner"),
        ("mail_servers", "idx_mail_servers_account"),
        ("mail_servers", "idx_mail_servers_owner"),
        ("mail_servers", "idx_mail_servers_lookup"),
        ("mail_messages", "idx_mail_messages_owner"),
        ("mail_messages", "idx_mail_messages_account"),
        ("mail_messages", "idx_mail_messages_msgid"),
        ("mail_outbox", "uq_mail_outbox_idempotency"),
        ("mail_outbox", "idx_mail_outbox_owner"),
        ("mail_delegations", "idx_mail_delegations_owner"),
        ("mail_credentials", "idx_mail_credentials_owner"),
    )
    """``(table, index)`` for every index this application owns."""

    @classmethod
    def tables(cls) -> tuple[str, ...]:
        """The table names, in creation order."""
        return tuple(model.table_name() for model in cls.MODELS)

    @classmethod
    def qualification(cls, dialect: Any, schema: str | None) -> str | None:
        """The schema *dialect* can qualify names with, or ``None``."""
        if schema is None or not dialect.supports_schema():
            return None
        return schema

    @classmethod
    def query_path(cls, name: str) -> str:
        """The dotted path of the named query that declares object *name*."""
        return f"{ddl.__name__}.{name}"

    @classmethod
    def steps(
        cls, dialect: Any, *, schema: str | None = None
    ) -> tuple[tuple[str, dict[str, Any]], ...]:
        """``((named query path, parameters), ...)`` in provisioning order.

        The namespace comes first, then each table immediately followed by its
        indexes.  ``if_not_exists`` is the dialect's own answer: a dialect that
        cannot spell the clause gets ``False``, and :meth:`apply` guards those
        statements by asking the backend what already exists.
        """
        qualified = cls.qualification(dialect, schema)
        steps: list[tuple[str, dict[str, Any]]] = []
        if qualified is not None:
            steps.append(
                (
                    cls.SCHEMA_QUERY,
                    {
                        "schema": qualified,
                        "if_not_exists": dialect.supports_schema_if_not_exists(),
                    },
                )
            )
        table_params: dict[str, Any] = {
            "schema": qualified,
            "if_not_exists": dialect.supports_if_not_exists_table(),
        }
        index_params: dict[str, Any] = {
            "schema": qualified,
            "if_not_exists": dialect.supports_index_if_not_exists(),
        }
        for table in cls.tables():
            steps.append((cls.query_path(table), dict(table_params)))
            steps.extend(
                (cls.query_path(index), dict(index_params))
                for owner, index in cls.INDEXES
                if owner == table
            )
        return tuple(steps)

    @classmethod
    async def apply(cls, backend: Any) -> tuple[str, ...]:
        """Create the schema and every table on *backend*; return the SQL.

        Each step is the named query of :mod:`~rhosocial.email_tracker.storage.ddl`
        resolved on the backend's dialect, executed through that same backend
        with the DDL statement type.  A dialect that spells ``IF NOT EXISTS``
        makes the plan re-runnable by itself; elsewhere the statement is guarded
        by an introspection check, so a second run over a live schema is a no-op
        either way.  The introspector's cache is dropped afterwards: the schema
        changed under it.  The caller supplies the pooled backend, which is also
        what resolves the deployment's schema for every statement.
        """
        dialect = backend.dialect
        executed: list[str] = []
        options = ExecutionOptions(stmt_type=StatementType.DDL)
        for path, params in cls.steps(dialect, schema=backend.get_default_schema()):
            statement = resolve_named_expression(path, dialect, params)
            if not statement.if_not_exists and await cls.present(backend, statement):
                continue
            sql, binds = statement.to_sql()
            await backend.execute(sql, binds, options=options)
            executed.append(sql)
        cls.forget(backend)
        return tuple(executed)

    @classmethod
    async def present(cls, backend: Any, statement: Any) -> bool:
        """Whether *statement*'s object already exists on *backend*.

        Only asked when the dialect cannot express ``IF NOT EXISTS``: the
        introspection answer is the guard that keeps the plan re-runnable there.
        """
        introspector = getattr(backend, "introspector", None)
        if introspector is None:
            raise RuntimeError(
                f"{type(backend).__name__} can neither spell IF NOT EXISTS nor "
                f"introspect, so the mail schema cannot be applied idempotently"
            )
        if isinstance(statement, CreateSchemaStatement):
            return statement.schema.name in await introspector.list_schemas()
        if isinstance(statement, CreateTableStatement):
            return bool(
                await introspector.table_exists(statement.table.name, statement.table.schema_name)
            )
        if isinstance(statement, CreateIndexStatement):
            return (
                await introspector.get_index_info(
                    statement.table.name,
                    statement.index.name,
                    statement.table.schema_name,
                )
                is not None
            )
        raise TypeError(f"no existence guard for {type(statement).__name__}")

    @classmethod
    def forget(cls, backend: Any) -> None:
        """Drop the introspector's cached view, which this plan just changed."""
        introspector = getattr(backend, "introspector", None)
        clear = getattr(introspector, "clear_cache", None)
        if callable(clear):
            clear()
