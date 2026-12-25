# tests/adapters/conftest.py

"""Fixtures shared by the adapter tests: one real, throwaway identity database."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest_asyncio

from tests.adapters.identity_support import IdentityEnvironment


@pytest_asyncio.fixture
async def identity(tmp_path: Path) -> AsyncIterator[IdentityEnvironment]:
    """The ``local`` identity tables on one SQLite file, provisioned and empty."""
    environment = await IdentityEnvironment.prepare(tmp_path)
    try:
        yield environment
    finally:
        await environment.close()
