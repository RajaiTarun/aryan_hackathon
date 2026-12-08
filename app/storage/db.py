"""SQLite connection helpers. Foreign keys are always enforced."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

SCHEMA_VERSION = "7"


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a connection with foreign keys on and rows addressable by column name.

    ``isolation_level=None`` puts the connection in autocommit mode so callers control
    transactions explicitly (``BEGIN IMMEDIATE`` ... ``COMMIT``) for order commits.
    """
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def schema_sql() -> str:
    return resources.files("app.storage").joinpath("schema.sql").read_text(encoding="utf-8")


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(schema_sql())


class transaction:
    """``with transaction(conn):`` runs BEGIN IMMEDIATE ... COMMIT, rolling back on error.

    IMMEDIATE takes the write lock up front so stock checks and decrements cannot interleave
    with another writer.
    """

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def __enter__(self) -> sqlite3.Connection:
        self._conn.execute("BEGIN IMMEDIATE")
        return self._conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False
