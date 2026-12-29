# src/rhosocial/email_tracker/adapters/cli/main.py

"""CLI entry point (ops convenience).

Commands are intentionally limited to ops/setup tasks. Mail access is primarily
through MCP/Web/REST.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any


class DatabaseInitializer:
    """``init-db``: create the mail schema and tables through the models' plan.

    The tables are the ActiveRecord models in
    :mod:`rhosocial.email_tracker.storage.schema`; their declarations are derived
    into DDL by the framework and applied on one pooled backend -- the same
    path a test or any other process provisions a database with.  Nothing here
    spells a statement, and the pool is opened only for the duration of the
    command, so an operator's one-off run leaves no process holding connections.
    """

    def __init__(self, database: Any) -> None:
        self.database = database

    @classmethod
    def from_settings(cls, settings: Any) -> DatabaseInitializer:
        """The initializer for the database block a settings object carries."""
        if settings.identity_db is None:
            raise SystemExit("DB config missing (RHOSOCIAL_MAIL_DB_*)")
        return cls(settings.identity_db)

    async def run(self) -> tuple[str, ...]:
        """Apply the plan; return the SQL the framework rendered and executed."""
        from rhosocial.email_tracker.adapters.mcp.database import MailDatabasePool
        from rhosocial.email_tracker.storage.schema import MailSchema

        pool = MailDatabasePool.build(self.database)
        try:
            async with pool.connection() as backend:
                return await MailSchema.apply(backend)
        finally:
            await pool.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rhosocial-email-tracker")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("serve-mcp", help="Run MCP server (same as rhosocial-email-tracker-mcp)")
    sub.add_parser("show-config", help="Show non-secret config keys")
    sub.add_parser("init-db", help="Create mail schema/tables (fresh DB)")
    p_probe = sub.add_parser("probe-provider", help="Show built-in provider metadata")
    p_probe.add_argument("provider_id")

    args = parser.parse_args(argv)
    if args.command == "serve-mcp":
        from rhosocial.email_tracker.adapters.mcp.server import main as mcp_main

        mcp_main()
        return 0
    if args.command == "show-config":
        keys = [
            "RHOSOCIAL_MAIL_IDENTITY_SYSTEM",
            "RHOSOCIAL_MAIL_PUBLIC_URL",
            "RHOSOCIAL_MAIL_DB_HOST",
            "RHOSOCIAL_MAIL_DB_NAME",
            "RHOSOCIAL_MAIL_DB_SCHEMA",
            "RHOSOCIAL_MAIL_IDENTITY_OAUTH_ISSUER",
        ]
        print(json.dumps({"keys": keys}, indent=2))
        return 0
    if args.command == "init-db":
        from rhosocial.email_tracker.adapters.mcp.config import MailServerSettings

        settings = MailServerSettings.from_env()
        initializer = DatabaseInitializer.from_settings(settings)
        statements = asyncio.run(initializer.run())
        print(
            json.dumps(
                {
                    "ok": True,
                    "schema": initializer.database.schema_name,
                    "statements": len(statements),
                }
            )
        )
        return 0
    if args.command == "probe-provider":
        from rhosocial.email_tracker.providers.registry import ProviderRegistry

        item = ProviderRegistry.get(args.provider_id)
        if item is None:
            print(json.dumps({"error": "unknown_provider", "provider_id": args.provider_id}))
            return 2
        print(
            json.dumps(
                {
                    "id": item.id,
                    "name": item.name,
                    "region": item.region,
                    "protocols": item.protocols,
                    "auth_modes": item.auth_modes,
                    "notes": item.notes,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
