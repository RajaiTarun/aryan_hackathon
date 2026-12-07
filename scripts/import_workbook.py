"""Build the prototype SQLite database from the workbook (all-or-nothing, reproducible).

Usage: python scripts/import_workbook.py [--workbook PATH] [--db PATH]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.data.importer import import_workbook  # noqa: E402
from app.data.workbook import WorkbookError  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workbook", type=Path, default=ROOT / "Marico_Synthetic_Data.xlsx")
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    args = parser.parse_args(argv)
    try:
        summary = import_workbook(args.workbook, args.db)
    except WorkbookError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"Imported {args.workbook.name} -> {summary.db_path}")
    print(f"  snapshot date: {summary.snapshot_date}   source sha256: {summary.source_sha256[:16]}...")
    for table, count in summary.counts.items():
        print(f"  {table:28s} {count:5d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
