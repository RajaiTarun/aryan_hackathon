"""Show recommendations, suppressions and explanation fidelity for one or more retailers.

Usage: python scripts/recommendations.py R063 R084 [--db PATH] [--at 2026-11-20T17:00]
       [--mode conservative|standard|generous]
Read-only: opens a throwaway inbound session in an in-memory copy of the database.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.business.catalogue import Catalogue  # noqa: E402
from app.business.sessions import SessionManager  # noqa: E402
from app.clock import IST, SimClock  # noqa: E402
from app.domain.money import format_inr  # noqa: E402
from app.recommendation.explain import audit_explanations  # noqa: E402
from app.recommendation.policy import RecommendationService  # noqa: E402
from app.storage.db import connect  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("retailers", nargs="+")
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    parser.add_argument("--at", default="2026-11-20T17:00")
    parser.add_argument("--mode", default="standard", choices=["conservative", "standard", "generous"])
    args = parser.parse_args(argv)

    conn = sqlite3.connect(":memory:", isolation_level=None)
    connect(args.db).backup(conn)  # never write to the real database
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    clock = SimClock(datetime.fromisoformat(args.at).replace(tzinfo=IST))
    catalogue, sessions = Catalogue(conn), SessionManager(conn, clock)

    for rid in args.retailers:
        contact, name, hint = conn.execute(
            "SELECT r.contact_id, r.name, p.cross_sell_hint FROM retailers r "
            "JOIN retailer_preferences p USING (retailer_id) WHERE r.retailer_id = ?", (rid,)).fetchone()
        svc = RecommendationService(conn, clock, catalogue, sessions.start_inbound(contact).session_id)
        recs = svc.recommend(args.mode)
        report = audit_explanations(conn, clock, rid, recs)
        print(f"\n{rid} {name}  (hint: {hint})")
        for r in recs.primary:
            print(f"  primary  {r.sku_id} {r.display_name:32s} {r.proposed_units:3d} units "
                  f"@ {format_inr(r.unit_price_paise):>6s}  urgency {r.urgency:.2f}  "
                  f"[{', '.join(c.value for c in r.reason_codes)}]")
        if recs.cross_sell:
            c = recs.cross_sell
            print(f"  {c.kind.value:8s} {c.sku_id} {c.display_name:32s} ask qty   "
                  f"@ {format_inr(c.unit_price_paise):>6s}  [{', '.join(x.value for x in c.reason_codes)}]")
        for s in recs.suppressed:
            print(f"  suppressed {s.sku_id} ({s.kind.value}): {s.reason.value}")
        print(f"  explanation fidelity: {report.supported}/{report.emitted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
