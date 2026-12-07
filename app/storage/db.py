"""SQLite connection helpers. Foreign keys are always enforced."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

SCHEMA_VERSION = "2"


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
