# src/rhosocial/email_tracker/storage/schema.py

"""DDL for email-tracker schema (PostgreSQL).

Tables are designed to live in the configured schema (default: mail).
"""

from __future__ import annotations

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_accounts (
        id UUID PRIMARY KEY,
        owner_key TEXT NOT NULL,
        address TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_accounts_owner ON {schema}.mail_accounts(owner_key)",
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_servers (
        id UUID PRIMARY KEY,
        account_id UUID NOT NULL REFERENCES {schema}.mail_accounts(id) ON DELETE CASCADE,
        owner_key TEXT NOT NULL,
        role TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        host TEXT NOT NULL,
        port INTEGER NOT NULL,
        username TEXT NOT NULL,
        credential_ref TEXT NOT NULL,
        tls_mode TEXT NOT NULL DEFAULT 'starttls',
        auth_mode TEXT NOT NULL DEFAULT 'app_password',
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        status TEXT NOT NULL DEFAULT 'active',
        detached_at TIMESTAMPTZ,
        config_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_servers_owner ON {schema}.mail_servers(owner_key)",
    "CREATE INDEX IF NOT EXISTS idx_mail_servers_account ON {schema}.mail_servers(account_id)",
    "CREATE INDEX IF NOT EXISTS idx_mail_servers_lookup ON {schema}.mail_servers(owner_key, account_id, role, host, username)",
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_capability_snapshots (
        server_id UUID PRIMARY KEY REFERENCES {schema}.mail_servers(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        declared JSONB NOT NULL DEFAULT '[]'::jsonb,
        supported JSONB NOT NULL DEFAULT '[]'::jsonb,
        unsupported JSONB NOT NULL DEFAULT '[]'::jsonb,
        probed_at TIMESTAMPTZ,
        error TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_messages (
        id UUID PRIMARY KEY,
        owner_key TEXT NOT NULL,
        account_id UUID,
        server_id UUID,
        source_detached BOOLEAN NOT NULL DEFAULT FALSE,
        mailbox TEXT NOT NULL DEFAULT 'INBOX',
        remote_uid TEXT,
        uidvalidity TEXT,
        uidl TEXT,
        message_id TEXT,
        subject TEXT NOT NULL DEFAULT '',
        sender TEXT,
        internal_date TIMESTAMPTZ,
        sent_at TIMESTAMPTZ,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        flags JSONB NOT NULL DEFAULT '[]'::jsonb,
        snippet TEXT NOT NULL DEFAULT '',
        body_text TEXT,
        body_html TEXT,
        raw_ref TEXT,
        sensitive BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_messages_owner ON {schema}.mail_messages(owner_key)",
    "CREATE INDEX IF NOT EXISTS idx_mail_messages_account ON {schema}.mail_messages(account_id)",
    "CREATE INDEX IF NOT EXISTS idx_mail_messages_msgid ON {schema}.mail_messages(message_id)",
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_message_history (
        id BIGSERIAL PRIMARY KEY,
        message_id UUID NOT NULL,
        owner_key TEXT NOT NULL,
        event_type TEXT NOT NULL,
        detail_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_outbox (
        id UUID PRIMARY KEY,
        owner_key TEXT NOT NULL,
        account_id UUID,
        to_addrs JSONB NOT NULL DEFAULT '[]'::jsonb,
        cc_addrs JSONB NOT NULL DEFAULT '[]'::jsonb,
        bcc_addrs JSONB NOT NULL DEFAULT '[]'::jsonb,
        subject TEXT NOT NULL DEFAULT '',
        text_body TEXT NOT NULL DEFAULT '',
        html_body TEXT,
        status TEXT NOT NULL DEFAULT 'draft',
        idempotency_key TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        sent_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_outbox_owner ON {schema}.mail_outbox(owner_key)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_mail_outbox_idempotency ON {schema}.mail_outbox(owner_key, idempotency_key) WHERE idempotency_key IS NOT NULL",
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_delegations (
        ticket_hash TEXT PRIMARY KEY,
        owner_key TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        resource_id TEXT NOT NULL,
        action TEXT NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_accessed_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_delegations_owner ON {schema}.mail_delegations(owner_key)",
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_sync_state (
        server_id UUID NOT NULL,
        mailbox TEXT NOT NULL,
        owner_key TEXT NOT NULL,
        uidvalidity TEXT,
        last_uid TEXT,
        modseq TEXT,
        uidl_hash TEXT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (server_id, mailbox)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS {schema}.mail_credentials (
        id UUID PRIMARY KEY,
        owner_key TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        secret TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_credentials_owner ON {schema}.mail_credentials(owner_key)",
)


def render_ddl(schema: str = "mail") -> list[str]:
    """Render DDL statements for a schema."""
    return [stmt.format(schema=schema).strip() for stmt in DDL_STATEMENTS]

