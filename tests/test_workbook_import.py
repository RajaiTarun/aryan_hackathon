"""Step 1: workbook validation, profile assertions and reproducible SQLite import."""

from __future__ import annotations

import sqlite3

import pytest

from app.data.importer import import_workbook
from app.data.profile import profile
from app.data.workbook import WorkbookError, read_workbook
from app.storage.db import connect
from tests.conftest import set_cell


# --------------------------------------------------------------------------- profile


def test_profile_all_checks_pass(workbook_path):
    checks = profile(read_workbook(workbook_path))
    failed = [c for c in checks if not c.ok]
    assert not failed, "\n".join(f"{c.name}: expected {c.expected!r}, got {c.actual!r}" for c in failed)
    assert len(checks) >= 40


def test_profile_detects_changed_stock(mutated_workbook):
    # First out-of-stock row given stock without updating its status.
    def mutate(wb):
        ws = wb["Distributor_Inventory"]
        for row in ws.iter_rows(min_row=2):
            if row[3].value == "Out of stock":
                row[2].value = 5
                return

    checks = {c.name: c for c in profile(read_workbook(mutated_workbook(mutate)))}
    assert not checks["out-of-stock rows with zero units"].ok


# --------------------------------------------------------------------------- import


def test_import_counts_and_meta(imported_db):
    conn = connect(imported_db)
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in (
        "retailers", "products", "purchase_history", "distributor_inventory",
        "retailer_preferences", "call_scenarios", "distributors")}
    assert counts == {"retailers": 100, "products": 20, "purchase_history": 1000,
                      "distributor_inventory": 200, "retailer_preferences": 100,
                      "call_scenarios": 19, "distributors": 10}
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    assert meta["snapshot_date"] == "2026-11-20"
    assert len(meta["source_sha256"]) == 64
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_money_is_integer_paise(imported_db):
    conn = connect(imported_db)
    row = conn.execute("SELECT mrp_paise, billing_price_paise FROM products WHERE sku_id='P001'").fetchone()
    assert (row["mrp_paise"], row["billing_price_paise"]) == (22000, 17600)
    types = conn.execute(
        "SELECT DISTINCT typeof(billing_price_paise) FROM products "
        "UNION SELECT DISTINCT typeof(typical_order_value_paise) FROM retailer_preferences").fetchall()
    assert {t[0] for t in types} == {"integer"}


def test_windows_dnc_and_brands_parsed(imported_db):
    conn = connect(imported_db)
    r001 = conn.execute("SELECT * FROM retailer_preferences WHERE retailer_id='R001'").fetchone()
    assert (r001["window_start_min"], r001["window_end_min"]) == (15 * 60, 17 * 60)
    assert r001["do_not_call"] == r001["source_do_not_call"] == 1
    brands = [r[0] for r in conn.execute(
        "SELECT brand FROM retailer_brand_preferences WHERE retailer_id='R001' ORDER BY rank")]
    assert brands == ["Set Wet", "Nihar", "Saffola"]


def test_inventory_source_and_available_start_equal(imported_db):
    conn = connect(imported_db)
    assert conn.execute(
        "SELECT COUNT(*) FROM distributor_inventory WHERE source_units != available_units"
    ).fetchone()[0] == 0
    row = conn.execute(
        "SELECT available_units FROM distributor_inventory WHERE distributor_id='D006' AND sku_id='P001'"
    ).fetchone()
    assert row[0] == 0  # demo fixture R059: P001 out of stock at D006


def test_schema_constraints_enforced(imported_db, tmp_path):
    db = tmp_path / "copy.db"
    db.write_bytes(imported_db.read_bytes())
    conn = connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE distributor_inventory SET available_units = -1 "
                     "WHERE distributor_id='D001' AND sku_id='P001'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO purchase_history VALUES ('TX','R001','P999','2026-11-01',1,1,1,1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE retailer_preferences SET do_not_call = 2 WHERE retailer_id='R001'")


def test_reimport_is_reproducible_and_resets_state(workbook_path, tmp_path):
    db = tmp_path / "marico.db"
    import_workbook(workbook_path, db)
    conn = connect(db)
    first = list(conn.iterdump())
    conn.execute("UPDATE distributor_inventory SET available_units = 0")
    conn.close()

    import_workbook(workbook_path, db)
    conn = connect(db)
    assert list(conn.iterdump()) == first
    conn.close()


# --------------------------------------------------------------------------- validation failures


@pytest.mark.parametrize(
    ("mutate", "expected_fragment"),
    [
        (lambda wb: set_cell(wb, "Product_Master", "SKU_ID", 1, "P001"), "duplicate SKU_ID P001"),
        (lambda wb: set_cell(wb, "Purchase_History", "SKU_ID", 0, "P999"), "unknown SKU_ID P999"),
        (lambda wb: set_cell(wb, "Retailer_Preferences", "Preferred_Calling_Window", 0, "17:00-15:00"),
         "window end must be after start"),
        (lambda wb: set_cell(wb, "Retailer_Preferences", "Do_Not_Call_Flag", 0, "Maybe"), "expected Yes/No"),
        (lambda wb: set_cell(wb, "Retailer_Preferences", "Preferred_Language", 0, "Tamil"),
         "disagrees with Retailer_Master"),
        (lambda wb: set_cell(wb, "Purchase_History", "Days_Since_Last_Order", 0, 1), "one snapshot date"),
        (lambda wb: set_cell(wb, "Product_Master", "Distributor_Billing_Price_INR", 0, -5),
         "must be positive"),
        (lambda wb: set_cell(wb, "Product_Master", "MOQ_Units", 0, 0), "below minimum 1"),
        (lambda wb: set_cell(wb, "Retailer_Master", "Synthetic_Contact_ID", 1, "TEST-0001"),
         "duplicate Synthetic_Contact_ID"),
        (lambda wb: set_cell(wb, "Product_Master", "Brand", 0, None), "Brand is empty"),
    ],
    ids=["dup-sku", "unknown-sku", "bad-window", "bad-dnc", "lang-mismatch", "anchor-drift",
         "negative-price", "zero-moq", "dup-contact", "empty-field"],
)
def test_invalid_workbook_rejected(mutated_workbook, tmp_path, mutate, expected_fragment):
    path = mutated_workbook(mutate)
    with pytest.raises(WorkbookError) as exc:
        import_workbook(path, tmp_path / "out.db")
    assert any(expected_fragment in p for p in exc.value.problems), exc.value.problems
    assert not (tmp_path / "out.db").exists()


def test_header_drift_rejected(mutated_workbook):
    path = mutated_workbook(lambda wb: wb["Product_Master"].cell(row=1, column=7, value="Price"))
    with pytest.raises(WorkbookError, match="Product_Master: header"):
        read_workbook(path)


def test_missing_sheet_rejected(mutated_workbook):
    path = mutated_workbook(lambda wb: wb.remove(wb["Call_Scenarios"]))
    with pytest.raises(WorkbookError, match="missing sheet 'Call_Scenarios'"):
        read_workbook(path)


def test_empty_history_rejected(mutated_workbook, tmp_path):
    def mutate(wb):
        ws = wb["Purchase_History"]
        ws.delete_rows(2, ws.max_row)

    with pytest.raises(WorkbookError) as exc:
        import_workbook(mutated_workbook(mutate), tmp_path / "out.db")
    assert any("cannot establish the snapshot date" in p for p in exc.value.problems)


def test_failed_import_keeps_existing_database(workbook_path, mutated_workbook, tmp_path):
    db = tmp_path / "marico.db"
    import_workbook(workbook_path, db)
    before = db.read_bytes()
    bad = mutated_workbook(lambda wb: set_cell(wb, "Purchase_History", "SKU_ID", 0, "P999"))
    with pytest.raises(WorkbookError):
        import_workbook(bad, db)
    assert db.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))
