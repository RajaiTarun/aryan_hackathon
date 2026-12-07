"""Read the synthetic workbook into typed, validated rows.

This module is the only place that knows the workbook's sheet and column names.
It validates structure (headers, required values, types, keys, references) so the
importer can refuse a malformed file. Snapshot-specific facts (exact counts etc.)
are checked separately by ``app.data.profile``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

SHEETS: dict[str, list[str]] = {
    "Retailer_Master": [
        "Retailer_ID", "Retailer_Name", "City", "State", "Preferred_Language",
        "Outlet_Type", "Retailer_Segment", "Distributor_ID", "Synthetic_Contact_ID",
        "Estimated_Monthly_Sales_INR",
    ],
    "Product_Master": [
        "SKU_ID", "Brand", "Product_Name", "Pack_Size", "Category", "MRP_INR",
        "Distributor_Billing_Price_INR", "Selling_Unit", "MOQ_Units",
    ],
    "Purchase_History": [
        "Transaction_ID", "Retailer_ID", "SKU_ID", "Order_Date",
        "Last_Order_Quantity_Units", "Previous_Order_Quantity_Units",
        "Average_Monthly_Quantity_Units", "Days_Since_Last_Order",
    ],
    "Distributor_Inventory": [
        "Distributor_ID", "SKU_ID", "Available_Stock_Units", "Stock_Status", "Last_Updated",
    ],
    "Retailer_Preferences": [
        "Retailer_ID", "Preferred_Calling_Window", "Preferred_Language", "Preferred_Brands",
        "Purchase_Frequency_Days", "Typical_Order_Value_INR", "Cross_Sell_Opportunity",
        "Do_Not_Call_Flag",
    ],
    "Call_Scenarios": [
        "Scenario_ID", "Scenario_Name", "Retailer_Statement_or_Setup",
        "Expected_Agent_Behaviour", "Pass_Criteria",
    ],
}
README_SHEET = "README"


class WorkbookError(ValueError):
    """Raised when the workbook is structurally invalid. Carries every problem found."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        preview = "\n  - ".join(problems[:20])
        more = f"\n  ... and {len(problems) - 20} more" if len(problems) > 20 else ""
        super().__init__(f"Workbook validation failed ({len(problems)} problems):\n  - {preview}{more}")


@dataclass(frozen=True)
class Workbook:
    path: Path
    sha256: str
    readme: list[tuple[str, str]]
    sheets: dict[str, list[dict[str, Any]]] = field(repr=False)

    def rows(self, sheet: str) -> list[dict[str, Any]]:
        return self.sheets[sheet]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_workbook(path: str | Path) -> Workbook:
    """Load all known sheets as lists of dicts keyed by header. Validates headers only."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Workbook not found: {path}")

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        problems: list[str] = []
        sheets: dict[str, list[dict[str, Any]]] = {}
        for name, expected in SHEETS.items():
            if name not in wb.sheetnames:
                problems.append(f"missing sheet {name!r}")
                continue
            raw = list(wb[name].iter_rows(values_only=True))
            if not raw:
                problems.append(f"{name}: empty sheet")
                continue
            header = [(_clean(h) or "") for h in raw[0]]
            # Ignore trailing empty header cells that openpyxl may report.
            while header and header[-1] == "":
                header.pop()
            if header != expected:
                problems.append(f"{name}: header {header} != expected {expected}")
                continue
            rows = []
            for values in raw[1:]:
                values = list(values[: len(expected)]) + [None] * (len(expected) - len(values))
                if all(_clean(v) in (None, "") for v in values):
                    continue  # skip fully blank rows
                rows.append({col: _clean(v) for col, v in zip(expected, values)})
            sheets[name] = rows

        readme: list[tuple[str, str]] = []
        if README_SHEET in wb.sheetnames:
            for values in list(wb[README_SHEET].iter_rows(values_only=True))[1:]:
                key, val = (list(values) + [None, None])[:2]
                if key is not None:
                    readme.append((str(key).strip(), "" if val is None else str(val).strip()))
        if problems:
            raise WorkbookError(problems)
        return Workbook(path=path, sha256=file_sha256(path), readme=readme, sheets=sheets)
    finally:
        wb.close()


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value if value != "" else None
    return value


# --------------------------------------------------------------------------- parsing helpers


def to_int(value: Any, *, where: str, problems: list[str], minimum: int | None = None) -> int | None:
    if isinstance(value, bool) or value is None:
        problems.append(f"{where}: expected integer, got {value!r}")
        return None
    try:
        dec = Decimal(str(value))
    except InvalidOperation:
        problems.append(f"{where}: expected integer, got {value!r}")
        return None
    if dec != dec.to_integral_value():
        problems.append(f"{where}: expected whole number, got {value!r}")
        return None
    result = int(dec)
    if minimum is not None and result < minimum:
        problems.append(f"{where}: {result} is below minimum {minimum}")
        return None
    return result


def to_paise(value: Any, *, where: str, problems: list[str], allow_zero: bool = False) -> int | None:
    """Convert an INR amount to integer paise exactly (no float arithmetic)."""
    if isinstance(value, bool) or value is None:
        problems.append(f"{where}: expected INR amount, got {value!r}")
        return None
    try:
        dec = Decimal(str(value))
    except InvalidOperation:
        problems.append(f"{where}: expected INR amount, got {value!r}")
        return None
    paise = dec * 100
    if paise != paise.to_integral_value():
        problems.append(f"{where}: amount {value!r} has sub-paise precision")
        return None
    paise_int = int(paise)
    if paise_int < 0 or (paise_int == 0 and not allow_zero):
        problems.append(f"{where}: amount must be positive, got {value!r}")
        return None
    return paise_int


def to_date(value: Any, *, where: str, problems: list[str]) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    problems.append(f"{where}: expected ISO date, got {value!r}")
    return None


def parse_window(value: Any, *, where: str, problems: list[str]) -> tuple[int, int] | None:
    """Parse 'HH:MM-HH:MM' into half-open [start, end) minutes since midnight."""
    if not isinstance(value, str) or "-" not in value:
        problems.append(f"{where}: expected 'HH:MM-HH:MM', got {value!r}")
        return None
    try:
        start_s, end_s = (part.strip() for part in value.split("-", 1))
        start = _hhmm(start_s)
        end = _hhmm(end_s)
    except ValueError:
        problems.append(f"{where}: invalid window {value!r}")
        return None
    if end <= start:
        problems.append(f"{where}: window end must be after start ({value!r})")
        return None
    return start, end


def _hhmm(text: str) -> int:
    hours, minutes = text.split(":")
    h, m = int(hours), int(minutes)
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m != 0):
        raise ValueError(text)
    return h * 60 + m


def parse_yes_no(value: Any, *, where: str, problems: list[str]) -> bool | None:
    if isinstance(value, str) and value.lower() in {"yes", "no"}:
        return value.lower() == "yes"
    problems.append(f"{where}: expected Yes/No, got {value!r}")
    return None


def split_list(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    return [part.strip() for part in value.split(",") if part.strip()]
