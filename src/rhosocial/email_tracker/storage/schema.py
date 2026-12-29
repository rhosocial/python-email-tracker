# src/rhosocial/email_tracker/storage/schema.py

"""The mail tables as ActiveRecord models, and their provisioning plan.

Every table of this application is encapsulated by exactly one model below:
the model owns the table name, the columns, their SQL types, defaults,
constraints and indexes, and it is the only way application code reads or
writes those rows.  There is no second table definition and no hand-written
statement anywhere in the storage layer.

Two things are declared here that a reader will look for:

``JSON_ADAPTER``
    JSONB columns are Pydantic ``dict`` / ``list`` fields carrying
    ``UseSqlType(JsonBType())``; ``UseAdapter(JSONAdapter(), str)`` is the
    preparation pair that serialises the document for the driver and decodes
    the document it returns.  Without the adapter a ``list`` reaches the
    server as a PostgreSQL array literal, which a ``jsonb`` column rejects.

``MailSchema``
    the ordered provisioning plan: create the schema (when the dialect has
    one), then each model's derived ``CREATE TABLE`` chain, rendered and
    applied by the framework's own DDL executor.  ``init-db`` runs it, and a
    test renders it without a database.

The deployment's schema is not compiled in: the connection block's
``default_schema`` decides it, so a model's object references resolve through
the pool the statement runs on (``MailDatabaseSettings.connection_config``).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, ClassVar

from pydantic import Field
from rhosocial.activerecord.backend.expression import CreateSchemaStatement
from rhosocial.activerecord.backend.expression.bases.bases import RenderDialect
from rhosocial.activerecord.backend.expression.column_types import StringColumn
from rhosocial.activerecord.backend.expression.objects import Schema, Table
from rhosocial.activerecord.backend.expression.statements import (
    ColumnDefaultConstraint,
    ColumnForeignKeyConstraint,
    ReferentialAction,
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
from rhosocial.activerecord.backend.options import ExecutionOptions
from rhosocial.activerecord.backend.schema import StatementType
from rhosocial.activerecord.backend.type_adapter import JSONAdapter
from rhosocial.activerecord.base.ddl_execution import AsyncTableDDLExecutor
from rhosocial.activerecord.base.derivation import _TableDeriver
from rhosocial.activerecord.base.field_proxy import FieldProxy
from rhosocial.activerecord.base.fields import UseAdapter, UseConstraint, UseIndex, UseSqlType
from rhosocial.activerecord.field.composite_pk import CompositePKMixin
from rhosocial.activerecord.model import AsyncActiveRecord

__all__ = [
    "Clock",
    "MAIL_MODELS",
    "MailAccount",
    "MailCapabilitySnapshot",
    "MailCredential",
    "MailDdl",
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


class MailDdl:
    """The declaration markers shared by the mail models."""

    @staticmethod
    def default(value: Any) -> Any:
        """A ``DEFAULT`` the database and the Python field agree on."""
        return UseConstraint(ColumnDefaultConstraint, value=value)

    @staticmethod
    def foreign_key(table: str, column: str = "id") -> Any:
        """A ``FOREIGN KEY`` constraint pointing at *table*.*column*.

        The referenced table is a declaration, not a rendering: its dialect
        is resolved by the render that turns this into SQL (``RenderDialect``),
        and its schema by the connection the statement runs on -- the same
        schema the owning table resolves to.
        """
        return UseConstraint(
            ColumnForeignKeyConstraint,
            references=(Table(None, table), [column]),
            on_delete=ReferentialAction.CASCADE,
        )


class MailAccount(AsyncActiveRecord):
    """``mail_accounts``: one mailbox an owner has connected."""

    __primary_key__: ClassVar[str] = "id"

    @classmethod
    def table_name(cls) -> str:
        return "mail_accounts"

    id: Annotated[uuid.UUID, UseSqlType(UUIDType())] = Field(default_factory=uuid.uuid4)
    owner_key: Annotated[
        str, UseSqlType(TextType()), UseIndex("idx_mail_accounts_owner", if_not_exists=True)
    ]
    address: Annotated[str, UseSqlType(TextType())]
    provider_id: Annotated[str, UseSqlType(TextType())]
    display_name: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
    status: Annotated[str, UseSqlType(TextType()), MailDdl.default("active")] = "active"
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
    account_id: Annotated[
        uuid.UUID,
        UseSqlType(UUIDType()),
        MailDdl.foreign_key("mail_accounts"),
        UseIndex("idx_mail_servers_account", if_not_exists=True),
    ]
    owner_key: Annotated[
        str,
        UseSqlType(TextType()),
        UseIndex("idx_mail_servers_owner", if_not_exists=True),
        UseIndex(
            "idx_mail_servers_lookup",
            columns=["owner_key", "account_id", "role", "host", "username"],
            if_not_exists=True,
        ),
    ]
    role: Annotated[str, UseSqlType(TextType())]
    name: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
    host: Annotated[str, UseSqlType(TextType())]
    port: Annotated[int, UseSqlType(IntegerType())]
    username: Annotated[str, UseSqlType(TextType())]
    credential_ref: Annotated[str, UseSqlType(TextType())]
    tls_mode: Annotated[str, UseSqlType(TextType()), MailDdl.default("starttls")] = "starttls"
    auth_mode: Annotated[str, UseSqlType(TextType()), MailDdl.default("app_password")] = (
        "app_password"
    )
    enabled: Annotated[bool, UseSqlType(BooleanType()), MailDdl.default(True)] = True
    status: Annotated[str, UseSqlType(TextType()), MailDdl.default("active")] = "active"
    detached_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    config_json: Annotated[
        dict[str, Any], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("{}")
    ] = Field(default_factory=dict)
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

    server_id: Annotated[uuid.UUID, UseSqlType(UUIDType()), MailDdl.foreign_key("mail_servers")]
    role: Annotated[str, UseSqlType(TextType())]
    declared: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")] = (
        Field(default_factory=list)
    )
    supported: Annotated[
        list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")
    ] = Field(default_factory=list)
    unsupported: Annotated[
        list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")
    ] = Field(default_factory=list)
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
    owner_key: Annotated[
        str, UseSqlType(TextType()), UseIndex("idx_mail_messages_owner", if_not_exists=True)
    ]
    account_id: Annotated[
        uuid.UUID | None,
        UseSqlType(UUIDType()),
        UseIndex("idx_mail_messages_account", if_not_exists=True),
    ] = None
    server_id: Annotated[uuid.UUID | None, UseSqlType(UUIDType())] = None
    source_detached: Annotated[bool, UseSqlType(BooleanType()), MailDdl.default(False)] = False
    mailbox: Annotated[str, UseSqlType(TextType()), MailDdl.default("INBOX")] = "INBOX"
    remote_uid: Annotated[str | None, UseSqlType(TextType())] = None
    uidvalidity: Annotated[str | None, UseSqlType(TextType())] = None
    uidl: Annotated[str | None, UseSqlType(TextType())] = None
    message_id: Annotated[
        str | None,
        UseSqlType(TextType()),
        UseIndex("idx_mail_messages_msgid", if_not_exists=True),
    ] = None
    subject: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
    sender: Annotated[str | None, UseSqlType(TextType())] = None
    internal_date: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    sent_at: Annotated[datetime | None, UseSqlType(TimestampTzType())] = None
    size_bytes: Annotated[int, UseSqlType(IntegerType()), MailDdl.default(0)] = 0
    flags: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")] = (
        Field(default_factory=list)
    )
    snippet: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
    body_text: Annotated[str | None, UseSqlType(TextType())] = None
    body_html: Annotated[str | None, UseSqlType(TextType())] = None
    raw_ref: Annotated[str | None, UseSqlType(TextType())] = None
    sensitive: Annotated[bool, UseSqlType(BooleanType()), MailDdl.default(False)] = False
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
    detail_json: Annotated[
        dict[str, Any], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("{}")
    ] = Field(default_factory=dict)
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
    owner_key: Annotated[
        str,
        UseSqlType(TextType()),
        UseIndex(
            "uq_mail_outbox_idempotency",
            columns=["owner_key", "idempotency_key"],
            unique=True,
            if_not_exists=True,
            partial_condition=lambda dialect: StringColumn(
                dialect, "idempotency_key"
            ).is_not_null(),
        ),
        UseIndex("idx_mail_outbox_owner", if_not_exists=True),
    ]
    account_id: Annotated[uuid.UUID | None, UseSqlType(UUIDType())] = None
    to_addrs: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")] = (
        Field(default_factory=list)
    )
    cc_addrs: Annotated[list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")] = (
        Field(default_factory=list)
    )
    bcc_addrs: Annotated[
        list[str], UseSqlType(JsonBType()), JSON_ADAPTER, MailDdl.default("[]")
    ] = Field(default_factory=list)
    subject: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
    text_body: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
    html_body: Annotated[str | None, UseSqlType(TextType())] = None
    status: Annotated[str, UseSqlType(TextType()), MailDdl.default("draft")] = "draft"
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
    owner_key: Annotated[
        str, UseSqlType(TextType()), UseIndex("idx_mail_delegations_owner", if_not_exists=True)
    ]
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
    owner_key: Annotated[
        str, UseSqlType(TextType()), UseIndex("idx_mail_credentials_owner", if_not_exists=True)
    ]
    label: Annotated[str, UseSqlType(TextType()), MailDdl.default("")] = ""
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
    """The mail schema as ActiveRecord models and their provisioning plan."""

    MODELS: tuple[type[AsyncActiveRecord], ...] = MAIL_MODELS
    """Every table this application owns; ``table_name()`` is the one name."""

    @classmethod
    def tables(cls) -> tuple[str, ...]:
        """The table names, in creation order."""
        return tuple(model.table_name() for model in cls.MODELS)

    @classmethod
    async def apply(cls, backend: Any) -> tuple[str, ...]:
        """Create the schema and every table on *backend*; return the SQL.

        Each model's declaration is derived into a ``CREATE TABLE`` chain by
        the framework (columns, defaults, foreign keys, indexes), rendered on
        the backend's dialect and applied by the framework's DDL executor.
        Every statement is ``IF NOT EXISTS``, so a second run over a live
        schema is a no-op.  The caller supplies the pooled backend, which is
        also what resolves the deployment's schema for the model references.
        """
        dialect = backend.dialect
        with RenderDialect(dialect):
            executed: list[str] = []
            schema_name = backend.get_default_schema()
            if schema_name and dialect.supports_schema():
                statement = CreateSchemaStatement(
                    dialect, Schema(dialect, schema_name), if_not_exists=True
                )
                await backend.execute(
                    *statement.to_sql(), options=ExecutionOptions(stmt_type=StatementType.DDL)
                )
                executed.append(statement.to_sql()[0])
            executor = AsyncTableDDLExecutor(backend)
            for model in cls.MODELS:
                plan = _TableDeriver(model, dialect).create_plan(if_not_exists=True)
                rendered = [statement.to_sql()[0] for statement in plan.statements]
                await executor.execute(plan)
                executed.extend(rendered)
        return tuple(executed)
