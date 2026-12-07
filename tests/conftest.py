from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = Path(os.environ.get("MARICO_WORKBOOK", ROOT / "Marico_Synthetic_Data.xlsx"))


@pytest.fixture(scope="session")
def workbook_path() -> Path:
    if not WORKBOOK.is_file():
        pytest.skip(f"workbook not found at {WORKBOOK}")
    return WORKBOOK


@pytest.fixture(scope="session")
def imported_db(tmp_path_factory, workbook_path) -> Path:
    """A database imported once per session. Tests must not mutate it."""
    from app.data.importer import import_workbook

    db = tmp_path_factory.mktemp("db") / "marico.db"
    import_workbook(workbook_path, db)
    return db


@pytest.fixture
def mutated_workbook(tmp_path, workbook_path) -> Callable[[Callable], Path]:
    """Return a factory that saves a modified copy of the workbook and returns its path."""

    def make(mutate: Callable) -> Path:
        wb = load_workbook(workbook_path)
        mutate(wb)
        out = tmp_path / "mutated.xlsx"
        wb.save(out)
        return out

    return make


def set_cell(wb, sheet: str, column: str, row_index: int, value) -> None:
    """Set a cell by header name; row_index 0 is the first data row."""
    ws = wb[sheet]
    header = [c.value for c in ws[1]]
    # Assign .value directly: ws.cell(..., value=None) silently ignores None.
    ws.cell(row=row_index + 2, column=header.index(column) + 1).value = value


@pytest.fixture
def db_conn(tmp_path, imported_db):
    """A fresh, writable copy of the imported database for one test."""
    from app.storage.db import connect

    db = tmp_path / "test.db"
    db.write_bytes(imported_db.read_bytes())
    conn = connect(db)
    yield conn
    conn.close()


@pytest.fixture
def clock():
    from app.clock import SimClock

    return SimClock()


def contact_of(conn, retailer_id: str) -> str:
    return conn.execute("SELECT contact_id FROM retailers WHERE retailer_id = ?",
                        (retailer_id,)).fetchone()[0]
