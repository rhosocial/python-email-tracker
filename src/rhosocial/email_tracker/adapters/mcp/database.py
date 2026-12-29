# src/rhosocial/email_tracker/adapters/mcp/database.py

"""The deployment's connection source for the mail tables.

This is the one place that turns the ``<BRAND>_MAIL_DB_*`` block into a
framework connection pool: an :class:`AsyncBackendPool` whose factory builds a
PostgreSQL backend from the block's own connection configuration.  The pool is
the framework's, not a wrapper around it -- models call their queries inside
``pool.connection()`` / ``pool.transaction()`` and the framework publishes that
backend on its context variable, so every statement of one unit of work reuses
one connection.

Two adapter surfaces build the same pool from the same block: the ASGI
assembly holds one for the process lifetime, and ``init-db`` opens one for the
duration of its provisioning run.  Neither spells a DSN nor opens a driver
connection itself; the coordinates and the driver stay behind
:meth:`~rhosocial.email_tracker.adapters.mcp.config.MailDatabaseSettings.connection_config`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rhosocial.activerecord.connection.pool import AsyncBackendPool, PoolConfig

from rhosocial.email_tracker.adapters.mcp.config import MailDatabaseSettings

__all__ = ["MailDatabasePool"]


class MailDatabasePool:
    """Builds the ``AsyncBackendPool`` a mail deployment reads and writes through."""

    @classmethod
    def build(cls, settings: MailDatabaseSettings) -> AsyncBackendPool:
        """An unopened pool over the database block *settings* describes.

        The pool is created without warm-up: a process starts without touching
        the database, and the first query opens the connections it needs.  The
        bounds and the backend factory come from the same block, so a
        deployment has one statement of where its data lives.
        """
        return AsyncBackendPool(
            PoolConfig(
                min_size=settings.pool_min,
                max_size=settings.pool_max,
                backend_factory=cls.backend_factory(settings),
            )
        )

    @staticmethod
    def backend_factory(settings: MailDatabaseSettings) -> Callable[[], Any]:
        """A fresh PostgreSQL backend for one pooled connection."""
        from rhosocial.activerecord.backend.impl.postgres.backend import (
            AsyncPostgresBackend,
        )

        return lambda: AsyncPostgresBackend(connection_config=settings.connection_config())
