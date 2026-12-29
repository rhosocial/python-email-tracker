# tests/storage/test_models_schema.py

"""The mail tables are ActiveRecord models, and their DDL comes from them.

No database and no driver: each model's declaration is derived into DDL on a
PostgreSQL dialect and rendered inside a ``RenderDialect`` block.  The tests
assert the facts a deployment depends on -- the table set, the column names,
the primary keys, the foreign keys, the JSONB preparation, the partial unique
index and the database-assigned surrogate key -- and that there is exactly one
definition of each table.
"""

from __future__ import annotations

import pytest
from rhosocial.activerecord.backend.expression.bases.bases import RenderDialect
from rhosocial.activerecord.backend.expression.types import JsonBType
from rhosocial.activerecord.backend.impl.postgres.dialect import PostgresDialect
from rhosocial.activerecord.backend.type_adapter import JSONAdapter
from rhosocial.activerecord.base.derivation import _TableDeriver

from rhosocial.email_tracker.storage import schema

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


@pytest.fixture()
def dialect() -> PostgresDialect:
    """A PostgreSQL dialect with a version, as a connected backend has."""
    return PostgresDialect(version=(18, 0, 0))


def plan_sql(model: type, dialect: PostgresDialect) -> list[str]:
    """The model's CREATE TABLE chain, rendered but not executed."""
    with RenderDialect(dialect):
        plan = _TableDeriver(model, dialect).create_plan(if_not_exists=True)
        return [statement.to_sql()[0] for statement in plan.statements]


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

    def test_surrogate_key_is_database_assigned(self, dialect: PostgresDialect) -> None:
        assert "BIGSERIAL" in plan_sql(schema.MailMessageHistory, dialect)[0]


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
        for model, field in (
            (schema.MailServer, "config_json"),
            (schema.MailMessage, "flags"),
            (schema.MailOutbox, "to_addrs"),
            (schema.MailCapabilitySnapshot, "supported"),
        ):
            adapters = model.__field_adapters__.get(field) or []
            assert any(isinstance(adapter, JSONAdapter) for adapter, _target in adapters)
            sql_type = model.column_data_type(field)
            assert isinstance(sql_type.data_type, JsonBType)


class TestDerivedDdl:
    def test_accounts_table(self, dialect: PostgresDialect) -> None:
        sql = plan_sql(schema.MailAccount, dialect)
        assert 'CREATE TABLE IF NOT EXISTS "mail_accounts"' in sql[0]
        assert '"id" UUID PRIMARY KEY' in sql[0]
        assert "\"display_name\" TEXT DEFAULT '' NOT NULL" in sql[0]
        assert "\"status\" TEXT DEFAULT 'active' NOT NULL" in sql[0]
        assert any('CREATE INDEX IF NOT EXISTS "idx_mail_accounts_owner"' in item for item in sql)

    def test_servers_table_references_accounts(self, dialect: PostgresDialect) -> None:
        sql = plan_sql(schema.MailServer, dialect)
        assert 'REFERENCES "mail_accounts"("id") ON DELETE CASCADE' in sql[0]
        assert "\"config_json\" JSONB DEFAULT '{}' NOT NULL" in sql[0]

    def test_outbox_idempotency_index_is_unique_and_partial(self, dialect: PostgresDialect) -> None:
        sql = plan_sql(schema.MailOutbox, dialect)
        assert any("CREATE UNIQUE INDEX IF NOT EXISTS" in item for item in sql)
        assert '("owner_key", "idempotency_key")' in " ".join(sql)
        assert 'WHERE "idempotency_key" IS NOT NULL' in " ".join(sql)

    def test_history_key_is_bigserial(self, dialect: PostgresDialect) -> None:
        sql = plan_sql(schema.MailMessageHistory, dialect)
        assert '"id" BIGSERIAL PRIMARY KEY' in sql[0]

    def test_sync_state_has_a_composite_primary_key(self, dialect: PostgresDialect) -> None:
        sql = plan_sql(schema.MailSyncState, dialect)
        assert 'PRIMARY KEY ("server_id", "mailbox")' in sql[0]

    def test_every_model_derives_a_renderable_plan(self, dialect: PostgresDialect) -> None:
        for model in schema.MAIL_MODELS:
            sql = plan_sql(model, dialect)
            assert sql, model.table_name()
            assert model.table_name() in sql[0]
            assert all(statement.strip() for statement in sql)
