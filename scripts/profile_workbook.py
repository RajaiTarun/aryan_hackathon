"""Assert the workbook facts cited by the plan and evaluator brief.

Usage: python scripts/profile_workbook.py [--workbook PATH] [--json OUT]
Exit code 0 if every check passes, 1 otherwise, 2 if the workbook is structurally invalid.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.data.profile import profile, render  # noqa: E402
from app.data.workbook import WorkbookError, read_workbook  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workbook", type=Path, default=ROOT / "Marico_Synthetic_Data.xlsx")
    parser.add_argument("--json", type=Path, help="also write results as JSON")
    args = parser.parse_args(argv)

    try:
        wb = read_workbook(args.workbook)
        checks = profile(wb)
    except WorkbookError as exc:
        print(exc, file=sys.stderr)
        return 2

    print(f"Workbook: {wb.path.name}  sha256={wb.sha256[:16]}...")
    print(render(checks))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        payload = {"workbook": wb.path.name, "sha256": wb.sha256,
                   "checks": [c.as_dict() for c in checks]}
        args.json.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return 0 if all(c.ok for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
