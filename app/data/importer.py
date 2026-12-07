"""Import the synthetic workbook into a fresh SQLite database, reproducibly.

The import is all-or-nothing: every row is parsed and validated first; the database is
built in a temporary file and moved into place only if everything succeeds.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from app.data.workbook import (
    Workbook,
    WorkbookError,
    parse_window,
    parse_yes_no,
    read_workbook,
    split_list,
    to_date,
    to_int,
    to_paise,
)
from app.storage.db import SCHEMA_VERSION, connect, create_schema

IMPORTER_VERSION = "1"


@dataclass(frozen=True)
class ImportSummary:
    db_path: Path
    source_sha256: str
    snapshot_date: date
    counts: dict[str, int]


def _require_text(row: dict, col: str, where: str, problems: list[str]) -> str | None:
    value = row.get(col)
    if value is None or (isinstance(value, str) and not value):
        problems.append(f"{where}: {col} is empty")
        return None
    return str(value)


def _duplicates(values: list) -> list:
    return sorted(v for v, n in Counter(values).items() if n > 1)


def build_records(wb: Workbook) -> dict[str, list[tuple]]:
    """Parse and validate every sheet. Raises WorkbookError listing all problems."""
    p: list[str] = []

    # ---- products
    products = []
    for i, r in enumerate(wb.rows("Product_Master"), start=2):
        w = f"Product_Master row {i}"
        products.append((
            _require_text(r, "SKU_ID", w, p),
            _require_text(r, "Brand", w, p),
            _require_text(r, "Product_Name", w, p),
            _require_text(r, "Pack_Size", w, p),
            _require_text(r, "Category", w, p),
            to_paise(r["MRP_INR"], where=f"{w} MRP_INR", problems=p),
            to_paise(r["Distributor_Billing_Price_INR"], where=f"{w} billing price", problems=p),
            _require_text(r, "Selling_Unit", w, p),
            to_int(r["MOQ_Units"], where=f"{w} MOQ_Units", problems=p, minimum=1),
        ))
    sku_ids = [row[0] for row in products]
    for dup in _duplicates(sku_ids):
        p.append(f"Product_Master: duplicate SKU_ID {dup}")
    sku_set = set(sku_ids)

    # ---- retailers
    retailers = []
    for i, r in enumerate(wb.rows("Retailer_Master"), start=2):
        w = f"Retailer_Master row {i}"
        retailers.append((
            _require_text(r, "Retailer_ID", w, p),
            _require_text(r, "Retailer_Name", w, p),
            _require_text(r, "City", w, p),
            _require_text(r, "State", w, p),
            _require_text(r, "Preferred_Language", w, p),
            _require_text(r, "Outlet_Type", w, p),
            _require_text(r, "Retailer_Segment", w, p),
            _require_text(r, "Distributor_ID", w, p),
            _require_text(r, "Synthetic_Contact_ID", w, p),
            to_paise(r["Estimated_Monthly_Sales_INR"], where=f"{w} monthly sales", problems=p,
                     allow_zero=True),
        ))
    retailer_ids = [row[0] for row in retailers]
    for dup in _duplicates(retailer_ids):
        p.append(f"Retailer_Master: duplicate Retailer_ID {dup}")
    for dup in _duplicates([row[8] for row in retailers]):
        p.append(f"Retailer_Master: duplicate Synthetic_Contact_ID {dup}")
    retailer_set = set(retailer_ids)
    retailer_language = {row[0]: row[4] for row in retailers}

    # ---- inventory
    inventory = []
    for i, r in enumerate(wb.rows("Distributor_Inventory"), start=2):
        w = f"Distributor_Inventory row {i}"
        units = to_int(r["Available_Stock_Units"], where=f"{w} stock", problems=p, minimum=0)
        as_of = to_date(r["Last_Updated"], where=f"{w} Last_Updated", problems=p)
        sku = _require_text(r, "SKU_ID", w, p)
        if sku is not None and sku not in sku_set:
            p.append(f"{w}: unknown SKU_ID {sku}")
        inventory.append((
            _require_text(r, "Distributor_ID", w, p), sku, units, units,
            _require_text(r, "Stock_Status", w, p), as_of.isoformat() if as_of else None,
        ))
    for dup in _duplicates([(row[0], row[1]) for row in inventory]):
        p.append(f"Distributor_Inventory: duplicate distributor-SKU {dup}")

    distributor_set = {row[7] for row in retailers if row[7]} | {row[0] for row in inventory if row[0]}
    inventory_distributors = {row[0] for row in inventory}
    for row in retailers:
        if row[7] and row[7] not in inventory_distributors:
            p.append(f"Retailer {row[0]}: distributor {row[7]} has no inventory rows")

    # ---- purchase history
    history = []
    anchors: Counter = Counter()
    for i, r in enumerate(wb.rows("Purchase_History"), start=2):
        w = f"Purchase_History row {i}"
        rid = _require_text(r, "Retailer_ID", w, p)
        sku = _require_text(r, "SKU_ID", w, p)
        if rid is not None and rid not in retailer_set:
            p.append(f"{w}: unknown Retailer_ID {rid}")
        if sku is not None and sku not in sku_set:
            p.append(f"{w}: unknown SKU_ID {sku}")
        order_date = to_date(r["Order_Date"], where=f"{w} Order_Date", problems=p)
        days = to_int(r["Days_Since_Last_Order"], where=f"{w} days since", problems=p, minimum=0)
        if order_date is not None and days is not None:
            anchors[order_date + timedelta(days=days)] += 1
        history.append((
            _require_text(r, "Transaction_ID", w, p), rid, sku,
            order_date.isoformat() if order_date else None,
            to_int(r["Last_Order_Quantity_Units"], where=f"{w} last qty", problems=p, minimum=0),
            to_int(r["Previous_Order_Quantity_Units"], where=f"{w} previous qty", problems=p, minimum=0),
            to_int(r["Average_Monthly_Quantity_Units"], where=f"{w} monthly qty", problems=p, minimum=0),
            days,
        ))
    for dup in _duplicates([row[0] for row in history]):
        p.append(f"Purchase_History: duplicate Transaction_ID {dup}")
    for dup in _duplicates([(row[1], row[2]) for row in history]):
        p.append(f"Purchase_History: duplicate retailer-SKU summary {dup}")
    if not history:
        p.append("Purchase_History: no rows; cannot establish the snapshot date")
    elif len(anchors) > 1:
        p.append(f"Purchase_History: Order_Date + Days_Since_Last_Order does not resolve to one "
                 f"snapshot date: {dict(sorted(anchors.items()))}")

    # ---- preferences
    preferences = []
    brand_prefs = []
    for i, r in enumerate(wb.rows("Retailer_Preferences"), start=2):
        w = f"Retailer_Preferences row {i}"
        rid = _require_text(r, "Retailer_ID", w, p)
        if rid is not None and rid not in retailer_set:
            p.append(f"{w}: unknown Retailer_ID {rid}")
        lang = _require_text(r, "Preferred_Language", w, p)
        if rid in retailer_language and lang != retailer_language[rid]:
            p.append(f"{w}: language {lang!r} disagrees with Retailer_Master "
                     f"{retailer_language[rid]!r}")
        window = parse_window(r["Preferred_Calling_Window"], where=f"{w} window", problems=p)
        dnc = parse_yes_no(r["Do_Not_Call_Flag"], where=f"{w} Do_Not_Call_Flag", problems=p)
        preferences.append((
            rid,
            window[0] if window else None,
            window[1] if window else None,
            to_int(r["Purchase_Frequency_Days"], where=f"{w} frequency", problems=p, minimum=1),
            to_paise(r["Typical_Order_Value_INR"], where=f"{w} typical order value", problems=p,
                     allow_zero=True),
            _require_text(r, "Cross_Sell_Opportunity", w, p),
            None if dnc is None else int(dnc),
            None if dnc is None else int(dnc),
        ))
        for rank, brand in enumerate(split_list(r["Preferred_Brands"]), start=1):
            brand_prefs.append((rid, brand, rank))
    pref_ids = [row[0] for row in preferences]
    for dup in _duplicates(pref_ids):
        p.append(f"Retailer_Preferences: duplicate Retailer_ID {dup}")
    for missing in sorted(retailer_set - set(pref_ids)):
        p.append(f"Retailer {missing}: no Retailer_Preferences row")
    for dup in _duplicates([(row[0], row[1]) for row in brand_prefs]):
        p.append(f"Retailer_Preferences: duplicate brand preference {dup}")

    # ---- scenarios
    scenarios = []
    for i, r in enumerate(wb.rows("Call_Scenarios"), start=2):
        w = f"Call_Scenarios row {i}"
        scenarios.append(tuple(
            _require_text(r, col, w, p)
            for col in ("Scenario_ID", "Scenario_Name", "Retailer_Statement_or_Setup",
                        "Expected_Agent_Behaviour", "Pass_Criteria")
        ))
    for dup in _duplicates([row[0] for row in scenarios]):
        p.append(f"Call_Scenarios: duplicate Scenario_ID {dup}")

    if p:
        raise WorkbookError(p)

    (snapshot,) = anchors.keys()
    return {
        "distributors": [(d,) for d in sorted(distributor_set)],
        "retailers": retailers,
        "products": products,
        "purchase_history": history,
        "distributor_inventory": inventory,
        "retailer_preferences": preferences,
        "retailer_brand_preferences": brand_prefs,
        "call_scenarios": scenarios,
        "_snapshot": [(snapshot,)],
    }


_INSERTS = {
    "distributors": "INSERT INTO distributors VALUES (?)",
    "retailers": "INSERT INTO retailers VALUES (?,?,?,?,?,?,?,?,?,?)",
    "products": "INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?)",
    "purchase_history": "INSERT INTO purchase_history VALUES (?,?,?,?,?,?,?,?)",
    "distributor_inventory": "INSERT INTO distributor_inventory VALUES (?,?,?,?,?,?)",
    "retailer_preferences": "INSERT INTO retailer_preferences VALUES (?,?,?,?,?,?,?,?)",
    "retailer_brand_preferences": "INSERT INTO retailer_brand_preferences VALUES (?,?,?)",
    "call_scenarios": "INSERT INTO call_scenarios VALUES (?,?,?,?,?)",
}


def import_workbook(workbook_path: str | Path, db_path: str | Path) -> ImportSummary:
    """Validate the workbook and (re)build the database at ``db_path`` atomically."""
    wb = read_workbook(workbook_path)
    records = build_records(wb)
    snapshot: date = records["_snapshot"][0][0]

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=db_path.name + ".", suffix=".tmp", dir=db_path.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        conn = connect(tmp_path)
        try:
            create_schema(conn)
            conn.execute("BEGIN")
            for table, sql in _INSERTS.items():
                conn.executemany(sql, records[table])
            conn.executemany("INSERT INTO meta VALUES (?, ?)", [
                ("schema_version", SCHEMA_VERSION),
                ("importer_version", IMPORTER_VERSION),
                ("source_file", wb.path.name),
                ("source_sha256", wb.sha256),
                ("snapshot_date", snapshot.isoformat()),
            ])
            conn.execute("COMMIT")
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise sqlite3.IntegrityError(f"foreign key violations: {violations[:5]}")
            counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _INSERTS}
        finally:
            conn.close()
        os.replace(tmp_path, db_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return ImportSummary(db_path=db_path, source_sha256=wb.sha256, snapshot_date=snapshot,
                         counts=counts)
