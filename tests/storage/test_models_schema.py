# tests/storage/test_models_schema.py

"""The mail tables are typed DDL named queries, and the models map their rows.

No database and no driver: each named query of
:mod:`rhosocial.email_tracker.storage.ddl` is built on a PostgreSQL dialect and
rendered.  The tests assert the facts a deployment depends on -- the table set,
the column names, the primary keys, the foreign keys, the document columns, the
partial unique index and the database-assigned surrogate key -- and that the
provisioning plan names exactly the objects that are declared, once.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_origin

import pytest
from rhosocial.activerecord.backend.expression import (
    CreateIndexStatement,
    CreateSchemaStatement,
    CreateTableStatement,
)
from rhosocial.activerecord.backend.expression.types import JsonBType
from rhosocial.activerecord.backend.impl.postgres.dialect import PostgresDialect
from rhosocial.activerecord.backend.named_expression import resolve_named_expression
from rhosocial.activerecord.backend.options import ExecutionOptions
from rhosocial.activerecord.backend.schema import StatementType

from rhosocial.email_tracker.storage import ddl, schema

TABLES = (
    "mail_accounts",
    "mail_servers",
    "mail_capability_snapshots",
    "mail_messages",
    "mail_message_history",
    "mail_outbox",
    "mail_delegations",
    "mail_sync_state",
    "mail_credentials",
)

#: Every column that holds a document, and the model that maps it: the JSONB
#: columns are exactly these, each a ``dict`` or a ``list`` field.
DOCUMENT_FIELDS = (
    (schema.MailServer, "config_json"),
    (schema.MailCapabilitySnapshot, "declared"),
    (schema.MailCapabilitySnapshot, "supported"),
    (schema.MailCapabilitySnapshot, "unsupported"),
    (schema.MailMessage, "flags"),
    (schema.MailMessageHistory, "detail_json"),
    (schema.MailOutbox, "to_addrs"),
    (schema.MailOutbox, "cc_addrs"),
    (schema.MailOutbox, "bcc_addrs"),
)

INDEXES = (
    "idx_mail_accounts_owner",
    "idx_mail_servers_account",
    "idx_mail_servers_owner",
    "idx_mail_servers_lookup",
    "idx_mail_messages_owner",
    "idx_mail_messages_account",
    "idx_mail_messages_msgid",
    "uq_mail_outbox_idempotency",
    "idx_mail_outbox_owner",
    "idx_mail_delegations_owner",
    "idx_mail_credentials_owner",
)

ROOT = Path(__file__).resolve().parents[2]

#: Names of the layers this repository no longer has.  Spelled as fragments so
#: the guard does not match its own source text.
FORBIDDEN = (
    "Table" "Deriver",
    "Table" "DDL",
    "ddl_" "execution",
    "base." "derivation",
    "Format" "Dialect",
)


@pytest.fixture()
def dialect() -> PostgresDialect:
    """A PostgreSQL dialect with a version, as a connected backend has."""
    return PostgresDialect(version=(18, 0, 0))


def rendered(dialect: PostgresDialect, name: str, **params: Any) -> str:
    """One named query, rendered but not executed."""
    return getattr(ddl, name)(dialect, **params).to_sql()[0]


class TestModelCoverage:
    def test_every_table_is_encapsulated_by_one_model(self) -> None:
        assert schema.MailSchema.tables() == TABLES
        assert len(set(TABLES)) == len(TABLES)

    def test_models_are_declared_in_creation_order(self) -> None:
        names = [model.table_name() for model in schema.MAIL_MODELS]
        assert names.index("mail_accounts") < names.index("mail_servers")
        assert names.index("mail_servers") < names.index("mail_capability_snapshots")

    def test_every_model_declares_a_primary_key(self) -> None:
        for model in schema.MAIL_MODELS:
            assert model.primary_key() is not None, model.table_name()

    def test_composite_key_is_declared_as_a_tuple(self) -> None:
        assert schema.MailSyncState.primary_key() == ("server_id", "mailbox")


class TestColumnMapping:
    def test_server_field_names_are_column_names(self) -> None:
        for field in (
            "id",
            "account_id",
            "owner_key",
            "role",
            "name",
            "host",
            "port",
            "username",
            "credential_ref",
            "tls_mode",
            "auth_mode",
            "enabled",
            "status",
            "detached_at",
            "config_json",
            "created_at",
            "updated_at",
        ):
            assert schema.MailServer.get_column_name(field) == field

    def test_json_columns_are_documents(self) -> None:
        """A document column declares its jsonb type and no adapter of its own.

        How the document reaches the driver is not this repository's to declare:
        a ``dict`` / ``list`` field whose ``UseSqlType`` names a JSON type is
        routed to the backend's JSON adapter on the insert and bulk-update
        paths by the framework's adapter selection, which its own guard tests
        pin (``get_field_type_adapters``).  The one thing worth guarding here
        is the absence of a manual adapter: declaring one would mean the
        framework's answer is being overridden.
        """
        declared = [
            (model, name)
            for model in schema.MAIL_MODELS
            for name in model.model_fields
            if isinstance(model.column_data_type(name).data_type, JsonBType)
        ]
        assert declared == list(DOCUMENT_FIELDS)
        for model, field in DOCUMENT_FIELDS:
            container = get_origin(model.model_fields[field].annotation)
            assert container in (dict, list), field
            assert not model.__field_adapters__.get(field), field


class TestNamedQueries:
    def test_one_table_query_per_table(self, dialect: PostgresDialect) -> None:
        for table in TABLES:
            statement = getattr(ddl, table)(dialect)
            assert isinstance(statement, CreateTableStatement)
            assert statement.table.name == table
            assert statement.table.schema_name is None
            assert statement.to_sql()[0].startswith(f'CREATE TABLE "{table}"')

    def test_one_index_query_per_index(self, dialect: PostgresDialect) -> None:
        for index in INDEXES:
            statement = getattr(ddl, index)(dialect)
            assert isinstance(statement, CreateIndexStatement)
            assert statement.index.name == index

    def test_declared_indexes_are_the_plan_indexes(self) -> None:
        assert tuple(index for _owner, index in schema.MailSchema.INDEXES) == INDEXES

    def test_schema_query_creates_the_namespace(self, dialect: PostgresDialect) -> None:
        statement = ddl.create_mail_schema(dialect, "mail", if_not_exists=True)
        assert isinstance(statement, CreateSchemaStatement)
        assert statement.to_sql()[0] == 'CREATE SCHEMA IF NOT EXISTS "mail"'

    def test_every_table_declares_a_primary_key(self, dialect: PostgresDialect) -> None:
        for table in TABLES:
            assert "PRIMARY KEY" in rendered(dialect, table), table


class TestAccounts:
    def test_columns_and_defaults(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_accounts")
        assert '"id" UUID PRIMARY KEY NOT NULL' in sql
        assert "\"display_name\" TEXT NOT NULL DEFAULT ''" in sql
        assert "\"status\" TEXT NOT NULL DEFAULT 'active'" in sql
        assert '"created_at" TIMESTAMP WITH TIME ZONE NOT NULL' in sql

    def test_owner_index(self, dialect: PostgresDialect) -> None:
        assert rendered(dialect, "idx_mail_accounts_owner") == (
            'CREATE INDEX "idx_mail_accounts_owner" ON "mail_accounts" ("owner_key")'
        )


class TestServers:
    def test_references_the_account(self, dialect: PostgresDialect) -> None:
        assert (
            '"account_id" UUID NOT NULL REFERENCES "mail_accounts"("id") ON DELETE CASCADE'
            in rendered(dialect, "mail_servers")
        )

    def test_config_is_a_json_document(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_servers")
        assert "\"config_json\" JSONB NOT NULL DEFAULT '{}'" in sql
        assert '"enabled" BOOLEAN NOT NULL DEFAULT TRUE' in sql

    def test_lookup_index_covers_the_columns_the_queries_read(
        self, dialect: PostgresDialect
    ) -> None:
        assert (
            'ON "mail_servers" ("owner_key", "account_id", "role", "host", "username")'
            in rendered(dialect, "idx_mail_servers_lookup")
        )
        for index, column in (
            ("idx_mail_servers_account", "account_id"),
            ("idx_mail_servers_owner", "owner_key"),
        ):
            assert f'"{index}" ON "mail_servers" ("{column}")' in rendered(dialect, index)


class TestCapabilities:
    def test_one_snapshot_per_server(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_capability_snapshots")
        assert '"server_id" UUID PRIMARY KEY NOT NULL REFERENCES "mail_servers"("id")' in sql
        assert "\"declared\" JSONB NOT NULL DEFAULT '[]'" in sql
        assert '"probed_at" TIMESTAMP WITH TIME ZONE,' in sql
        assert '"error" TEXT)' in sql


class TestMessages:
    def test_optional_source_columns(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_messages")
        assert '"account_id" UUID,' in sql
        assert '"server_id" UUID,' in sql
        assert "\"mailbox\" TEXT NOT NULL DEFAULT 'INBOX'" in sql
        assert '"size_bytes" INTEGER NOT NULL DEFAULT 0' in sql
        assert "\"flags\" JSONB NOT NULL DEFAULT '[]'" in sql

    def test_message_id_index(self, dialect: PostgresDialect) -> None:
        assert 'ON "mail_messages" ("message_id")' in rendered(dialect, "idx_mail_messages_msgid")


class TestHistory:
    def test_key_is_bigserial(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_message_history")
        assert '"id" BIGSERIAL PRIMARY KEY NOT NULL' in sql
        assert "\"detail_json\" JSONB NOT NULL DEFAULT '{}'" in sql


class TestOutbox:
    def test_idempotency_index_is_unique_and_partial(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "uq_mail_outbox_idempotency")
        assert sql.startswith("CREATE UNIQUE INDEX")
        assert 'ON "mail_outbox" ("owner_key", "idempotency_key")' in sql
        assert sql.endswith('WHERE "idempotency_key" IS NOT NULL')
        assert '"idempotency_key" TEXT,' in rendered(dialect, "mail_outbox")

    def test_owner_index(self, dialect: PostgresDialect) -> None:
        assert 'ON "mail_outbox" ("owner_key")' in rendered(dialect, "idx_mail_outbox_owner")


class TestDelegations:
    def test_ticket_hash_is_the_key(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_delegations")
        assert '"ticket_hash" TEXT PRIMARY KEY NOT NULL' in sql
        assert '"expires_at" TIMESTAMP WITH TIME ZONE NOT NULL' in sql
        assert '"revoked_at" TIMESTAMP WITH TIME ZONE,' in sql


class TestSyncState:
    def test_composite_primary_key(self, dialect: PostgresDialect) -> None:
        assert 'PRIMARY KEY ("server_id", "mailbox")' in rendered(dialect, "mail_sync_state")


class TestCredentials:
    def test_label_defaults_and_owner_index(self, dialect: PostgresDialect) -> None:
        assert "\"label\" TEXT NOT NULL DEFAULT ''" in rendered(dialect, "mail_credentials")
        assert 'ON "mail_credentials" ("owner_key")' in rendered(
            dialect, "idx_mail_credentials_owner"
        )


class TestSchemaQualification:
    def test_every_statement_takes_the_schema(self, dialect: PostgresDialect) -> None:
        sql = rendered(dialect, "mail_servers", schema="mail")
        assert sql.startswith('CREATE TABLE "mail"."mail_servers"')
        assert 'REFERENCES "mail"."mail_accounts"("id")' in sql
        assert 'ON "mail"."mail_servers"' in rendered(
            dialect, "idx_mail_servers_lookup", schema="mail"
        )

    def test_if_not_exists_is_the_callers_request(self, dialect: PostgresDialect) -> None:
        assert rendered(dialect, "mail_accounts").startswith('CREATE TABLE "mail_accounts"')
        assert rendered(dialect, "mail_accounts", if_not_exists=True).startswith(
            'CREATE TABLE IF NOT EXISTS "mail_accounts"'
        )


class TestProvisioningPlan:
    def test_plan_order(self, dialect: PostgresDialect) -> None:
        steps = schema.MailSchema.steps(dialect, schema="mail")
        paths = [path for path, _params in steps]
        assert paths[0] == schema.MailSchema.SCHEMA_QUERY
        assert paths[1] == f"{ddl.__name__}.mail_accounts"
        assert paths[2] == f"{ddl.__name__}.idx_mail_accounts_owner"
        assert paths[-1] == f"{ddl.__name__}.idx_mail_credentials_owner"

    def test_plan_is_objects_only_once(self, dialect: PostgresDialect) -> None:
        paths = [path for path, _params in schema.MailSchema.steps(dialect, schema="mail")]
        names = [path.rpartition(".")[2] for path in paths]
        expected = [schema.MailSchema.SCHEMA_QUERY.rpartition(".")[2]]
        for table in TABLES:
            expected.append(table)
            expected.extend(index for owner, index in schema.MailSchema.INDEXES if owner == table)
        assert names == expected
        assert len(set(names)) == len(names)

    def test_plan_names_only_declared_queries(self, dialect: PostgresDialect) -> None:
        for path, params in schema.MailSchema.steps(dialect, schema="mail"):
            assert path.rpartition(".")[0] == ddl.__name__
            statement = resolve_named_expression(path, dialect, params)
            assert isinstance(
                statement,
                (CreateSchemaStatement, CreateTableStatement, CreateIndexStatement),
            )
            assert statement.if_not_exists, path

    def test_plan_qualifies_the_deployment_schema(self, dialect: PostgresDialect) -> None:
        for path, params in schema.MailSchema.steps(dialect, schema="mail"):
            assert params["schema"] == "mail", path

    def test_plan_leaves_names_unqualified_without_a_schema(self, dialect: PostgresDialect) -> None:
        for path, params in schema.MailSchema.steps(dialect):
            assert params["schema"] is None, path
        assert schema.MailSchema.steps(dialect)[0][0] != schema.MailSchema.SCHEMA_QUERY


class GuardedDialect(PostgresDialect):
    """A dialect that can render every statement but spells no ``IF NOT EXISTS``."""

    def supports_schema_if_not_exists(self) -> bool:
        return False

    def supports_if_not_exists_table(self) -> bool:
        return False

    def supports_index_if_not_exists(self) -> bool:
        return False


class RecordingIntrospector:
    """An introspector that answers from a fixed inventory."""

    def __init__(self, schemas: tuple[str, ...], tables: tuple[str, ...]) -> None:
        self.schemas = schemas
        self.tables = tables
        self.cleared = False

    async def list_schemas(self) -> list[str]:
        return list(self.schemas)

    async def table_exists(self, table_name: str, schema: str | None = None) -> bool:
        return table_name in self.tables

    async def get_index_info(
        self, table_name: str, index_name: str, schema: str | None = None
    ) -> object | None:
        return None

    def clear_cache(self) -> None:
        self.cleared = True


class RecordingBackend:
    """A backend that records what it was asked to execute."""

    def __init__(self, dialect: Any, schema: str | None = None) -> None:
        self.dialect = dialect
        self.introspector = RecordingIntrospector(("mail",), ("mail_accounts",))
        self.executed: list[str] = []
        self.options: list[ExecutionOptions] = []
        self._schema = schema

    def get_default_schema(self) -> str | None:
        return self._schema

    async def execute(
        self, sql: str, params: Any = None, options: ExecutionOptions | None = None
    ) -> None:
        self.executed.append(sql)
        if options is not None:
            self.options.append(options)


class TestApply:
    async def test_apply_executes_the_whole_plan_as_ddl(self) -> None:
        dialect = PostgresDialect(version=(18, 0, 0))
        backend = RecordingBackend(dialect, schema="mail")
        executed = await schema.MailSchema.apply(backend)
        assert executed == tuple(backend.executed)
        assert executed[0] == 'CREATE SCHEMA IF NOT EXISTS "mail"'
        assert len(executed) == len(schema.MailSchema.steps(dialect, schema="mail"))
        assert all(options.stmt_type is StatementType.DDL for options in backend.options)

    async def test_apply_is_a_no_op_the_second_time(self) -> None:
        dialect = PostgresDialect(version=(18, 0, 0))
        backend = RecordingBackend(dialect, schema="mail")
        first = await schema.MailSchema.apply(backend)
        second = await schema.MailSchema.apply(backend)
        assert first == second, "every statement carries IF NOT EXISTS"

    async def test_apply_guards_a_dialect_that_cannot_say_if_not_exists(self) -> None:
        dialect = GuardedDialect(version=(18, 0, 0))
        backend = RecordingBackend(dialect, schema="mail")
        executed = await schema.MailSchema.apply(backend)
        plan = schema.MailSchema.steps(dialect, schema="mail")
        # The schema and the one existing table are skipped; everything else runs.
        assert len(executed) == len(plan) - 2
        assert 'CREATE SCHEMA "mail"' not in executed
        assert not any(sql.startswith('CREATE TABLE "mail"."mail_accounts"') for sql in executed)
        assert any(sql.startswith('CREATE TABLE "mail"."mail_servers"') for sql in executed)
        assert backend.introspector.cleared


class TestNoDeletedLayers:
    """The repository references no layer, symbol or renderer it no longer has."""

    def test_no_source_or_test_mentions_the_deleted_layers(self) -> None:
        offenders: list[str] = []
        for directory in (ROOT / "src", ROOT / "tests"):
            for path in sorted(directory.rglob("*.py")):
                text = path.read_text(encoding="utf-8")
                offenders.extend(
                    f"{path.relative_to(ROOT)}: {needle}" for needle in FORBIDDEN if needle in text
                )
        assert not offenders, offenders
