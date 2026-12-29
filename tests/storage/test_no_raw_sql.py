# tests/storage/test_no_raw_sql.py

"""The application layers hold no driver connection and no SQL text.

Rows are written through ActiveRecord models and their query API; the backend,
not the application, owns the driver and the spelling.  These guards fail the
build if that boundary erodes: no module of the package imports the PostgreSQL
driver, opens a cursor, spells a statement, or reaches for a raw-SQL node.
"""

from __future__ import annotations

from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "rhosocial" / "email_tracker"

#: The driver belongs to the backend package; the application never names it.
DRIVER_IMPORTS = ("import psycopg", "from psycopg")

#: A connection-driven cursor execute is a raw statement, whoever calls it.
RAW_EXECUTES = ("conn.execute(", "cur.execute(", "cursor.execute(")

#: The raw-string expression nodes, and the statement text they would carry.
RAW_NODES = ("RawSQL(", "RawSQLPredicate(", "SELECT ", "INSERT INTO ", "DELETE FROM ")


def sources() -> list[Path]:
    """Every module of the application package."""
    return sorted(PACKAGE.rglob("*.py"))


def storage_sources() -> list[Path]:
    """The storage layer, where a driver placeholder would mean a raw statement."""
    return sorted((PACKAGE / "storage").rglob("*.py"))


@pytest.mark.parametrize("path", sources(), ids=lambda path: path.name)
def test_no_driver_import(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for needle in DRIVER_IMPORTS:
        assert needle not in text, f"{path} imports the driver directly"


@pytest.mark.parametrize("path", sources(), ids=lambda path: path.name)
def test_no_raw_execute(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for needle in RAW_EXECUTES:
        assert needle not in text, f"{path} executes raw SQL on a connection"


@pytest.mark.parametrize("path", sources(), ids=lambda path: path.name)
def test_no_raw_statement_nodes_or_text(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for needle in RAW_NODES:
        assert needle not in text, f"{path} spells SQL: {needle!r}"


@pytest.mark.parametrize("path", storage_sources(), ids=lambda path: path.name)
def test_no_driver_placeholders_in_python_source(path: Path) -> None:
    """A ``%s`` in application code means a hand-written statement."""
    text = path.read_text(encoding="utf-8")
    assert "%s" not in text, f"{path} carries a driver placeholder"
