# src/rhosocial/email_tracker/storage/ddl.py

"""The mail tables as dialect-bound typed DDL statements.

Every table this application owns has exactly one definition, and it is here: a
*named query* per object -- the deployment's schema, each table, each index --
written as a module-level function whose first parameter is the dialect of the
backend that will render it.  The function returns one typed DDL expression
(:class:`~rhosocial.activerecord.backend.expression.CreateSchemaStatement`,
:class:`~rhosocial.activerecord.backend.expression.CreateTableStatement` or
:class:`~rhosocial.activerecord.backend.expression.CreateIndexStatement`) built
from explicit ``ColumnDefinition`` / ``IndexDefinition`` facts; the dialect, not
this module, decides the spelling (``UUID``, ``TIMESTAMP WITH TIME ZONE``,
``BIGSERIAL``, quoting, ``IF NOT EXISTS``).

Named rather than built in place, because the provisioning plan
(:class:`~rhosocial.email_tracker.storage.schema.MailSchema`) names these
functions by dotted path and resolves them on the backend's dialect -- the same
entry point a backend CLI uses (:func:`resolve_named_expression`).  The path of
an object is ``<this module>.<object name>``: the table ``mail_outbox`` is the
function ``mail_outbox``, its index ``uq_mail_outbox_idempotency`` is the
function of that name.  The plan therefore lists object names, never a second
spelling of an object.

The models in :mod:`~rhosocial.email_tracker.storage.schema` are the read/write
mapping of these rows.  They declare no DDL of their own, so a column, its type,
its default, its uniqueness and its foreign key exist once, here.

PostgreSQL refuses inline index definitions inside ``CREATE TABLE``
(``supports_inline_index()`` is false), so an index is always its own statement:
:class:`MailIndex` holds the declaration -- columns, uniqueness, the partial
condition -- and renders the ``CREATE INDEX`` the dialect accepts.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from rhosocial.activerecord.backend.expression import (
    CreateIndexStatement,
    CreateSchemaStatement,
    CreateTableStatement,
)
from rhosocial.activerecord.backend.expression.column_types import StringColumn
from rhosocial.activerecord.backend.expression.objects import Index, Schema, Table
from rhosocial.activerecord.backend.expression.statements import (
    ColumnConstraint,
    ColumnDefaultConstraint,
    ColumnDefinition,
    ColumnForeignKeyConstraint,
    ColumnNotNullConstraint,
    ColumnPrimaryKeyConstraint,
    IndexDefinition,
    ReferentialAction,
    TableConstraint,
    TablePrimaryKeyConstraint,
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
from rhosocial.activerecord.backend.suggestion import column_parts

__all__ = [
    "MailColumn",
    "MailIndex",
    "MailTable",
    "NO_DEFAULT",
    "create_mail_schema",
    "idx_mail_accounts_owner",
    "idx_mail_credentials_owner",
    "idx_mail_delegations_owner",
    "idx_mail_messages_account",
    "idx_mail_messages_msgid",
    "idx_mail_messages_owner",
    "idx_mail_outbox_owner",
    "idx_mail_servers_account",
    "idx_mail_servers_lookup",
    "idx_mail_servers_owner",
    "mail_accounts",
    "mail_capability_snapshots",
    "mail_credentials",
    "mail_delegations",
    "mail_message_history",
    "mail_messages",
    "mail_outbox",
    "mail_servers",
    "mail_sync_state",
    "uq_mail_outbox_idempotency",
]


class NoDefault:
    """The absence of a ``DEFAULT``: not ``None``, not ``False``, not ``0``."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "NO_DEFAULT"


#: The marker a :class:`MailColumn` carries when the column declares no default.
NO_DEFAULT = NoDefault()


class MailColumn:
    """One column of a mail table, declared as the facts a dialect renders.

    ``data_type`` is the SQL type *class* to build (``UUIDType``, ``TextType``,
    ...), not an instance: a type belongs to the dialect that spells it, so it is
    constructed with the dialect rendering the statement.  ``generated_key``
    marks the one integer key the database assigns; the dialect's generated-key
    answer supplies both the storage type (``BIGSERIAL`` on PostgreSQL) and any
    attribute clause, which is what a bare optional-integer primary key used to
    be derived into.  ``references`` is ``(table, column)``; the referenced table
    is qualified with the same schema as the owning one, so an object reference
    cannot bind to another application's table through ``search_path``.
    """

    def __init__(
        self,
        name: str,
        data_type: Callable[[Any], Any] | None = None,
        *,
        nullable: bool = False,
        primary_key: bool = False,
        default: Any = NO_DEFAULT,
        references: tuple[str, str] | None = None,
        on_delete: ReferentialAction = ReferentialAction.CASCADE,
        generated_key: bool = False,
    ) -> None:
        if generated_key != (data_type is None):
            raise ValueError(
                f"{name}: a column declares a data type or a generated key, not "
                f"either-or; give exactly one of `data_type` / `generated_key`"
            )
        self.name = name
        self.data_type = data_type
        self.nullable = nullable
        self.primary_key = primary_key
        self.default = default
        self.references = references
        self.on_delete = on_delete
        self.generated_key = generated_key

    def storage(self, dialect: Any) -> tuple[Any, list[Any]]:
        """The column's storage type and attributes, as *dialect* answers them."""
        if self.generated_key:
            return column_parts(dialect, BigIntType(dialect))
        data_type = self.data_type
        if data_type is None:  # defensive: the constructor admits one of the two
            raise RuntimeError(f"{self.name} declares neither a type nor a generated key")
        return data_type(dialect), []

    def definition(self, dialect: Any, *, schema: str | None = None) -> ColumnDefinition:
        """The ``ColumnDefinition`` clause of this column on *dialect*."""
        data_type, attributes = self.storage(dialect)
        constraints: list[ColumnConstraint] = []
        if self.primary_key:
            constraints.append(
                ColumnConstraint(dialect, branch=ColumnPrimaryKeyConstraint(dialect))
            )
        if not self.nullable:
            constraints.append(ColumnConstraint(dialect, branch=ColumnNotNullConstraint(dialect)))
        if self.default is not NO_DEFAULT:
            constraints.append(
                ColumnConstraint(dialect, branch=ColumnDefaultConstraint(dialect, self.default))
            )
        if self.references is not None:
            target, column = self.references
            constraints.append(
                ColumnConstraint(
                    dialect,
                    branch=ColumnForeignKeyConstraint(
                        dialect,
                        references=(Table(dialect, target, schema_name=schema), [column]),
                        on_delete=self.on_delete,
                    ),
                )
            )
        return ColumnDefinition(
            dialect, self.name, data_type, constraints=constraints, attributes=attributes
        )


class MailTable:
    """One mail table: its name, its columns and its composite key, if any.

    A single-column key rides on the column (``primary_key=True``); a key over
    more than one column is the table-level ``PRIMARY KEY (...)`` clause this
    class carries, because that is where SQL states it.
    """

    def __init__(
        self,
        name: str,
        columns: Sequence[MailColumn],
        *,
        primary_key: Sequence[str] = (),
    ) -> None:
        self.name = name
        self.columns = tuple(columns)
        self.primary_key = tuple(primary_key)

    def statement(
        self, dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
    ) -> CreateTableStatement:
        """The ``CREATE TABLE`` statement of this table on *dialect*.

        *if_not_exists* is the caller's idempotency request; a dialect that
        cannot spell the clause refuses it at render time, so the caller asks
        the dialect's capability first rather than this class guessing.
        """
        constraints: list[TableConstraint] = []
        if self.primary_key:
            constraints.append(
                TableConstraint(
                    dialect,
                    branch=TablePrimaryKeyConstraint(dialect, list(self.primary_key)),
                )
            )
        return CreateTableStatement(
            dialect,
            table=Table(dialect, self.name, schema_name=schema),
            columns=[column.definition(dialect, schema=schema) for column in self.columns],
            table_constraints=constraints,
            if_not_exists=if_not_exists,
        )


class MailIndex:
    """One mail index: its declaration, and the statement that creates it.

    ``partial`` is a ``dialect -> predicate`` callable, not a predicate: the
    condition is an expression over the index's columns and is bound to the
    dialect like every other expression.  The declaration is an
    ``IndexDefinition`` because that is the one description of an index the
    expression layer defines; PostgreSQL will not take it inline in ``CREATE
    TABLE``, so :meth:`statement` renders it as the standalone ``CREATE INDEX``
    the dialect does accept.
    """

    def __init__(
        self,
        name: str,
        columns: Sequence[str],
        *,
        unique: bool = False,
        partial: Callable[[Any], Any] | None = None,
    ) -> None:
        self.name = name
        self.columns = tuple(columns)
        self.unique = unique
        self.partial = partial

    def definition(self, dialect: Any) -> IndexDefinition:
        """The ``IndexDefinition`` of this index on *dialect*."""
        condition = self.partial(dialect) if self.partial is not None else None
        return IndexDefinition(
            dialect,
            self.name,
            list(self.columns),
            unique=self.unique,
            partial_condition=condition,
        )

    def statement(
        self,
        dialect: Any,
        table: str,
        *,
        schema: str | None = None,
        if_not_exists: bool = False,
    ) -> CreateIndexStatement:
        """The ``CREATE INDEX`` statement of this index on *table*."""
        definition = self.definition(dialect)
        return CreateIndexStatement(
            dialect,
            index=Index(dialect, definition.name),
            table=Table(dialect, table, schema_name=schema),
            columns=definition.columns,
            unique=definition.unique,
            if_not_exists=if_not_exists,
            where=definition.partial_condition,
            include=definition.include_columns,
            tablespace=definition.tablespace,
        )


def create_mail_schema(
    dialect: Any, schema: str, *, if_not_exists: bool = False
) -> CreateSchemaStatement:
    """Named query: ``CREATE SCHEMA`` for the deployment's mail namespace."""
    return CreateSchemaStatement(dialect, Schema(dialect, schema), if_not_exists=if_not_exists)


def mail_accounts(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_accounts``."""
    return MailTable(
        "mail_accounts",
        (
            MailColumn("id", UUIDType, primary_key=True),
            MailColumn("owner_key", TextType),
            MailColumn("address", TextType),
            MailColumn("provider_id", TextType),
            MailColumn("display_name", TextType, default=""),
            MailColumn("status", TextType, default="active"),
            MailColumn("created_at", TimestampTzType),
            MailColumn("updated_at", TimestampTzType),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def idx_mail_accounts_owner(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_accounts_owner``."""
    return MailIndex("idx_mail_accounts_owner", ("owner_key",)).statement(
        dialect, "mail_accounts", schema=schema, if_not_exists=if_not_exists
    )


def mail_servers(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_servers``."""
    return MailTable(
        "mail_servers",
        (
            MailColumn("id", UUIDType, primary_key=True),
            MailColumn("account_id", UUIDType, references=("mail_accounts", "id")),
            MailColumn("owner_key", TextType),
            MailColumn("role", TextType),
            MailColumn("name", TextType, default=""),
            MailColumn("host", TextType),
            MailColumn("port", IntegerType),
            MailColumn("username", TextType),
            MailColumn("credential_ref", TextType),
            MailColumn("tls_mode", TextType, default="starttls"),
            MailColumn("auth_mode", TextType, default="app_password"),
            MailColumn("enabled", BooleanType, default=True),
            MailColumn("status", TextType, default="active"),
            MailColumn("detached_at", TimestampTzType, nullable=True),
            MailColumn("config_json", JsonBType, default="{}"),
            MailColumn("created_at", TimestampTzType),
            MailColumn("updated_at", TimestampTzType),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def idx_mail_servers_account(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_servers_account``."""
    return MailIndex("idx_mail_servers_account", ("account_id",)).statement(
        dialect, "mail_servers", schema=schema, if_not_exists=if_not_exists
    )


def idx_mail_servers_owner(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_servers_owner``."""
    return MailIndex("idx_mail_servers_owner", ("owner_key",)).statement(
        dialect, "mail_servers", schema=schema, if_not_exists=if_not_exists
    )


def idx_mail_servers_lookup(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_servers_lookup``."""
    return MailIndex(
        "idx_mail_servers_lookup",
        ("owner_key", "account_id", "role", "host", "username"),
    ).statement(dialect, "mail_servers", schema=schema, if_not_exists=if_not_exists)


def mail_capability_snapshots(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_capability_snapshots``."""
    return MailTable(
        "mail_capability_snapshots",
        (
            MailColumn(
                "server_id",
                UUIDType,
                primary_key=True,
                references=("mail_servers", "id"),
            ),
            MailColumn("role", TextType),
            MailColumn("declared", JsonBType, default="[]"),
            MailColumn("supported", JsonBType, default="[]"),
            MailColumn("unsupported", JsonBType, default="[]"),
            MailColumn("probed_at", TimestampTzType, nullable=True),
            MailColumn("error", TextType, nullable=True),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def mail_messages(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_messages``."""
    return MailTable(
        "mail_messages",
        (
            MailColumn("id", UUIDType, primary_key=True),
            MailColumn("owner_key", TextType),
            MailColumn("account_id", UUIDType, nullable=True),
            MailColumn("server_id", UUIDType, nullable=True),
            MailColumn("source_detached", BooleanType, default=False),
            MailColumn("mailbox", TextType, default="INBOX"),
            MailColumn("remote_uid", TextType, nullable=True),
            MailColumn("uidvalidity", TextType, nullable=True),
            MailColumn("uidl", TextType, nullable=True),
            MailColumn("message_id", TextType, nullable=True),
            MailColumn("subject", TextType, default=""),
            MailColumn("sender", TextType, nullable=True),
            MailColumn("internal_date", TimestampTzType, nullable=True),
            MailColumn("sent_at", TimestampTzType, nullable=True),
            MailColumn("size_bytes", IntegerType, default=0),
            MailColumn("flags", JsonBType, default="[]"),
            MailColumn("snippet", TextType, default=""),
            MailColumn("body_text", TextType, nullable=True),
            MailColumn("body_html", TextType, nullable=True),
            MailColumn("raw_ref", TextType, nullable=True),
            MailColumn("sensitive", BooleanType, default=False),
            MailColumn("created_at", TimestampTzType),
            MailColumn("updated_at", TimestampTzType),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def idx_mail_messages_owner(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_messages_owner``."""
    return MailIndex("idx_mail_messages_owner", ("owner_key",)).statement(
        dialect, "mail_messages", schema=schema, if_not_exists=if_not_exists
    )


def idx_mail_messages_account(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_messages_account``."""
    return MailIndex("idx_mail_messages_account", ("account_id",)).statement(
        dialect, "mail_messages", schema=schema, if_not_exists=if_not_exists
    )


def idx_mail_messages_msgid(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_messages_msgid``."""
    return MailIndex("idx_mail_messages_msgid", ("message_id",)).statement(
        dialect, "mail_messages", schema=schema, if_not_exists=if_not_exists
    )


def mail_message_history(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_message_history``."""
    return MailTable(
        "mail_message_history",
        (
            MailColumn("id", primary_key=True, generated_key=True),
            MailColumn("message_id", UUIDType),
            MailColumn("owner_key", TextType),
            MailColumn("event_type", TextType),
            MailColumn("detail_json", JsonBType, default="{}"),
            MailColumn("created_at", TimestampTzType),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def mail_outbox(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_outbox``."""
    return MailTable(
        "mail_outbox",
        (
            MailColumn("id", UUIDType, primary_key=True),
            MailColumn("owner_key", TextType),
            MailColumn("account_id", UUIDType, nullable=True),
            MailColumn("to_addrs", JsonBType, default="[]"),
            MailColumn("cc_addrs", JsonBType, default="[]"),
            MailColumn("bcc_addrs", JsonBType, default="[]"),
            MailColumn("subject", TextType, default=""),
            MailColumn("text_body", TextType, default=""),
            MailColumn("html_body", TextType, nullable=True),
            MailColumn("status", TextType, default="draft"),
            MailColumn("idempotency_key", TextType, nullable=True),
            MailColumn("created_at", TimestampTzType),
            MailColumn("sent_at", TimestampTzType, nullable=True),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def uq_mail_outbox_idempotency(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: the partial unique index that makes one commit one commit."""
    return MailIndex(
        "uq_mail_outbox_idempotency",
        ("owner_key", "idempotency_key"),
        unique=True,
        partial=lambda dialect: StringColumn(dialect, "idempotency_key").is_not_null(),
    ).statement(dialect, "mail_outbox", schema=schema, if_not_exists=if_not_exists)


def idx_mail_outbox_owner(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_outbox_owner``."""
    return MailIndex("idx_mail_outbox_owner", ("owner_key",)).statement(
        dialect, "mail_outbox", schema=schema, if_not_exists=if_not_exists
    )


def mail_delegations(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_delegations``."""
    return MailTable(
        "mail_delegations",
        (
            MailColumn("ticket_hash", TextType, primary_key=True),
            MailColumn("owner_key", TextType),
            MailColumn("resource_type", TextType),
            MailColumn("resource_id", TextType),
            MailColumn("action", TextType),
            MailColumn("expires_at", TimestampTzType),
            MailColumn("revoked_at", TimestampTzType, nullable=True),
            MailColumn("created_at", TimestampTzType),
            MailColumn("last_accessed_at", TimestampTzType, nullable=True),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def idx_mail_delegations_owner(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_delegations_owner``."""
    return MailIndex("idx_mail_delegations_owner", ("owner_key",)).statement(
        dialect, "mail_delegations", schema=schema, if_not_exists=if_not_exists
    )


def mail_sync_state(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_sync_state``."""
    return MailTable(
        "mail_sync_state",
        (
            MailColumn("server_id", UUIDType),
            MailColumn("mailbox", TextType),
            MailColumn("owner_key", TextType),
            MailColumn("uidvalidity", TextType, nullable=True),
            MailColumn("last_uid", TextType, nullable=True),
            MailColumn("modseq", TextType, nullable=True),
            MailColumn("uidl_hash", TextType, nullable=True),
            MailColumn("updated_at", TimestampTzType),
        ),
        primary_key=("server_id", "mailbox"),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def mail_credentials(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateTableStatement:
    """Named query: ``CREATE TABLE ... mail_credentials``."""
    return MailTable(
        "mail_credentials",
        (
            MailColumn("id", UUIDType, primary_key=True),
            MailColumn("owner_key", TextType),
            MailColumn("label", TextType, default=""),
            MailColumn("secret", TextType),
            MailColumn("created_at", TimestampTzType),
        ),
    ).statement(dialect, schema=schema, if_not_exists=if_not_exists)


def idx_mail_credentials_owner(
    dialect: Any, *, schema: str | None = None, if_not_exists: bool = False
) -> CreateIndexStatement:
    """Named query: ``CREATE INDEX ... idx_mail_credentials_owner``."""
    return MailIndex("idx_mail_credentials_owner", ("owner_key",)).statement(
        dialect, "mail_credentials", schema=schema, if_not_exists=if_not_exists
    )
