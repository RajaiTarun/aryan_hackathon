"""Print the outbound call plan at a simulated time.

Usage: python scripts/call_plan.py [--db PATH] [--at 2026-11-20T17:00] [--languages Hindi,Tamil]
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.clock import IST, SimClock  # noqa: E402
from app.scheduling.policy import ContactPolicy  # noqa: E402
from app.scheduling.scheduler import Scheduler  # noqa: E402
from app.storage.db import connect  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    parser.add_argument("--at", default="2026-11-20T17:00", help="simulated IST time")
    parser.add_argument("--languages", default="Hindi", help="AI-verified preferred languages")
    args = parser.parse_args(argv)

    clock = SimClock(datetime.fromisoformat(args.at).replace(tzinfo=IST))
    policy = ContactPolicy(ai_languages=frozenset(s.strip() for s in args.languages.split(",")))
    plan = Scheduler(connect(args.db), clock, policy).plan()

    print(f"Call plan at {plan.as_of}  (AI languages: {', '.join(sorted(policy.ai_languages))})\n")
    print(f"AI outbound queue ({len(plan.queue)}):")
    for i, e in enumerate(plan.queue, 1):
        tags = ",".join(r.value for r in e.reasons)
        print(f"  {i:2d}. {e.retailer_id} {e.retailer_name:24s} {e.language:9s} "
              f"urgency {e.urgency:5.2f}  [{tags}]  {e.explanation}")
    print(f"\nHuman queue: {len(plan.human_queue)}   Waiting: {len(plan.waiting)}   "
          f"Blocked (DNC): {', '.join(e.retailer_id for e in plan.blocked)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
